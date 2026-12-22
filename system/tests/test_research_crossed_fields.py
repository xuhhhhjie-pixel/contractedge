"""Public observations must distinguish correlated fields without grading robustness probes."""
import json
from types import SimpleNamespace

import pytest

from contractedge.execution import field_observation as fo
from contractedge.graph_repair.harness import investigation, public_feedback
from tests.test_research_public_fields import profile, proof_fixture
from tests.test_research_public_transitions import BLOCK, TASKS, handoff, research_selection, selection

ALARM = 'R4-ACK-CLOUDWATCH-2985'
METHOD = 'public-fields-crossed-v1'
TASK = ('When a MetricAlarm declaration changes the tags of an existing managed alarm, its update path '
        'must make the externally stored tag keys and values match the declaration. Tag additions, value '
        'changes, and removals must take effect. When the desired tags remain unchanged, the update path '
        'must preserve the existing external tag set.\n')


def registered(cid):
    spec = fo.registered(cid, METHOD)
    assert spec is not None
    return spec


def inputs(cid):
    spec = registered(cid)
    return profile(**{fo.OPTION: METHOD, investigation.FIELD: investigation.EVIDENCE,
                      'case': {'id': cid, 'task_manifest_sha256': spec.manifest, 'source_sha256': spec.source},
                      'tools': {'public_seconds': 900 if cid == ALARM else 1200},
                      'shared_public': {'kind': 'published-build', 'scenario': spec.scenario,
                                        'environment_sha256': spec.environment}})


@pytest.mark.parametrize('cid', [BLOCK, ALARM])
def test_only_new_research_slots_with_public_grounding(cid):
    research_selection.validate(selection(cid, METHOD))
    conf, spec = inputs(cid), registered(cid)
    assert fo.validate(conf) == spec
    task = TASK if cid == ALARM else TASKS[cid]
    assert fo.select(conf, handoff(('change', task.strip())), task) == spec
    assert fo.select(conf, handoff(('change', spec.anchors[0])), task) is None
    assert fo.select(conf, handoff(('preserve', task.strip())), task) is None
    assert fo.validate({k: v for k, v in conf.items() if k != fo.OPTION}) is None
    with pytest.raises(ValueError):
        fo.select(conf, handoff(('change', task)), task + ' ')
    for bad in ({'tools': {'public_seconds': 1200 if cid == ALARM else 900}},
                {'fusion_pair': {'arm': 'BASELINE'}}, {'research_fusion': False},
                {'public_dependency_locator': 'x'}, {'post_edit_public_validation': True},
                {'case': {**conf['case'], 'source_sha256': 'f' * 64}}):
        with pytest.raises(ValueError):
            fo.validate({**conf, **bad})
    assert not fo.registered('RW-ARGO-CD-27136', METHOD)
    assert not fo.registered(ALARM, fo.TRANSITIONS)


def block_rows():
    return [dict(id=k, **v) for k, v in registered(BLOCK).modes.items()]


def alarm_rows():
    return [dict(id=name, tags=tags, off_target_write=False, update_error=False)
            for name, tags in [('add', {'env': 'prod', 'owner': 'team'}), ('change', {'env': 'stage'}),
                               ('remove', {'env': 'prod'}), ('clear', {}), ('mixed', {'env': 'stage', 'owner': 'team'}),
                               ('preserve', {'env': 'prod', 'external': 'retain'})]] + [
        {'id': 'manager-account-unset', 'write': 'matched_target'}]


def test_disagreeing_versions_detect_wal_read_and_disk_only_mismatch():
    spec = registered(BLOCK)
    rows = block_rows()
    assert len(rows) == 5 and len(fo.variants()[BLOCK].modes) == 3
    assert spec.digest != fo.variants()[BLOCK].digest
    assert fo.evaluate(spec, rows)['status'] == 'OBSERVED_MATCH'
    rows[-2]['completed'] = rows[-2]['persisted'] = 'vParquet4'
    rows[-1]['persisted'] = 'vParquet5'
    result = fo.evaluate(spec, rows)
    assert result['sample_input'] == {'mode': 'block5-wal4', 'block_config.version': 'vParquet5',
                                      'wal.version': 'vParquet4'}
    assert list(result['differences']) == ['block5-wal4', 'block4-wal5']
    assert set(result['differences']['block4-wal5']) == {'persisted'}
    assert fo.evaluate(fo.variants()[BLOCK], rows[:3])['status'] == 'OBSERVED_MATCH'


def test_changed_tags_and_non_tag_update_use_different_expectations():
    spec = registered(ALARM)
    rows = alarm_rows()
    assert fo.evaluate(spec, rows)['status'] == 'OBSERVED_MATCH'
    rows[5]['tags'].pop('external')
    result = fo.evaluate(spec, rows)
    assert result['status'] == 'MISMATCH'
    assert result['sample_input']['external_before']['external'] == 'retain'
    assert result['sample_input']['desired'] == {'env': 'prod'}
    assert result['differences']['preserve']['tags']['expected']['external'] == 'retain'
    rows[0]['off_target_write'] = True
    assert fo.evaluate(spec, rows)['differences']['add']['off_target_write']['observed'] is True


