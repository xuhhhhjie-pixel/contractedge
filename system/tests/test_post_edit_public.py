import json
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from contractedge.execution.frozen_scratch import InsufficientCapacity
import pytest

from contractedge.graph_repair.harness import ordinary_batch, post_edit_public_pair
from contractedge.graph_repair.harness import post_edit_public as pilot
from contractedge.graph_repair.harness.common_runtime import CommonEnvironment, ToolStop
from contractedge.model.budget import BudgetExceeded
from contractedge.source.snapshot import compute_snapshot



@pytest.mark.parametrize(('requests', 'seconds', 'reason'), [
    (2, 3000, 'REQUEST_RESERVE'),
    (3, 2459.999, 'TIME_RESERVE'),
    (3, 2460, None),
])
def test_admission_boundaries(requests, seconds, reason):
    assert pilot.admission_reason(
        calls_left=requests, seconds_left=seconds, public_seconds=1800,
        request_seconds=120, shell_seconds=120,
    ) == reason


def test_start_intent_is_exclusive_and_persists(tmp_path):
    path = tmp_path / 'intent.json'
    assert pilot.claim_intent(path, {'snapshot_id': 'first'})
    assert not pilot.claim_intent(path, {'snapshot_id': 'second'})
    assert '"first"' in path.read_text()




def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


@pytest.fixture
def controller(tmp_path, monkeypatch):
    env = CommonEnvironment.__new__(CommonEnvironment)
    env.out = tmp_path / 'live'
    source = env.out / 'candidate/source'
    put(env.out / 'candidate/workspace.json', {'source_root': str(source)})
    source.mkdir()
    (source / 'test.go').write_text('package test\n')
    env.candidate_paused = True
    env.action_deadline = 5000
    env.public_seconds = 1800
    env.tool_count = 1
    env.case_id = 'RW-PROMETHEUS-17807'
    env.show_public_execution_receipt = True
    env.container_id = 'fixture'
    env.docker = lambda *_args, **_kw: pytest.fail('A previously paused writer must stay paused')
    env.runner = SimpleNamespace()
    env.runner.status = 'EXECUTION_PASS'
    env.runner.timeout = False
    env.runner.closed = True
    env.runner.starts = 0
    env.workspace = tmp_path
    env.source = source

    def observe(_workspace, output):
        env.runner.starts += 1
        put(output / pilot.START, {'pid': 1})
        put(output / 'raw/tool.stdout', 'fixture')
        receipt = {
            'schema_version': 'ce.public_observation.v1',
            'case_id': env.case_id, 'status': env.runner.status, 'process_status': env.runner.status,
            'snapshot_id': compute_snapshot(source).snapshot_id,
            'source_unchanged_by_public_build': True, 'hidden_semantic_evaluation': 'NOT_RUN',
            'launcher': {'returncode': getattr(env.runner, 'returncode', 0), 'timed_out': env.runner.timeout},
            'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED' if env.runner.closed else 'UNCERTAIN'},
        }
        put(output / 'observation.json', receipt)
        return receipt

    env.runner.observe = observe
    monkeypatch.setattr(pilot.time, 'monotonic', lambda: 1000)
    model = SimpleNamespace(n_calls=2)

    def policy(profile=None):
        return pilot.PostEditPublic(
            env, model,
            {'budget': {'calls': 24}, 'model': {'request_seconds': 120},
             'tools': {'shell_seconds': 120, 'public_seconds': 1800}, **(profile or {})},
            lambda: {'capacity': 'synthetic'}, lambda *_: None,
        )

    def edit(content='// neutral edit\n'):
        before = compute_snapshot(source).snapshot_id
        (source / 'test.go').write_text('package test\n' + content)
        after = compute_snapshot(source).snapshot_id
        return {'before_snapshot': before, 'candidate_snapshot': after}

    return policy, env, model, edit


