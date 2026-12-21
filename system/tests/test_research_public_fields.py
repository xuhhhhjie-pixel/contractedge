"""Adversarial checks for research-only observations on the public build path."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from contractedge.graph_repair.harness import investigation, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
try:
    import research_selection
    from benchmark_index import case_index
finally:
    sys.path.pop(0)

OPTION = 'research_public_fields'
VERSION = 'public-fields-v1'
DB = 'R4-PROVIDER-AWS-2339'
SYNC = 'RW-ARGO-CD-27136'


def selection(cid):
    return {'mode': 'research', investigation.FIELD: investigation.ADAPTIVE,
            public_feedback.FIELD: public_feedback.FOCUSED,
            research_selection.FIELD: {cid: {OPTION: VERSION}},
            'units': [{'planning_unit': 1, 'planning_seed_only': 23, 'case_order': [cid],
                       'arm_order': [{'case': cid, 'arm': 'RESEARCH'}]}]}


@pytest.mark.parametrize('version', [investigation.ADAPTIVE, investigation.RECOVERY])
def test_can_select_observation_for_one_ordered_research_slot(version):
    cid = DB
    choices = selection(cid)
    choices[investigation.FIELD] = version
    assert research_selection.unit_options(choices, 1, [cid], 23) == choices[research_selection.FIELD]


def test_failure_and_success_are_distinct_from_build_success():
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[SYNC]
    rows = [{'id': 'ignore-zone', 'zone': 'east', 'track': '', 'minAvailable': '40%'},
            {'id': 'ignore-track', 'zone': 'west', 'track': 'old', 'minAvailable': '40%'},
            {'id': 'no-ignore', 'zone': 'west', 'track': 'new', 'minAvailable': '40%'}]
    first = fo.evaluate(spec, rows)
    assert first['status'] == 'MISMATCH' and list(first['differences']) == ['ignore-zone']
    assert 'track' in first['differences']['ignore-zone']
    rows[0]['track'] = 'new'
    assert fo.evaluate(spec, rows)['status'] == 'OBSERVED_MATCH'
    with pytest.raises(ValueError):
        fo.evaluate(spec, rows[:-1])



def profile(cid=DB, **updates):
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[cid]
    config = {OPTION: VERSION, 'case': {'id': cid, 'task_manifest_sha256': spec.manifest,
                                       'source_sha256': spec.source},
              'research_fusion': True, 'research': {'m4': {'kind': 'unregistered'}},
              'public_execution_feedback': 'public-execution-receipt-v1',
              'budget': {'calls': 24}, 'tools': {'public_seconds': 1200},
              'round_unit': {'number': 1}, 'fusion_pair': {'arm': 'RESEARCH'},
              investigation.FIELD: investigation.RECOVERY, public_feedback.FIELD: public_feedback.FOCUSED,
              'shared_public': {'kind': 'published-build', 'scenario': spec.scenario,
                                'environment_sha256': spec.environment}}
    return {**config, **updates}


@pytest.mark.parametrize('updates', [
    {OPTION: 'other'}, {investigation.FIELD: 'investigation-window-v2'}, {'tools': {'public_seconds': 2400}},
    {'research_fusion': False}, {'round_unit': None}, {'case': {'id': 'unregistered'}},
    {'fusion_pair': {'arm': 'BASELINE'}}, {'public_execution_feedback': None},
    {'research_public_feedback': None}, {'post_edit_public_pair': 'x'}, {'public_dependency_locator': None},
    {'public_product_check': 'kubebuilder'}, {'shared_public': {}}, {'post_edit_public_validation': 'anything'}])
def test_refuse_incompatible_fields(updates):
    with pytest.raises(ValueError):
        public_feedback.validate(profile(**updates))


@pytest.mark.parametrize('case,opts', [
    ('unregistered', {OPTION: VERSION}), (DB, {OPTION: VERSION, post.OPTION: post.POLICY}),
    (SYNC, {OPTION: 'other'}), (DB, {OPTION: VERSION, post.LOCATOR_FIELD: post.LOCATOR_VERSION})])
def test_disallow_unknown_or_mixed_options(case, opts):
    plan = selection(case)
    plan[research_selection.FIELD][case] = opts
    with pytest.raises(ValueError):
        research_selection.validate(plan)


def cited(monkeypatch, cid):
    from dataclasses import replace
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[cid]
    task = 'Public example with ' + spec.anchors[0] + '.'
    selected = replace(spec, requirement=sha256(task.encode()).hexdigest())
    monkeypatch.setattr(fo, 'catalog', lambda: {cid: selected})
    handoff = {'clear_requirements': [{'type': 'change', 'sources': [
        {'document': 'task', 'start_line': 1, 'end_line': 1, 'quote': task}]}]}
    return profile(cid), selected, task, handoff


@pytest.mark.parametrize('version', [investigation.ADAPTIVE, investigation.RECOVERY])
def test_field_citations_are_mandatory_and_bound(monkeypatch, version):
    cid = DB
    from contractedge.execution import field_observation as fo
    p, spec, task, handoff = cited(monkeypatch, cid)
    p[investigation.FIELD] = version
    assert fo.select(p, handoff, task) == spec
    assert fo.select(p, {}, task) is None
    with pytest.raises(ValueError):
        fo.select(p, handoff, task + '\n')
    for bad in [{'document': 'not-task'}, {'quote': 'wrong'}, {'start_line': 0}, {'quote': 'Public'}]:
        fake = deepcopy(handoff)
        fake['clear_requirements'][0]['sources'][0].update(bad)
        assert fo.select(p, fake, task) is None
    for k in ['source_sha256', 'task_manifest_sha256']:
        other = deepcopy(p)
        other['case'][k] = '0' * 64
        with pytest.raises(ValueError):
            fo.validate(other)
    del p[OPTION]
    assert fo.select(p, handoff, task) is None


def rows():
    return [
        {'id': 'add', 'enable': ['slowquery'], 'disable': [], 'present': True, 'calls': 1},
        {'id': 'remove', 'enable': [], 'disable': ['general'], 'present': True, 'calls': 1},
        {'id': 'replace', 'enable': ['slowquery'], 'disable': ['general'], 'present': True, 'calls': 1},
        {'id': 'unchanged', 'enable': [], 'disable': [], 'present': False, 'calls': 1},
        {'id': 'reordered', 'enable': [], 'disable': [], 'present': False, 'calls': 1},
    ]


def test_request_delta_covers_missing_and_extraneous_fields():
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[DB]
    data = rows()
    assert fo.evaluate(spec, data)['status'] == 'OBSERVED_MATCH'
    data[0].update(enable=['slowquery', 'error'])
    data[1].update(disable=[])
    data[2].update(enable=['slowquery', 'slowquery'])
    data[3].update(present=True)
    data[4].update(present=True, enable=['general', 'error'])
    result = fo.evaluate(spec, data)
    assert result['status'] == 'MISMATCH' and list(result['differences']) == list(spec.modes)
    assert result['differences']['remove']['disable'] == {'expected': ['general'], 'observed': []}
    assert result['differences']['unchanged'] == {'present': {'expected': False, 'observed': True}}


@pytest.mark.parametrize('bad', [
    {'id': 'remove'}, {'enable': 'slowquery'}, {'enable': [[]]}, {'enable': ['untrusted-output']},
    {'calls': True}, {'calls': 2}, {'calls': 0}, {'present': 1}, {'present': False},
    {'status': 'OBSERVED_MATCH'}, {'disable': [None]}])
def test_incomplete_untrusted_or_ambiguous_observation_is_never_success(bad):
    from contractedge.execution import field_observation as fo
    values = rows()
    values[0].update(bad)
    result = fo.summarize(fo.catalog()[DB], fo.PREFIX + json.dumps(values), True)
    assert result['status'] == 'UNOBSERVED'


def capture(spec, data):
    from contractedge.execution import field_observation as fo
    return fo.START + '=== RUN   TestContractEdgePublicFields\n' + fo.PREFIX + json.dumps(data) + fo.END + '0\n'


def test_process_failure_forged_and_duplicate_captures_are_never_success():
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[DB]
    text = capture(spec, rows())
    assert fo.split_output(spec, text, True)[1]['status'] == 'OBSERVED_MATCH'
    assert fo.split_output(spec, text, False)[1]['status'] == 'UNOBSERVED'
    for invalid in (text + text, text[:-2] + '1\n', text[:-2] + '124\n', text[:-1], text + 'noise',
                    text.replace(fo.PREFIX, fo.PREFIX + '[]\n' + fo.PREFIX),
                    text.replace('"id": "add"', '"id":"add","id":"add"'),
                    text.replace(fo.PREFIX, fo.PREFIX + ' ' * 4097),
                    text.replace(fo.PREFIX, ''), 'exit 0\n', ''):
        assert fo.split_output(spec, invalid, True)[1]['status'] == 'UNOBSERVED'


def test_only_named_package_uses_overlay_production_source_is_untouched(tmp_path):
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[DB]
    package = tmp_path / spec.package
    package.mkdir(parents=True)
    original = package / 'arbitrary_test.go'
    original.write_text('unchanged')
    driver = tmp_path / 'driver'
    command = ['sh', '/work/.contractedge-deps/setup/build.sh']
    settings = {'scenarios': [{'name': spec.scenario, 'argv': command}],
                'timeout_seconds': 1200, 'public_mounts': []}
    mounts = []
    args = fo.augment(spec, driver, tmp_path.resolve(), mounts, settings, command)
    assert mounts == [(driver, fo.MOUNT)] and args[-2:] == command
    assert 'timeout -k 3s 120s' in args[3] and 'GOPROXY=off' in args[3]
    assert args[3].index('"$@"') < args[3].index('go test')
    assert original.read_text() == 'unchanged' and not (package / fo.VIRTUAL).exists()
    assert json.loads((driver / 'overlay.json').read_bytes())['Replace'] == {
        '/work/' + spec.package + '/arbitrary_test.go': '',
        '/work/' + spec.package + '/' + fo.VIRTUAL: fo.MOUNT + '/capture.go'}
    assert sha256((driver / 'capture.go').read_bytes()).hexdigest() == spec.digest
    (package / fo.VIRTUAL).symlink_to('missing')
    with pytest.raises(ValueError):
        fo.augment(spec, tmp_path / 'other', tmp_path.resolve(), [], settings, command)
    with pytest.raises(ValueError):
        fo.augment(spec, tmp_path / 'other', tmp_path.resolve(), [], settings, ['bash', 'custom'])
    driver.chmod(0o700)


def test_admission_enforces_limits_without_extra_dispatch(tmp_path, monkeypatch):
    from contractedge.execution import field_observation as fo
    import os
    import shutil
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=3 * 1024**3))
    monkeypatch.setattr(os, 'statvfs', lambda path: SimpleNamespace(f_favail=60000))
    assert fo.admission(tmp_path, 1, 2, 16000, 1320) == 'ADMITTED'
    assert fo.admission(tmp_path, 2, 2, 16000, 1320) == 'FIELD_LIMIT'
    assert fo.admission(tmp_path, 0, 1, 16000, 1320) == 'INSUFFICIENT_FOLLOW_UP'
    assert fo.admission(tmp_path, 0, 2, 15999, 1320) == 'INSUFFICIENT_FOLLOW_UP'
    assert fo.admission(tmp_path, 0, 2, 16000, 1319) == 'ACTION_TIME'
    monkeypatch.setattr(os, 'statvfs', lambda path: SimpleNamespace(f_favail=59999))
    assert fo.admission(tmp_path, 0, 2, 16000, 1320) == 'DISK_RESERVE'


def proof_fixture(output, spec, snapshot, values, fields=True):
    from contractedge.execution import field_observation as fo
    raw = output / 'raw'
    raw.mkdir(parents=True)
    run = SimpleNamespace(stdout='production build\n' + (capture(spec, values) if fields else ''),
                          returncode=0, timed_out=False, output_limited=False)
    data = {'case_id': spec.case, 'private_materials_loaded': False, 'status': 'EXECUTION_PASS',
            'hidden_semantic_evaluation': 'NOT_RUN', 'scenarios': [
                {'scenario': spec.scenario, 'exit_code': 0, 'timed_out': False, 'output_limited': False}]}
    if fields:
        compiler, data['public_fields'] = fo.collect(spec, raw, run)
    else:
        compiler = run.stdout
    (raw / 'public_execution.json').write_text(json.dumps(data))
    (raw / (spec.scenario + '.stdout')).write_text(compiler)
    record = {'case_id': spec.case, 'snapshot_id': snapshot, 'status': 'EXECUTION_PASS',
              'hidden_semantic_evaluation': 'NOT_RUN', 'process_status': 'EXECUTION_PASS',
              'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'}, 'source_unchanged_by_public_build': True,
              'launcher': {'returncode': 0, 'timed_out': False}}
    (output / 'observation.json').write_text(json.dumps(record))
    return record


@pytest.mark.parametrize('bad', ['snapshot', 'case', 'cleanup', 'hidden', 'process', 'compiler',
                                 'missing', 'relabel', 'link', 'changed'])
def test_projection_rejects_ambiguous_or_different_sources(bad, tmp_path):
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[DB]
    values = rows()
    values[2]['disable'] = []
    obs = proof_fixture(tmp_path, spec, 'a' * 64, values)
    assert fo.project(spec, tmp_path, obs, 'a' * 64)['status'] == 'MISMATCH'
    if bad == 'snapshot':
        obs['snapshot_id'] = 'b' * 64
    elif bad == 'case':
        obs['case_id'] = SYNC
    elif bad == 'cleanup':
        obs['runtime_cleanup']['status'] = 'UNKNOWN'
    elif bad == 'hidden':
        obs['hidden_semantic_evaluation'] = 'PASS'
    elif bad == 'process':
        obs['launcher']['timed_out'] = True
    elif bad == 'compiler':
        (tmp_path / 'raw' / (spec.scenario + '.stdout')).write_text('something else\n')
    elif bad == 'relabel':
        f = tmp_path / 'raw/public_execution.json'
        f.write_text(f.read_text().replace('MISMATCH', 'OBSERVED_MATCH'))
    elif bad == 'changed':
        obs['source_unchanged_by_public_build'] = False
    else:
        f = tmp_path / 'raw/public-fields.stream'
        dest = f.rename(tmp_path / 'copy')
        if bad == 'link':
            f.symlink_to(dest)
    with pytest.raises(ValueError):
        fo.project(spec, tmp_path, obs, 'a' * 64)


def test_changed_source_feedback_rechecks_without_touching_manual_calls(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.execution import field_observation as fo
    from contractedge.graph_repair.harness import common_checks, research_fusion
    from contractedge.source.snapshot import compute_snapshot

    p, spec, task, handoff = cited(monkeypatch, DB)
    model = SimpleNamespace(profile=p, n_calls=4)
    source = tmp_path / 'source'
    source.mkdir()
    go = source / 'file.go'
    go.write_text('package example\n')
    environment = tmp_path / 'environment.json'
    environment.write_text('{}')
    seen = []

    def observe(workspace, output, **kwargs):
        snap = compute_snapshot(source).snapshot_id
        seen.append(kwargs)
        values = rows()
        if len(seen) == 1:
            values[0]['enable'] = ['error', 'slowquery']
        return proof_fixture(output, spec, snap, values, fields=bool(kwargs))

    runner = SimpleNamespace(observe=observe)
    checker = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=runner,
        environment=environment, environment_sha256=file_sha(environment), scenario=spec.scenario)
    policy = {'allowed_paths': ['file.go'], 'forbidden_paths': []}
    ordinary = checker.task(task, policy)
    assert 'only the registered production package build' in ordinary
    checker.fields = spec
    checker.field_budget = lambda: (20, 50000, 3500)
    monkeypatch.setattr(fo, 'admission', lambda path, n, *args: 'ADMITTED' if n < 2 else 'FIELD_LIMIT')
    assert 'Standalone ce-public still checks compilation only' in checker.task(task, policy)
    fused = research_fusion.FusedChecks(tmp_path / 'profile', p['research'], handoff,
                                       source, None, None, tmp_path, published_build=checker)
    feedback = public_feedback.Feedback(p, handoff, task, tmp_path, model)
    assert fused.calibrate(float('inf')) and not seen
    assert 'ON_CANDIDATE_CHANGE' in fused.task(task) and spec.digest in fused.task(task)
    assert fused.observe(1, float('inf')) == (None, True) and not seen
    prior = compute_snapshot(source).snapshot_id
    for n, status in enumerate(['MISMATCH', 'OBSERVED_MATCH', 'COMPILED_ONLY'], 2):
        go.write_text('package example\n// ' + str(n) + '\n')
        now = compute_snapshot(source).snapshot_id
        content, closed = fused.observe(n, float('inf'))
        observed = json.loads(content)
        build = observed['public_build']
        assert closed and build['status'] == 'EXECUTION_PASS'
        assert observed['m6_coverage'] == (status if n < 4 else 'UNKNOWN')
        record = {'sequence': n, 'system_observation': content,
                  'literal': {'edits_applied': True, 'before_snapshot': prior, 'candidate_snapshot': now}}
        response = {}
        feedback.observe(record, response, fused.previous_source)
        note = response['public_feedback_note']
        assert note['status'] == status and note['snapshot'] == now
        assert note['scope'] == ('PUBLIC_FIELDS' if n < 4 else 'BUILD_ONLY')
        assert note['prior_check_stale'] == (n != 2)
        if n == 2:
            assert 'add' in note['failed_fields_by_mode']
            assert note['sample_input']['mode'] == 'add'
            assert 'preserve' in note['next'].lower()
            corrupt = deepcopy(observed)
            corrupt['public_build']['public_fields']['snapshot_id'] = prior
            with pytest.raises(ValueError):
                feedback.observe({**record, 'system_observation': json.dumps(corrupt)}, {}, fused.previous_source)
        prior = now
    assert seen == [{'fields': spec}, {'fields': spec}, {}]
    result = {'public_execution_receipt': {'execution_status': 'EXECUTION_PASS', 'snapshot_id': prior}}
    feedback.observe({'sequence': 5}, result, fused.previous_source)
    assert result['public_feedback_note']['scope'] == 'BUILD_ONLY'
    assert result['public_feedback_note']['status'] == 'COMPILED_ONLY'


def test_unstarted_field_probe_does_not_consume_its_opportunity(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.execution import field_observation as fo
    from contractedge.graph_repair.harness import common_checks
    from contractedge.source.snapshot import compute_snapshot
    source = tmp_path / 'source'
    source.mkdir()
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    spec = fo.catalog()[DB]
    records = []

    def observe(workspace, output, **kwargs):
        shot = compute_snapshot(source).snapshot_id
        records.append(kwargs)
        if len(records) > 2:
            return proof_fixture(output, spec, shot, rows(), fields=bool(kwargs))
        raw = output / 'raw'
        raw.mkdir(parents=True)
        failed = SimpleNamespace(stdout='', returncode=1, timed_out=False, output_limited=False)
        _, proof = fo.collect(spec, raw, failed)
        (raw / (spec.scenario + '.stdout')).write_text('')
        (raw / 'public_execution.json').write_text(json.dumps({
            'status': 'EXECUTION_FAILED', 'private_materials_loaded': False, 'public_fields': proof,
            'case_id': spec.case, 'hidden_semantic_evaluation': 'NOT_RUN',
            'scenarios': [{'scenario': spec.scenario, 'exit_code': 1, 'timed_out': False, 'output_limited': False}]}))
        return {'status': 'EXECUTION_FAILED', 'snapshot_id': shot,
                'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'},
                'launcher': {'returncode': 1, 'timed_out': False}}

    checker = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=SimpleNamespace(observe=observe),
        environment=env, environment_sha256=file_sha(env), scenario=spec.scenario)
    checker.fields = spec
    checker.field_budget = lambda: (10, 50000, 3400)
    monkeypatch.setattr(fo, 'admission', lambda path, n, *args: 'ADMITTED' if n < 2 else 'FIELD_LIMIT')
    for i in range(5):
        (source / 'file.go').write_text('package example\n// ' + str(i))
        note, closed = checker.observe(i+1, float('inf'))
        assert closed and json.loads(note)['status'] == ('EXECUTION_FAILED' if i < 2 else 'EXECUTION_PASS')
        assert json.loads(note)['public_field_checks_left'] == (2, 2, 1, 0, 0)[i]
        assert ('public_field_notice' in json.loads(note)) == (i >= 3)
    assert records == [{'fields': spec}] * 4 + [{}]


@pytest.mark.parametrize('cid', [SYNC, 'R3-KPT-4746'])
def test_offline_observers_cannot_be_enabled_for_live(cid):
    from contractedge.execution import field_observation as fo

    assert cid in fo.catalog()
    with pytest.raises(ValueError):
        research_selection.validate(selection(cid))
    with pytest.raises(ValueError):
        public_feedback.validate(profile(cid))


def test_kpt_controls_distinguish_null_absent_and_ordinary():
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()['R3-KPT-4746']
    valid = [{'id': mode, **expected} for mode, expected in spec.modes.items()]
    assert fo.evaluate(spec, valid)['status'] == 'OBSERVED_MATCH'
    for i, alternative in enumerate(('absent', 'null', 'other')):
        changed = deepcopy(valid)
        changed[i]['option'] = alternative
        assert list(fo.evaluate(spec, changed)['differences']) == [changed[i]['id']]
    valid[0]['revision'] = 'old'
    assert 'revision' in fo.evaluate(spec, valid)['differences']['opt-in']


def test_sample_input_is_the_original_pair_for_the_first_mismatch_only():
    from contractedge.execution import field_observation as fo
    spec = fo.catalog()[DB]
    data = rows()
    assert 'sample_input' not in fo.evaluate(spec, data)
    data[1]['disable'] = []
    data[3]['present'] = True
    result = fo.evaluate(spec, data)
    assert result['sample_input'] == {'mode': 'remove', 'current': ['error', 'general'], 'desired': ['error']}
    assert list(result['differences']) == ['remove', 'unchanged']
    data[1]['disable'] = ['general']
    data[3]['present'] = False
    assert 'sample_input' not in fo.evaluate(spec, data)


@pytest.mark.parametrize('fields_enabled', [False, True])
def test_restored_initial_source_keeps_public_build_and_field_slot(tmp_path, monkeypatch, fields_enabled):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.execution import field_observation as fo
    from contractedge.graph_repair.harness import common_checks, research_fusion
    from contractedge.source.snapshot import compute_snapshot

    p, spec, task, handoff = cited(monkeypatch, DB)
    source = tmp_path / 'source'
    source.mkdir()
    first, second = source / 'one.go', source / 'two.go'
    original = 'package example\n'
    first.write_text(original)
    second.write_text(original)
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    calls = []

    def observe(workspace, output, **kwargs):
        current = compute_snapshot(source).snapshot_id
        calls.append((current, kwargs))
        values = rows()
        if len(calls) == 1:
            values[0]['enable'] = ['error', 'slowquery']
        return proof_fixture(output, spec, current, values, fields=bool(kwargs))

    checker = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=SimpleNamespace(observe=observe),
        environment=env, environment_sha256=file_sha(env), scenario=spec.scenario)
    if fields_enabled:
        checker.fields = spec
        checker.field_budget = lambda: (20, 50000, 3500)
    monkeypatch.setattr(fo, 'admission', lambda path, n, *args: 'ADMITTED' if n < 2 else 'FIELD_LIMIT')
    fused = research_fusion.FusedChecks(tmp_path / 'profile', p['research'], handoff,
                                       source, None, None, tmp_path, published_build=checker)
    assert fused.calibrate(float('inf')) and not calls
    initial = compute_snapshot(source).snapshot_id

    def check(n, status, skipped=None):
        snapshot = compute_snapshot(source).snapshot_id
        content, closed = fused.observe(n * 10, float('inf'))
        assert closed and len(calls) == n
        observation = json.loads(content)
        build = observation['public_build']
        assert build['status'] == 'EXECUTION_PASS' and build['public_snapshot_id'] == snapshot
        probe = fields_enabled and status != 'UNKNOWN'
        assert calls[-1] == (snapshot, {'fields': spec} if probe else {})
        assert observation['m6_coverage'] == (status if probe else 'UNKNOWN')
        if probe:
            assert build['public_fields']['snapshot_id'] == snapshot
        else:
            assert 'public_fields' not in build and build['scope'] == 'PUBLISHED_BUILD_ONLY'
        assert build.get('public_fields_skipped') == (skipped if fields_enabled else None)
        if fields_enabled:
            assert build['public_field_checks_left'] == (1, 1, 0, 0)[n - 1]
            notice = build.get('public_field_notice', '')
            if n == 1:
                assert not notice
            elif n == 2:
                assert 'initial source' in notice and 'no field check' in notice
            else:
                assert 'this run' in notice and 'ce-public' in notice and 'cannot' in notice
        else:
            assert 'public_field_checks_left' not in build and 'public_field_notice' not in build

    first.write_text(original + '// first attempt\n')
    check(1, 'MISMATCH')
    first.write_text(original)
    assert compute_snapshot(source).snapshot_id == initial
    check(2, 'UNKNOWN', 'RESTORED_INITIAL_SOURCE')
    assert checker.field_attempts == int(fields_enabled)
    assert fused.observe(21, float('inf')) == (None, True) and len(calls) == 2
    second.write_text(original + '// another edit\n')
    check(3, 'OBSERVED_MATCH')
    second.write_text(original + '// final edit\n')
    check(4, 'UNKNOWN', 'FIELD_LIMIT')
    assert checker.field_attempts == 2 * int(fields_enabled)
    events = [json.loads(line) for line in (checker.out / 'actions.jsonl').read_text().splitlines()]
    assert events[1]['status'] == 'EXECUTED' and events[2]['status'] == 'UNCHANGED'
    if fields_enabled:
        assert events[1]['field_admission'] == 'RESTORED_INITIAL_SOURCE'
    else:
        assert all('field_admission' not in event for event in events)
