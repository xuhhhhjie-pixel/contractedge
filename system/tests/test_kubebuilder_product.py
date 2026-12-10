import base64
import json
from itertools import repeat
import time
from types import SimpleNamespace

import pytest

from contractedge.execution import kubebuilder_product as product
from contractedge.graph_repair.harness import ordinary_batch, research_fusion
from contractedge.source.snapshot import compute_snapshot
from contractedge.graph_repair.harness import common_checks, post_edit_public_pair as pair

DEPLOYMENT = f'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: {product.DEPLOYMENT}\n'
POLICY = 'apiVersion: networking.k8s.io/v1\nkind: NetworkPolicy\nmetadata:\n  name: public-policy\n'
REQUIREMENT = 'With networkPolicy.enable=false omit the policy. With networkPolicy.enable=true include it.'


def packet(deliver=True):
    source = {'document': 'task', 'start_line': 1 if deliver else 2,
              'end_line': 1 if deliver else 2, 'quote': REQUIREMENT}
    return {'clear_requirements': [{'type': 'change', 'sources': [source]}]}


def frame(name, exit_code=0, out='', err=''):
    return '\t'.join([name, str(exit_code), *(
        base64.b64encode(value.encode()).decode() for value in (out, err))])


def test_selection_requires_both_verified_conditions():
    assert product.select(packet(), REQUIREMENT)
    assert not product.select(packet(False), REQUIREMENT)
    short = packet()
    short['clear_requirements'][0]['sources'][0]['quote'] = 'networkPolicy.enable=false'
    assert not product.select(short, REQUIREMENT)


@pytest.mark.parametrize(('text','enabled','state'), [
    ('', False, 'INVALID_RENDER_OUTPUT'),
    ('invalid: [', False, 'INVALID_RENDER_OUTPUT'),
    ('---\n', False, 'INVALID_RENDER_OUTPUT'),
    (DEPLOYMENT + '---\n' + POLICY, False, 'PUBLIC_CONTENT_MISMATCH'),
    (DEPLOYMENT, False, 'PUBLIC_CONDITIONS_MET'),
    (DEPLOYMENT, True, 'PUBLIC_CONTENT_MISMATCH'),
    (POLICY, True, 'PUBLIC_CONTENT_MISMATCH'),
    (DEPLOYMENT + '---\n' + POLICY, True, 'PUBLIC_CONDITIONS_MET'),
])
def test_public_content_is_not_inferred_from_render_exit(text, enabled, state):
    assert product.check_render(text, enabled)['status'] == state


def test_matrix_render_errors_and_unrun_stages(tmp_path):
    compile_failed = product.evaluate(frame('compile', 1, err='type mismatch'), tmp_path)
    assert compile_failed['stages']['compile']['status'] == 'CANDIDATE_COMPILE_FAILED'
    assert compile_failed['stages']['false']['status'] == 'NOT_RUN'
    stages = [frame('compile'), frame('driver'), frame('scaffold'),
              frame('false', 1, err='template/example.yaml: invalid syntax'),
              frame('true', 1, err='template/example.yaml: invalid syntax')]
    receipt = product.evaluate('\n'.join(stages), tmp_path)
    assert receipt['status'] == 'EXECUTION_FAILED'
    assert receipt['stages']['true']['status'] == 'RENDER_FAILED'
    assert receipt['stages']['false']['diagnostic_source'] == 'product/false.error'
    assert receipt['independent_semantic_evaluation'] == 'NOT_RUN'
    with pytest.raises(ValueError, match='Incomplete'):
        product.evaluate('\n'.join(stages[:-1]), tmp_path)


def test_infrastructure_and_missing_closure(tmp_path):
    receipt = product.evaluate(frame('compile', 127), tmp_path)
    assert receipt['status'] == 'INFRA_ERROR'
    with pytest.raises(ValueError, match='terminal receipt'):
        product.project(tmp_path, {'runtime_cleanup':{'status':'UNCONFIRMED'}})