def test_one_launch_across_restart_and_stale_feedback(controller):
    factory, env, _, edit = controller
    first = factory()
    verdict = edit()
    output = first.after_edit(verdict, {})
    assert output['public_execution_receipt']['snapshot_id'] == verdict['candidate_snapshot']
    assert env.runner.starts == 1 and env.candidate_paused
    restarted = factory()
    env.tool_count += 1
    assert restarted.after_edit(edit('// second edit\n'), {}) is None
    assert env.runner.starts == 1
    events = [json.loads(line) for line in (env.out/'automatic-public-events.jsonl').read_text().splitlines()]
    assert events[-1]['prior_feedback_stale']
    assert events[-1]['reason'] == 'INTENT_ALREADY_RECORDED'


def test_repeated_claims_have_single_winner(tmp_path):
    marker = tmp_path / 'intent'
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda n: pilot.claim_intent(marker, {'attempt': n}), range(8)))
    assert sum(results) == 1


def test_eligible_later_edit_and_noop(controller):
    factory, env, model, edit = controller
    policy = factory()
    assert policy.after_edit(edit(''), {}) is None
    model.n_calls = 22
    assert policy.after_edit(edit(), {}) is None
    assert env.runner.starts == 0
    assert not policy.intent.exists()
    model.n_calls = 21
    assert policy.after_edit(edit('// second edit'), {})
    assert env.runner.starts == 1


@pytest.mark.parametrize(('failure', 'reason'), [
    (InsufficientCapacity('space'), 'RESOURCE_RESERVE'),
    (BudgetExceeded('capacity'), 'NEXT_REQUEST_CAPACITY'),
])
def test_soft_gates_do_not_claim(controller, failure, reason):
    factory, env, _, edit = controller
    policy = factory()

    def refused(*_):
        raise failure

    if isinstance(failure, InsufficientCapacity):
        policy.resource_check = refused
    else:
        policy.quote_feedback = refused
    assert policy.after_edit(edit(), {}) is None
    assert not policy.intent.exists()
    assert env.runner.starts == 0
    assert json.loads((env.out/'automatic-public-events.jsonl').read_text().splitlines()[-1])['reason'] == reason


@pytest.mark.parametrize('status', ['EXECUTION_FAILED', 'INVALID_OBSERVATION', 'INFRA_ERROR'])
def test_non_success_receipts_keep_the_original_category(controller, status):
    factory, env, _, edit = controller
    env.runner.status = status
    response = factory().after_edit(edit(), {})
    assert response['public_execution_receipt']['execution_status'] == status
    assert response['public_execution_receipt']['independent_semantic_evaluation'] == 'NOT_RUN'


@pytest.mark.parametrize('failure', ['timeout', 'unclosed'])
def test_launch_with_exception_consumes_slot_but_never_closes(controller, failure):
    factory, env, _, edit = controller
    env.runner.timeout = failure == 'timeout'
    env.runner.closed = failure != 'unclosed'
    with pytest.raises(ToolStop):
        factory().after_edit(edit(), {})
    assert env.runner.starts == 1
    assert not (env.out/'automatic-public-complete.json').exists()
    assert factory().after_edit(edit('// later'), {}) is None
    assert env.runner.starts == 1


def test_only_exact_closed_explicit_observation_serves_as_dedup(controller):
    factory, env, _, edit = controller
    policy = factory()
    directory = env.out/'public-checks'/str(env.tool_count)
    explicit = env.public_check(directory, 3000, already_paused=True)
    policy.record_explicit(directory, explicit, started=1000)
    edit()
    revert = edit('')
    env.tool_count += 1
    assert policy.after_edit(revert, {}) is None
    assert not policy.intent.exists()
    env.tool_count += 1
    assert policy.after_edit(edit('// new snapshot'), {})
    assert env.runner.starts == 2


def test_edited_source_differs_from_literal_receipt(controller):
    factory, _, _, edit = controller
    verdict = edit()
    edit('// not the same file')
    with pytest.raises(ValueError, match='identity differs'):
        factory().after_edit(verdict, {})


