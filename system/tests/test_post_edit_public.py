import json
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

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
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'test.go').write_text('package test\n')
    env = CommonEnvironment.__new__(CommonEnvironment)
    env.out = tmp_path / 'live'
    env.out.mkdir()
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
            'launcher': {'returncode': 0, 'timed_out': env.runner.timeout},
            'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED' if env.runner.closed else 'UNCERTAIN'},
        }
        put(output / 'observation.json', receipt)
        return receipt

    env.runner.observe = observe
    monkeypatch.setattr(pilot.time, 'monotonic', lambda: 1000)
    model = SimpleNamespace(n_calls=2)

    def policy():
        return pilot.PostEditPublic(
            env, model,
            {'budget': {'calls': 24}, 'model': {'request_seconds': 120},
             'tools': {'shell_seconds': 120, 'public_seconds': 1800}},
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
    put(env.out/'identity.json', {'profile': profile})
    put(env.out/'fusion_m5_abstention.json',
        {'status':'ABSTAINED', 'execution':'NOT_RUN', 'reason':'NO_REGISTERED_PUBLIC_SCENARIO'})
    case = {'arm': arm, 'id': env.case_id, post_edit_public_pair.MARKER: marker}
    policy = factory()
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


def test_product_pair_keeps_control_unregistered_and_treatment_registered():
    common = {
        'id': 'R3-KUBEBUILDER-5708', 'case_binding': {},
        'shared_public': {'kind': 'published-build', 'scenario': 'kubebuilder-helm-product-v1'},
        'score_binding': 'score', 'score_assets': {}, 'phases': {},
        'profile': 'profile', 'live_out': 'live', 'score_out': 'score',
    }
    control = {**common, 'arm': 'CONTROL'}
    treatment = {**common, 'arm': 'TREATMENT', 'profile': 'profile2',
                 'live_out': 'live2', 'score_out': 'score2',
                 post_edit_public_pair.MARKER: post_edit_public_pair.PRODUCT_PAIR}
    post_edit_public_pair.verify_slots([control, treatment])


def test_abstained_product_check_accepts_unchanged_action_log(tmp_path):
    from contractedge.execution import kubebuilder_product

    live = tmp_path / 'live'
    live.mkdir()
    profile = {
        'case': {'id': kubebuilder_product.CASE},
        'fusion_pair': {'arm': 'TREATMENT'}, 'research_fusion': {},
        'research': {'m4': {'kind': 'unregistered'}},
        'shared_public': {'kind': 'published-build', 'scenario': kubebuilder_product.SCENARIO},
        'public_execution_feedback': 'public-execution-receipt-v1',
        post_edit_public_pair.MARKER: post_edit_public_pair.PRODUCT_PAIR,
        kubebuilder_product.OPTION: kubebuilder_product.VERSION,
    }
    put(live / 'identity.json', {'profile': profile})
    put(live / 'fusion_m4_selection.json', {'status': 'ABSTAINED'})
    put(live / 'fusion_m5_abstention.json', {
        'status': 'ABSTAINED', 'execution': 'NOT_RUN',
        'reason': 'NO_REGISTERED_PUBLIC_SCENARIO',
    })
    (live / 'candidate-checks').mkdir()
    (live / 'candidate-checks/actions.jsonl').write_text(
        '{"action":2,"status":"UNCHANGED"}\n'
        '{"action":3,"status":"UNCHANGED"}\n')
    ordinary_batch.require_auto_public_closure(live, {
        'arm': 'TREATMENT', 'id': kubebuilder_product.CASE,
        post_edit_public_pair.MARKER: post_edit_public_pair.PRODUCT_PAIR,
    })


def test_unclosed_public_action_still_blocks(tmp_path):
    from contractedge.execution import kubebuilder_product

    live = tmp_path / 'live'
    live.mkdir()
    profile = {
        'case': {'id': kubebuilder_product.CASE},
        'fusion_pair': {'arm': 'TREATMENT'}, 'research_fusion': {},
        'research': {'m4': {'kind': 'unregistered'}},
        'shared_public': {'kind': 'published-build', 'scenario': kubebuilder_product.SCENARIO},
        'public_execution_feedback': 'public-execution-receipt-v1',
        post_edit_public_pair.MARKER: post_edit_public_pair.PRODUCT_PAIR,
        kubebuilder_product.OPTION: kubebuilder_product.VERSION,
    }
    put(live / 'identity.json', {'profile': profile})
    put(live / 'fusion_m4_selection.json', {'status': 'ABSTAINED'})
    put(live / 'fusion_m5_abstention.json', {
        'status': 'ABSTAINED', 'execution': 'NOT_RUN',
        'reason': 'NO_REGISTERED_PUBLIC_SCENARIO',
    })
    (live / 'candidate-checks').mkdir()
    (live / 'candidate-checks/actions.jsonl').write_text(
        '{"action":2,"status":"EXECUTED","closure_confirmed":false}\n')
    with pytest.raises(ValueError, match='did not close'):
        ordinary_batch.require_auto_public_closure(live, {
            'arm': 'TREATMENT', 'id': kubebuilder_product.CASE,
            post_edit_public_pair.MARKER: post_edit_public_pair.PRODUCT_PAIR,
        })