def test_partial_manager_is_diagnostic_only():
    rows = alarm_rows()
    for outcome in ('wrong_target', 'no_write', 'unobserved'):
        rows[-1]['write'] = outcome
        result = fo.evaluate(registered(ALARM), rows)
        assert result['status'] == 'OBSERVED_MATCH' and result['differences'] == {}
        assert result['diagnostic_only'] == {'manager-account-unset': outcome}


@pytest.mark.parametrize('cid,make_rows', [(ALARM, alarm_rows), (BLOCK, block_rows)])
def test_invalid_wire_cannot_signal_a_public_match(cid, make_rows):
    spec = registered(cid)
    rows = make_rows()
    def parse(items, ok=True):
        return fo.summarize(spec, fo.PREFIX + json.dumps(items), ok)['status']
    assert parse(rows) == 'OBSERVED_MATCH'
    assert parse(rows, False) == 'UNOBSERVED'
    for bad in (rows[:-1], rows[::-1], [rows[0], *rows], [], {}, None, [dict(rows[0], status='PASS'), *rows[1:]]):
        assert parse(bad) == 'UNOBSERVED'
    if cid == ALARM:
        for bad in ({'tags': {'env': 'untrusted-message'}}, {'tags': []},
                    {'off_target_write': 0}, {'update_error': 1}):
            assert parse([dict(rows[0], **bad), *rows[1:]]) == 'UNOBSERVED'
        assert parse([*rows[:-1], dict(rows[-1], write='MATCH')]) == 'UNOBSERVED'
    else:
        rows[-1]['persisted'] = 'unknown'
        assert parse(rows) == 'UNOBSERVED'


@pytest.mark.parametrize('cid,make_rows', [(ALARM, alarm_rows), (BLOCK, block_rows)])
def test_all_failed_produces_a_bounded_actionable_receipt_and_expires(cid, make_rows, tmp_path):
    spec = registered(cid)
    conf = inputs(cid)
    task = TASK if cid == ALARM else TASKS[cid]
    model = SimpleNamespace(profile=conf, n_calls=6)
    feedback = public_feedback.Feedback(conf, handoff(('change', task.strip())), task, tmp_path, model)
    previous = '0' * 64
    for seq, status in enumerate(('MISMATCH', 'OBSERVED_MATCH', 'COMPILED_ONLY'), 1):
        source, snap = str(seq + 3) * 64, str(seq) * 64
        build = {'status': 'EXECUTION_PASS', 'public_snapshot_id': snap, 'source_sha256': source,
                 'scope': 'PUBLISHED_BUILD_ONLY', 'public_field_checks_left': max(2 - seq, 0)}
        if seq < 3:
            folder = tmp_path / str(seq)
            rows = make_rows()
            if seq == 1:
                if cid == ALARM:
                    for row in rows[:-1]:
                        row.update(tags={'old': 'remove', 'external': 'retain', 'owner': 'retain', 'env': 'retain'},
                                   off_target_write=True, update_error=True)
                    rows[-1]['write'] = 'wrong_target'
                else:
                    for row in rows:
                        row.update(completed='vParquet3', persisted='vParquet3')
            receipt = proof_fixture(folder, spec, snap, rows)
            proof = fo.project(spec, folder, receipt, snap)
            with pytest.raises(ValueError):
                fo.project(spec, folder, receipt, previous)
            build.update(scope='PUBLISHED_BUILD_AND_FIELDS', public_fields=proof)
        else:
            build['public_fields_skipped'] = 'FIELD_LIMIT'
        record = {'sequence': seq, 'system_observation': json.dumps({'public_build': build}),
                  'literal': {'edits_applied': True, 'before_snapshot': previous, 'candidate_snapshot': snap}}
        result = {}
        feedback.observe(record, result, source)
        note = result['public_feedback_note']
        assert len(json.dumps(json.dumps(note)).encode()) + 100 <= feedback.preview_bytes
        assert note['snapshot'] == snap and note['status'] == status
        assert note['public_field_checks_left'] == max(2 - seq, 0)
        assert note['prior_check_stale'] is (seq > 1)
        if seq == 1:
            assert note['sample_input']['mode'] in note['failed_fields_by_mode']
            assert set(note['failed_fields_by_mode']) | set(note.get('other_mismatches', [])) == set(spec.modes)
            if cid == ALARM:
                assert note['diagnostic_only']['manager-account-unset'] == 'wrong_target'
        elif seq == 2:
            assert not note['failed_fields_by_mode'] and 'sample_input' not in note
        else:
            assert note['scope'] == 'BUILD_ONLY' and 'diagnostic_only' not in note
        previous = snap