def test_delivery_only_counts_transport_with_matching_body(controller):
    factory, env, _, _ = controller
    policy = factory()
    feedback = 'a public observation'
    policy.rendered_feedback(feedback)
    policy.delivery()
    delivery = env.out/'automatic-public-delivery.json'
    assert json.loads(delivery.read_text())['state'] == 'PERSISTED_ONLY'
    # Separate test namespace because terminal delivery receipts are immutable.
    delivery.unlink()
    attempt = env.out/'provider-attempts/03'
    put(attempt/'request.body', {'messages': [{'role':'user', 'content':feedback}]})
    digest = sha256((attempt/'request.body').read_bytes()).hexdigest()
    put(attempt/'transport_entry.json', {'body_sha256': digest})
    put(attempt/'transport_result.json', {'response_sha256': 'fixture'})
    policy.delivery()
    assert json.loads(delivery.read_text())['state'] == 'RESPONSE_RECORDED'


@pytest.mark.parametrize('arm, marker', [
    ('TREATMENT', post_edit_public_pair.POLICY),
    ('CONTROL', post_edit_public_pair.LOCATOR_PAIR),
    ('TREATMENT', post_edit_public_pair.LOCATOR_PAIR),
])
def test_incomplete_automatic_run_blocks_score_or_successor(controller, arm, marker):
    factory, env, _, edit = controller
    profile = {
        'case': {'id': env.case_id}, 'fusion_pair': {'arm': arm}, 'research_fusion': {},
        'research': {'m4': {'kind':'unregistered'}}, 'shared_public': {'kind':'published-bridge'},
        'public_execution_feedback': 'public-execution-receipt-v1',
        post_edit_public_pair.MARKER: marker,
        post_edit_public_pair.OPTION: post_edit_public_pair.POLICY,
    }
    if marker == post_edit_public_pair.LOCATOR_PAIR and arm == 'TREATMENT':
        profile[post_edit_public_pair.LOCATOR_FIELD] = post_edit_public_pair.LOCATOR_VERSION
    policy = factory(profile)
    put(env.out/'identity.json', {'profile': policy.profile})
    put(env.out/'fusion_m5_abstention.json',
        {'status':'ABSTAINED', 'execution':'NOT_RUN', 'reason':'NO_REGISTERED_PUBLIC_SCENARIO'})
    case = {'arm': arm, 'id': env.case_id, post_edit_public_pair.MARKER: marker}
    policy.after_edit(edit(), {})
    ordinary_batch.require_auto_public_closure(env.out, case)
    (env.out/'automatic-public-complete.json').unlink()
    with pytest.raises(FileNotFoundError):
        ordinary_batch.require_auto_public_closure(env.out, case)


def test_pair_refuses_wrong_role_flag_and_unregistered_case():
    profile = {
        'case': {'id':'R4-EXTERNAL-SECRETS-6933'}, 'fusion_pair': {'arm':'CONTROL'},
        'research_fusion': {}, 'research': {'m4': {'kind':'unregistered'}},
        'shared_public': {'kind':'published-bridge'}, 'public_execution_feedback': 'public-execution-receipt-v1',
        post_edit_public_pair.MARKER: post_edit_public_pair.POLICY,
    }
    post_edit_public_pair.verify_profile(profile, 'CONTROL')
    profile[post_edit_public_pair.OPTION] = post_edit_public_pair.POLICY
    with pytest.raises(ValueError):
        post_edit_public_pair.verify_profile(profile, 'CONTROL')
    del profile[post_edit_public_pair.OPTION]
    profile['case']['id'] = 'R3-FLINK-OPERATOR-1152'
    with pytest.raises(ValueError):
        post_edit_public_pair.verify_profile(profile, 'CONTROL')


def write_score_closure_input(env, factory, arm, *, selection=True):
    case = {'id': env.case_id, 'arm': arm, post_edit_public_pair.MARKER: post_edit_public_pair.POLICY}
    profile = {
        'case': {'id': env.case_id}, 'fusion_pair': {'arm': arm}, 'research_fusion': {},
        'research': {'m4': {'kind': 'unregistered'}}, 'shared_public': {'kind': 'published-bridge'},
        'public_execution_feedback': 'public-execution-receipt-v1',
        post_edit_public_pair.MARKER: post_edit_public_pair.POLICY,
    }
    if arm == 'TREATMENT':
        profile[post_edit_public_pair.OPTION] = post_edit_public_pair.POLICY
    policy = factory(profile)
    put(env.out / 'identity.json', {'profile': policy.profile})
    abstention = {'status': 'ABSTAINED', 'reason': 'NO_REGISTERED_PUBLIC_SCENARIO',
                  'source_sha256': 'a' * 64}
    if selection:
        put(env.out / 'fusion_m4_selection.json', abstention)
    put(env.out / 'fusion_m5_abstention.json', {**abstention, 'execution': 'NOT_RUN'})
    return case, policy