def test_profile_rejects_wrong_arm_and_options():
    p = {pair.MARKER: pair.PRODUCT_PAIR, product.OPTION: product.VERSION,
         'case': {'id': product.CASE}, 'fusion_pair': {'arm': 'TREATMENT'},
         'public_execution_feedback': 'public-execution-receipt-v1',
         'research_fusion': {}, 'research': {'m4': {'kind': 'unregistered'}},
         'shared_public': {'kind':'published-build', 'scenario': product.SCENARIO}}
    pair.verify_profile(p, 'TREATMENT')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, pair.OPTION: pair.POLICY}, 'TREATMENT')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, 'fusion_pair': {'arm': 'CONTROL'}}, 'CONTROL')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, 'case': {'id': 'different'}}, 'TREATMENT')


def test_model_description_retains_baseline_before_opt_in():
    shell = SimpleNamespace(scenario=product.SCENARIO)
    policy = {'allowed_paths':['pkg/*.go'],'forbidden_paths':['**/*_test.go']}
    old = common_checks.PublishedBuildChecks.task(shell,'PUBLIC TASK', policy)
    shell.runner = SimpleNamespace(kubebuilder_product=True)
    new = common_checks.PublishedBuildChecks.task(shell,'PUBLIC TASK', policy)
    assert 'A successful build confirms compilation only.' in old
    assert 'generate one Helm chart' in new
    assert 'Allowed implementation paths: `pkg/*.go`.' in old and 'Allowed implementation paths: `pkg/*.go`.' in new


def test_stale_published_observation_refused(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    environment = tmp_path / 'environment.json'
    environment.write_text('{}')
    runner = SimpleNamespace(kubebuilder_product=True,
        observe=lambda *args: {'snapshot_id':'prior-snapshot',
                               'runtime_cleanup':{'status':'OWNED_CONTAINERS_CLOSED'}})
    check = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=runner,
        environment=environment, environment_sha256=product.file_sha(environment),
        scenario=product.SCENARIO)
    (source / 'note.go').write_text('package fixture\n')
    with pytest.raises(ValueError, match='does not bind'):
        check.observe(1, time.monotonic()+60)


def test_changed_public_asset_is_refused(tmp_path):
    for relative in product.ASSETS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('replacement')
    with pytest.raises(ValueError, match='public asset differs'):
        product.verify_assets(product.CASE, product.SOURCE, tmp_path)


def make_profile(arm, environment_sha256):
    result = {'case': {'id': product.CASE}, 'fusion_pair': {'arm': arm},
              'public_execution_feedback': 'public-execution-receipt-v1',
              'research_fusion': {'resources': {'file': arm+'.resources', 'sha256': 'resources'}},
              'research': {'m4': {'kind': 'unregistered'}, 'm1': {'file': arm+'.m1', 'sha256': 'packet'}},
              'shared_public': {'kind': 'published-build', 'scenario': product.SCENARIO,
                                'environment_sha256': environment_sha256}}
    if arm == 'TREATMENT':
        result.update({pair.MARKER: pair.PRODUCT_PAIR, product.OPTION: product.VERSION})
    return result


def write(path, record):
    path.write_text(json.dumps(record) + '\n')