def test_exact_public_build_is_preserved_before_the_overlay(tmp_path):
    spec = registered(ALARM)
    command = ['sh', '/work/.contractedge-deps/setup/build.sh', './pkg/resource/metric_alarm']
    conf = {'timeout_seconds': 900, 'public_mounts': [], 'scenarios': [{'name': spec.scenario, 'argv': command}]}
    src = tmp_path / 'src'
    package = src / spec.package
    package.mkdir(parents=True)
    for cmd, cfg in ((command[:-1], conf), (command + ['--other'], conf),
                     (command, dict(conf, timeout_seconds=1200))):
        with pytest.raises(ValueError):
            fo.augment(spec, tmp_path / 'driver', src, [], cfg, cmd)
    args = fo.augment(spec, tmp_path / 'driver', src, [], conf, command)
    assert args[-3:] == command
    assert 'CGO_ENABLED' not in args[3]
    assert args[3].index('"$@"') < args[3].index('go test')
    assert 'ResourceARN' in spec.program


def test_previous_tempo_capture_program_unchanged():
    assert fo.variants()[BLOCK].digest == 'd31978975477c1e5c480074b8c97f10c6c6da1889dfd86167db3f2e0bdce4c96'


@pytest.mark.parametrize('cid,make_rows', [(BLOCK, block_rows), (ALARM, alarm_rows)])
def test_unchanged_skip_and_repair_through_public_boundary(cid, make_rows, tmp_path, monkeypatch):
    from jinja2 import Template
    from contractedge.dataset.benchmark import file_sha
    from contractedge.graph_repair.harness import common_checks, research_fusion
    from contractedge.source.snapshot import compute_snapshot

    task = TASK if cid == ALARM else TASKS[cid]
    quote = handoff(('change', task.strip()))
    conf = inputs(cid)
    model = SimpleNamespace(profile=conf, n_calls=4)
    source = tmp_path / 'source'
    source.mkdir()
    go = source / 'unit.go'
    go.write_text('package sample\n')
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    spec = fo.select(conf, quote, task)
    seen = []

    def observe(workspace, output, **kwargs):
        seen.append(kwargs)
        data = make_rows()
        if len(seen) == 1:
            if cid == ALARM:
                data[-1]['write'] = 'wrong_target'
            else:
                data[-2]['persisted'] = 'vParquet4'
        return proof_fixture(output, spec, compute_snapshot(source).snapshot_id, data, fields=bool(kwargs))

    checker = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=SimpleNamespace(observe=observe),
        environment=env, environment_sha256=file_sha(env), scenario=spec.scenario)
    checker.fields = spec
    checker.field_budget = lambda: (20, 50000, 3500)
    monkeypatch.setattr(fo, 'admission', lambda path, n, *args: 'ADMITTED' if n < 2 else 'FIELD_LIMIT')
    fused = research_fusion.FusedChecks(tmp_path / 'profile', conf['research'], quote,
                                       source, None, None, tmp_path, published_build=checker)
    feedback = public_feedback.Feedback(conf, quote, task, tmp_path, model)
    assert fused.calibrate(float('inf'))
    assert spec.digest in fused.task(task) and METHOD in fused.task(task)
    assert fused.observe(1, float('inf')) == (None, True)
    old = compute_snapshot(source).snapshot_id
    first = 'MISMATCH' if cid == BLOCK else 'OBSERVED_MATCH'
    for seq, expected in enumerate([first, 'OBSERVED_MATCH', 'COMPILED_ONLY'], 2):
        go.write_text(f'package sample\n// revision {seq}\n')
        snap = compute_snapshot(source).snapshot_id
        body, closed = fused.observe(seq, float('inf'))
        assert closed and json.loads(body)['m6_coverage'] == (expected if seq < 4 else 'UNKNOWN')
        record = {'sequence': seq, 'system_observation': body,
                  'literal': {'edits_applied': True, 'before_snapshot': old, 'candidate_snapshot': snap}}
        reply = {}
        feedback.observe(record, reply, fused.previous_source)
        note = reply['public_feedback_note']
        assert note['status'] == expected and note['snapshot'] == snap
        if seq == 2 and cid == ALARM:
            assert note['diagnostic_only'] == {'manager-account-unset': 'wrong_target'}
            assert not note['failed_fields_by_mode']
        rendered = Template(public_feedback.NOTE_TEMPLATE).render(output=reply)
        feedback.project(rendered, note)
        old = snap
    assert seen == [{'fields': spec}, {'fields': spec}, {}]
    manual = {'public_execution_receipt': {'execution_status': 'EXECUTION_PASS', 'snapshot_id': old}}
    feedback.observe({'sequence': 5}, manual, fused.previous_source)
    assert manual['public_feedback_note']['status'] == 'COMPILED_ONLY'
    assert 'diagnostic_only' not in manual['public_feedback_note']