@pytest.mark.parametrize('entries', [None, 0, 8])
@pytest.mark.parametrize('selection', [True, False])
def test_control_without_registered_check_accepts_only_no_launch_journal(controller, entries, selection):
    factory, env, _, _ = controller
    case, _ = write_score_closure_input(env, factory, 'CONTROL', selection=selection)
    actions = env.out / 'candidate-checks/actions.jsonl'
    if entries is not None:
        actions.parent.mkdir()
        rows = [{'action': index + 1, 'source_sha256': 'a' * 64, 'status': 'UNCHANGED'}
                for index in range(entries)]
        actions.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    ordinary_batch.require_auto_public_closure(env.out, case)
    assert not (env.out / 'automatic-public-intent.json').exists()


def test_enabled_treatment_with_no_start_can_close(controller):
    factory, env, _, edit = controller
    case, policy = write_score_closure_input(env, factory, 'TREATMENT')
    assert policy.after_edit(edit(''), {}) is None
    ordinary_batch.require_auto_public_closure(env.out, case)
    assert env.runner.starts == 0


@pytest.mark.parametrize('status', ['EXECUTION_PASS', 'EXECUTION_FAILED'])
def test_closed_diagnostics_remain_valid_evidence_after_correction(controller, status):
    factory, env, _, edit = controller
    case, policy = write_score_closure_input(env, factory, 'TREATMENT')
    env.runner.status = status
    env.runner.returncode = 1 if status == 'EXECUTION_FAILED' else 0
    checked = edit()
    output = policy.after_edit(checked, {})
    assert output['public_execution_receipt']['execution_status'] == status
    ordinary_batch.require_auto_public_closure(env.out, case)

    correction = edit('// later candidate after receiving feedback\n')
    assert correction['candidate_snapshot'] != checked['candidate_snapshot']
    assert policy.after_edit(correction, {}) is None
    events = [json.loads(line) for line in (env.out/'automatic-public-events.jsonl').read_text().splitlines()]
    assert events[-1]['prior_feedback_stale']
    ordinary_batch.require_auto_public_closure(env.out, case)


@pytest.mark.parametrize('failure', ['infrastructure', 'invalid_observation', 'timeout', 'wrong_case',
                                     'wrong_snapshot', 'wrong_check', 'unclosed', 'missing_start'])
def test_score_and_successor_refuse_invalid_automatic_execution(controller, failure):
    factory, env, _, edit = controller
    case, policy = write_score_closure_input(env, factory, 'TREATMENT')
    policy.after_edit(edit(), {})
    ordinary_batch.require_auto_public_closure(env.out, case)
    receipt_path = env.out / 'public-checks/1/observation.json'
    complete_path = env.out / 'automatic-public-complete.json'
    intent = json.loads(policy.intent.read_text())
    complete = json.loads(complete_path.read_text())
    receipt = json.loads(receipt_path.read_text())
    if failure == 'missing_start':
        (receipt_path.parent / pilot.START).unlink()
    elif failure == 'wrong_check':
        intent['check_identity'] = complete['check_identity'] = 'b' * 64
        put(policy.intent, intent)
    elif failure in {'infrastructure', 'invalid_observation'}:
        status = 'INFRA_ERROR' if failure == 'infrastructure' else 'INVALID_OBSERVATION'
        receipt.update(status=status, process_status=status)
        receipt['launcher']['returncode'] = 1
    elif failure == 'timeout':
        receipt['launcher']['timed_out'] = True
    elif failure == 'wrong_case':
        receipt['case_id'] = 'OTHER'
    elif failure == 'wrong_snapshot':
        receipt['snapshot_id'] = 'b' * 64
    elif failure == 'unclosed':
        receipt['runtime_cleanup']['status'] = 'UNCERTAIN'
    put(receipt_path, receipt)
    complete['observation_sha256'] = sha256(receipt_path.read_bytes()).hexdigest()
    put(complete_path, complete)
    with pytest.raises((ValueError, FileNotFoundError)):
        ordinary_batch.require_auto_public_closure(env.out, case)