def test_control_and_treatment_bind_the_same_frozen_method(tmp_path):
    profiles = {arm: make_profile(arm, 'a' * 64) for arm in ('CONTROL', 'TREATMENT')}
    assert pair.same_method(profiles['CONTROL']) == pair.same_method(profiles['TREATMENT'])
    assert not {pair.MARKER, product.OPTION} & profiles['CONTROL'].keys()
    slots = {}
    unit = {'number': 1}
    freeze = tmp_path/'freeze.json'
    for arm, profile in profiles.items():
        profile_path = tmp_path/(arm+'.json')
        profile['round_unit'] = unit
        write(profile_path, profile)
        slot = {'id': product.CASE, 'arm': arm, 'shared_public': profile['shared_public'],
                'case_binding': profile['case'], 'score_binding': 'shared', 'score_assets': {}, 'phases': {},
                'profile': str(profile_path), 'live_out': str(tmp_path/(arm+'.live')),
                'score_out': str(tmp_path/(arm+'.score'))}
        if arm == 'TREATMENT':
            slot[pair.MARKER] = pair.PRODUCT_PAIR
        slots[f'{product.CASE}.{arm}'] = {'slot': slot}
    frozen = {pair.MARKER: pair.PRODUCT_PAIR, 'order': list(slots), 'slots': slots,
              'mode': pair.MODE, 'round_unit': unit}
    write(freeze, frozen)
    digest = product.file_sha(freeze)
    authorization = {'comparison_freeze_sha256': digest, 'files': {str(freeze): digest}}
    for row in slots.values():
        slot = row['slot']
        profile = profiles[slot['arm']]
        pair.verify_profile(profile, slot['arm'], marker=pair.PRODUCT_PAIR)
        pair.verify_paid_freeze(profile, tmp_path/(slot['arm']+'.json'), slot['live_out'], freeze, authorization)
    control = profiles['CONTROL']
    with pytest.raises(ValueError, match='frozen research arm'):
        pair.verify_profile({**control, pair.MARKER: pair.PRODUCT_PAIR}, 'CONTROL')
    with pytest.raises(ValueError, match='frozen research arm'):
        pair.verify_paid_freeze(control, tmp_path/'TREATMENT.json', str(tmp_path/'TREATMENT.live'),
                                freeze, authorization)


@pytest.fixture
def published(tmp_path):
    def make(arm, *, selected=False, result='EXECUTION_PASS', recheck_result=None, read_pair=False):
        source = tmp_path/'source'
        source.mkdir()
        environment = tmp_path/'environment.json'
        environment.write_text('{}')
        environment_sha256 = product.file_sha(environment)
        profile = make_profile(arm, environment_sha256)
        case = {'id': product.CASE, 'arm': arm, 'shared_public': profile['shared_public']}
        if read_pair:
            profile.update({pair.MARKER: pair.PRODUCT_READ_PAIR, product.OPTION: product.VERSION,
                            'm2': {'m2_retrieval': True}})
            if arm == 'TREATMENT':
                profile[pair.READ_PRESENTATION_FIELD] = pair.READ_PRESENTATION_VERSION
        if product.OPTION in profile:
            case[pair.MARKER] = profile[pair.MARKER]
            write(tmp_path/'product_check_selection.json', {
                'check_id': product.VERSION, 'status': 'SELECTED' if selected else 'ABSTAINED',
                'reason': 'VERIFIED_PUBLIC_M1_CITATIONS' if selected else 'MISSING_VERIFIED_PUBLIC_M1_CITATIONS',
            })
        write(tmp_path/'identity.json', {'profile': profile})

        outcomes = iter((result, recheck_result)) if recheck_result is not None else repeat(result)

        def observe(_, output):
            status = next(outcomes)
            launcher_dir, raw_dir = output/'launcher', output/'raw'
            launcher_dir.mkdir(parents=True)
            raw_dir.mkdir()
            for name in ('stdout', 'stderr'):
                (launcher_dir/f'tool.{name}').write_text('synthetic public process\n')
            launcher = {'argv': ['fixture-public-launch'], 'returncode': int(status != 'EXECUTION_PASS'),
                        'timed_out': False, **{f'{name}_sha256': product.file_sha(launcher_dir/f'tool.{name}')
                                              for name in ('stdout', 'stderr')}}
            write(launcher_dir/'process-started.json', {'argv': launcher['argv'], 'process': {'pid': 42}})
            write(launcher_dir/'process-collected.json', {**launcher, 'signal': None, 'utc': '2026-12-10T00:00:00+00:00'})
            if selected:
                stages = [frame('compile'), frame('driver'), frame('scaffold'), frame('false', out=DEPLOYMENT)]
                stages.append(frame('true', out=DEPLOYMENT + '---\n' + POLICY)
                              if status == 'EXECUTION_PASS' else frame('true', 1, err='render diagnostic'))
                artifact = product.evaluate('\n'.join(stages), raw_dir)
                assert artifact['status'] == status
            raw = {'case_id': product.CASE, 'status': status, 'hidden_semantic_evaluation': 'NOT_RUN',
                   'private_materials_loaded': False,
                   'scenarios': [{'scenario': product.SCENARIO, 'exit_code': 0,
                                  'timed_out': False, 'output_limited': False}]}
            if selected:
                raw['product_check'] = artifact
            write(raw_dir/'public_execution.json', raw)
            report = {'case_id': product.CASE, 'schema_version': 'ce.public_observation.v1',
                      'status': status, 'process_status': status, 'snapshot_id': compute_snapshot(source).snapshot_id,
                      'hidden_semantic_evaluation': 'NOT_RUN', 'source_unchanged_by_public_build': True,
                      'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'}, 'launcher': launcher}
            write(output/'observation.json', report)
            return report

        runner = SimpleNamespace(kubebuilder_product=selected, observe=observe)
        check = common_checks.PublishedBuildChecks(
            source=source, workspace=tmp_path, out=tmp_path, runner=runner, environment=environment,
            environment_sha256=environment_sha256, scenario=product.SCENARIO, bind_receipts=True)
        fused = research_fusion.FusedChecks(tmp_path/'profile.json', profile['research'], packet(), source,
                                          None, None, tmp_path, published_build=check, product_selected=selected)
        assert fused.calibrate(time.monotonic()+90)
        return case, fused, source
    return make


@pytest.mark.parametrize('arm', ['CONTROL', 'TREATMENT'])
def test_abstention_and_no_change_have_no_launched_product(published, tmp_path, arm):
    case, fused, _ = published(arm)
    ordinary_batch.require_post_edit_closure(tmp_path, case)
    for sequence in range(1, 9):
        assert fused.observe(sequence, time.monotonic()+90) == (None, True)
    ordinary_batch.require_post_edit_closure(tmp_path, case)
    assert not (tmp_path/'candidate-checks/1').exists()


@pytest.mark.parametrize(('arm', 'selected', 'result'), [
    ('CONTROL', False, 'EXECUTION_PASS'),
    ('TREATMENT', False, 'EXECUTION_PASS'),
    ('TREATMENT', True, 'EXECUTION_PASS'),
    ('TREATMENT', True, 'EXECUTION_FAILED'),
])
def test_published_build_execution_closes_without_freezing_later_edits(published, tmp_path, arm, selected, result):
    case, fused, source = published(arm, selected=selected, result=result)
    note = source/'changed.go'
    note.write_text('package fixture\n')
    payload, closed = fused.observe(1, time.monotonic()+90)
    build = json.loads(payload)['public_build']
    assert closed and build['status'] == result
    assert ('product_check' in build) == selected
    checked = compute_snapshot(source).snapshot_id
    assert checked == build['public_snapshot_id']
    note.write_text('package corrected\n')
    assert compute_snapshot(source).snapshot_id != checked
    ordinary_batch.require_post_edit_closure(tmp_path, case)


@pytest.mark.parametrize('failure', ['timeout', 'infrastructure', 'uncollected', 'wrong_case', 'wrong_snapshot'])
def test_product_score_gate_rejects_incomplete_or_wrong_observations(published, tmp_path, failure):
    case, fused, source = published('TREATMENT', selected=True)
    (source/'changed.go').write_text('package fixture\n')
    fused.observe(1, time.monotonic()+90)
    output = tmp_path/'candidate-checks/1'
    if failure == 'uncollected':
        (output/'launcher/process-collected.json').unlink()
    else:
        path = output/'observation.json'
        report = json.loads(path.read_text())
        if failure == 'timeout':
            report['launcher']['timed_out'] = True
        elif failure == 'infrastructure':
            report.update(status='INFRA_ERROR', process_status='INFRA_ERROR')
        elif failure == 'wrong_case':
            report['case_id'] = 'other'
        elif failure == 'wrong_snapshot':
            report['snapshot_id'] = 'f' * 64
        write(path, report)
        actions = output.parent/'actions.jsonl'
        row = json.loads(actions.read_text())
        row['observation_sha256'] = product.file_sha(path)
        write(actions, row)
    with pytest.raises((OSError, ValueError)):
        ordinary_batch.require_post_edit_closure(tmp_path, case)