@pytest.mark.parametrize('row', [
    {'action': 1, 'status': 'EXECUTED'},
    {'action': 1, 'status': 'UNCHANGED', 'source_sha256': 'b' * 64},
    {'action': 1, 'status': 'UNCHANGED', 'source_sha256': 'a' * 64, 'receipt': '1'},
])
def test_noop_journal_cannot_conceal_an_execution(controller, row):
    factory, env, _, _ = controller
    case, _ = write_score_closure_input(env, factory, 'CONTROL')
    actions = env.out / 'candidate-checks/actions.jsonl'
    actions.parent.mkdir()
    actions.write_text(json.dumps(row) + '\n')
    with pytest.raises(ValueError, match='unregistered check'):
        ordinary_batch.require_auto_public_closure(env.out, case)


@pytest.mark.parametrize('with_journal', [False, True])
def test_score_admin_reaches_sealed_delivery_checks_for_abstained_control(
        controller, monkeypatch, tmp_path, with_journal):
    import sys

    from contractedge.dataset.benchmark import file_sha

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "release"))
    import score_admin

    factory, env, _, _ = controller
    case, policy = write_score_closure_input(env, factory, 'CONTROL')
    batch = tmp_path
    manifest, profile, binding, score = (batch / name for name in
                                        ('resources.json', 'profile.json', 'binding.json', 'score'))
    put(manifest, {})
    put(profile, policy.profile)
    put(binding, {'case_id': case['id'], 'broken': {'sha256': 'source'}, 'adapter_sha256': 'adapter'})
    slot = {**case, 'score_binding': str(binding), 'live_out': str(env.out), 'score_out': str(score),
            'profile': str(profile), 'case_binding': {'source_sha256': 'source'},
            'score_assets': {'adapter_sha256': 'adapter'}}
    put(env.out / 'identity.json', {'profile': policy.profile, 'profile_sha256': file_sha(profile)})
    put(env.out / 'batch_preflight.json', {'status': 'PASS', 'case_id': case['id'],
                                         'batch_manifest_sha256': file_sha(manifest)})
    put(env.out / 'paid_claim.json', {'run_id': env.out.name})
    put(env.out / 'generation_closed.json', {'closed': True, 'run_status': 'BudgetStop', 'model_calls': 0})
    put(env.out / 'writer_closure.json', {'dispatch_closed': True, 'remaining': [], 'removed': []})
    put(env.out / 'money.json', {'calls': []})
    if with_journal:
        path = env.out / 'candidate-checks/actions.jsonl'
        path.parent.mkdir()
        path.write_text(json.dumps({'action': 1, 'status': 'UNCHANGED', 'source_sha256': 'a' * 64}) + '\n')

    monkeypatch.setattr(sys, 'argv', ['score_admin', '--batch', str(batch), '--slot',
                                      case['id'] + '.CONTROL', '--freeze', 'synthetic'])
    monkeypatch.setattr(score_admin, 'private', lambda p: p)
    monkeypatch.setattr(score_admin, 'verified_plan', lambda *a, **kw: (
        {'resources': str(manifest)}, {'slot': slot}))
    monkeypatch.setattr(ordinary_batch, 'verify_scoring_assets', lambda _: None)
    monkeypatch.setattr(score_admin, 'require_successful_exit', lambda *a, **kw: None)
    monkeypatch.setattr(score_admin, 'subprocess', SimpleNamespace(check_output=lambda *a, **kw: ''))

    # Leave delivery absent to prove the entry advances to the original seal
    # gate. The fixture never creates a score binding or invokes a scorer.
    with pytest.raises(FileNotFoundError, match='delivery.json'):
        score_admin.main()
    assert not (batch / 'pending-score-bindings').exists()
    assert not score.exists()