def test_followup_limit_is_exclusive_to_the_ordered_product_pair():
    choice = {'mode': pair.MODE, product.OPTION: product.VERSION, 'calls_per_arm': 26}
    assert pair.selection_call_limit({}) == 24
    assert pair.selection_call_limit(choice) == 26
    for invalid in ({**choice, 'mode': 'pairs'}, {**choice, product.OPTION: None},
                    {**choice, 'calls_per_arm': 27}, {**choice, 'calls_per_arm': '26'},
                    {**choice, 'delivery_policy': 'verified-local-delivery-isolation.v1'}):
        with pytest.raises(ValueError, match='ordered Kubebuilder'):
            pair.selection_call_limit(invalid)

    from contractedge.graph_repair.harness import common_paid

    for arm in ('CONTROL', 'TREATMENT'):
        profile = make_profile(arm, 'a' * 64)
        profile['fusion_pair'].update(manifest='resources.json', sha256='b' * 64,
                                      implementation_sha256='c' * 64)
        profile.update(model=common_paid.MODEL, request_capacity=common_paid.RESEARCH_CAPACITY,
                       pricing={**common_paid.RATES, 'usage_kind': 'PROVIDER_REPORTED', 'limit_cny': '7.20'},
                       budget={'calls': 26, 'tokens': 1_600_000, 'wall_seconds': 3600,
                               'finalization_seconds': 180},
                       round_unit={'root': '/frozen/round', 'number': 1})
        common_paid.validate_profile(profile)
        profile.pop('round_unit')
        with pytest.raises(ValueError, match='exact independent 24-call profile'):
            common_paid.validate_profile(profile)
        profile['budget']['calls'] = 24
        common_paid.validate_profile(profile)


@pytest.mark.parametrize('arm', ['CONTROL', 'TREATMENT'])
def test_followup_rechecks_changed_candidate_before_last_fixed_reply(published, tmp_path, monkeypatch, arm):
    from contractedge.graph_repair.harness.common_model import BudgetStop, LiveModel
    from contractedge.graph_repair.harness import common_paid
    from contractedge.model.provider import ModelResponse

    case, fused, source = published(arm, selected=True, result='EXECUTION_FAILED',
                                    recheck_result='EXECUTION_PASS', read_pair=True)
    from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
    from contractedge.retrieval.live_source import LiveSource, LIMITS, READ_PRESENTATION_BYTES

    large = source/'fixture.txt'
    large.write_text('neutral evidence ' * 650)
    env = CommonEnvironment.__new__(CommonEnvironment)
    env.accepting, env.candidate_paused, env.tool_count = True, True, 0
    env.config = SimpleNamespace(timeout=120)
    env.out, env.public_seconds, env.action_deadline = tmp_path, 120, time.monotonic() + 3420
    env.source_reader = LiveSource(source, [large.name], LIMITS)
    env.candidate_checks = SimpleNamespace(previous_source=compute_snapshot(source).snapshot_id)
    env.present_m2_reads = arm == 'TREATMENT'
    observation = env.execute('ce-m2 {"op":"read","path":"fixture.txt","start":1}')
    audit = json.loads((tmp_path/'tools.jsonl').read_text())
    assert len(audit['output'].encode()) > READ_PRESENTATION_BYTES
    if env.present_m2_reads:
        assert len(observation['output'].encode()) <= READ_PRESENTATION_BYTES
        assert observation['output'] == audit['model_output']
    else:
        assert observation['output'] == audit['output'] and 'model_output' not in audit
    core = {'model': common_paid.MODEL, 'pricing': {
        **common_paid.RATES, 'limit_cny': '7.20', 'usage_kind': 'SYNTHETIC_LOCAL'},
        'budget': {'calls': pair.PRODUCT_FOLLOWUP_CALLS, 'tokens': 1_600_000,
                   'wall_seconds': 3600, 'finalization_seconds': 180},
        'request_capacity': common_paid.RESEARCH_CAPACITY}
    model = LiveModel(core, 'http://127.0.0.1:1/v1', tmp_path, time.monotonic() + 3420)
    captured = []

    def fixed(_request, prepared):
        captured.append(json.loads(prepared.body))
        return ModelResponse('fixed reply', {'usage': {'prompt_tokens': 8, 'completion_tokens': 2}})

    monkeypatch.setattr(model.provider, 'complete_prepared_json', fixed)
    messages = [{'role': 'user', 'content': 'Read the public case.'}]
    model.query_stage(model.request_for(messages), 102400)  # M1 spends request 1.
    messages.append({'role':'user', 'content':observation['output']})
    # Stage actions receive the actual serialized source result across both variants.
    for _ in range(21):
        model.query(messages)
    changed = source/'fixture.go'
    changed.write_text('package fixture\n')
    old, closed = fused.observe(21, time.monotonic()+90)
    assert closed and json.loads(old)['public_build']['status'] == 'EXECUTION_FAILED'
    messages.append({'role': 'user', 'content': old})
    model.query(messages)  # 23
    model.query(messages)  # 24
    model.query(messages)  # 25, fixed follow-up reply
    changed.write_text('package fixture\n// bounded fixture modification\n')
    new, closed = fused.observe(24, time.monotonic()+90)
    assert closed
    before, after = (json.loads(payload)['public_build']['public_snapshot_id'] for payload in (old, new))
    assert after != before
    assert json.loads(new)['public_build']['status'] == 'EXECUTION_PASS'
    assert after == compute_snapshot(source).snapshot_id
    messages.append({'role': 'user', 'content': new})
    model.query(messages)  # 26 includes the changed candidate's public observation.
    assert len(captured) == model.n_calls == 26
    assert captured[1]['messages'][-1]['content'] == observation['output']
    assert before in captured[22]['messages'][-1]['content']
    assert after in captured[25]['messages'][-1]['content']
    assert before not in captured[25]['messages'][-1]['content']
    with pytest.raises(BudgetStop, match='required=27, allowed=26'):
        model.query(messages)
    assert len(captured) == 26
    ordinary_batch.require_post_edit_closure(tmp_path, case)


@pytest.mark.parametrize(('boundary', 'error'), [
    ('context', 'CONTEXT_LIMIT'),
    ('fee', 'RUN_FEE_LIMIT'),
    ('time', 'Global model time budget exhausted'),
])
def test_followup_does_not_override_other_admission_limits(tmp_path, boundary, error):
    from contractedge.graph_repair.harness import common_paid
    from contractedge.graph_repair.harness.common_model import BudgetStop, LiveModel

    limits = common_paid.RESEARCH_CAPACITY.copy()
    if boundary == 'fee':
        limits['fee_limit_micro_cny'] = 1
    if boundary == 'context':
        limits['context_limit'] = 8192
    profile = {'model': common_paid.MODEL, 'pricing': {
        **common_paid.RATES, 'limit_cny': '7.20', 'usage_kind': 'SYNTHETIC_LOCAL'},
        'budget': {'calls': 26, 'tokens': 1_600_000, 'finalization_seconds': 180},
        'request_capacity': limits}
    model = LiveModel(profile, 'http://127.0.0.1:1/v1', tmp_path,
                      time.monotonic() + (-1 if boundary == 'time' else 90))
    with pytest.raises(BudgetStop, match=error):
        model.query([{'role': 'user', 'content': 'Do not dispatch this fixture.'}])
    assert model.n_calls == 0
