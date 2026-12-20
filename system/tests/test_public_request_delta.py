"""Public-only fixtures. No weak verdict from a build, stdout label, or partial request."""
from hashlib import sha256
import json
from pathlib import Path
import time
from types import SimpleNamespace

from jinja2 import Template
import pytest

from contractedge.execution import alarm_request as alarm, rds_request as rds, request_delta as delta
from contractedge.graph_repair.harness import common_checks, public_feedback as fb, request_observation as obs


def profile():
    return {
        'case': {'id': rds.CASE, 'source_sha256': rds.SOURCE,
                 'task_manifest_sha256': rds.MANIFEST},
        'shared_public': {'kind': 'published-build', 'scenario': rds.SCENARIO,
                          'environment_sha256': rds.ENVIRONMENT},
        'tools': {'public_seconds': 1200}, 'research': {'m4': {'kind': 'unregistered'}},
        'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': True,
        'round_unit': {'number': 1}, 'public_execution_feedback': 'public-execution-receipt-v1',
        fb.FIELD: fb.FOCUSED, delta.OPTION: delta.VERSION,
    }


def observations():
    def capture(tag, add, remove):
        return {'id': tag, 'enable': add, 'disable': remove, 'present': bool(add or remove), 'calls': 1}
    return [capture('add', ['slowquery'], []), capture('remove', [], ['general']),
            capture('replace', ['slowquery'], ['general']), capture('unchanged', [], []),
            capture('reordered', [], [])]


def test_observation_is_checked_on_host():
    rows = observations()
    assert all(x['status'] == 'PASS' for x in rds.compare(rows))
    for r in rows:
        r.update(enable=[], disable=[], present=False)
    assert [p['id'] for p in rds.compare(rows) if p['status'] == 'FAIL'] == ['add', 'remove', 'replace']
    rows = observations()
    rows[4]['present'] = True
    assert rds.compare(rows)[4]['status'] == 'FAIL'


@pytest.mark.parametrize('change', [
    lambda r: r.pop(), lambda r: r.append(r[0]), lambda r: r[2].update(id='add'),
    lambda r: r[2].update(calls=True), lambda r: r[2].update(calls=0),
    lambda r: r[2].update(present=1), lambda r: r[2].update(enable=['untrusted\\nmessage']),
    lambda r: r[2].update(status='PASS'), lambda r: r[2].update(disable='general'),
    lambda r: r[2].update(present=False), lambda r: r[2].update(enable=None),
])
def test_unreliable_or_foreign_data_cannot_earn_coverage(change):
    rows = observations()
    change(rows)
    with pytest.raises(ValueError):
        rds.compare(rows)


@pytest.mark.parametrize('group,key,value', [
    ('case', 'id', 'R4-PROVIDER-AWS-2214'), ('case', 'source_sha256', 'b' * 64),
    ('case', 'task_manifest_sha256', 'c' * 64), ('shared_public', 'environment_sha256', 'e' * 64),
    ('shared_public', 'kind', 'published-bridge'), ('shared_public', 'scenario', 'other'),
    ('fusion_pair', 'arm', 'BASELINE'), ('tools', 'public_seconds', 300),
    ('research', 'm4', {'kind': 'offline-krusty'}),
    (None, fb.FIELD, fb.VERSION), (None, delta.OPTION, None),
    (None, delta.OPTION, 'v2'), (None, 'post_edit_public_validation', 'post-edit-public-validation-v1'),
])
def test_only_explicit_frozen_research(group, key, value):
    p = profile()
    fb.validate(p)
    (p[group] if group else p)[key] = value
    with pytest.raises(ValueError):
        fb.validate(p)


def receipt(root, rows, snapshot):
    files = root/rds.IDENTITY
    files.mkdir(parents=True)
    (files/'main.go').write_text(rds.PROGRAM)
    (files/'stdout').write_text(json.dumps(rows))
    reports = [{'probe_id': rds.IDENTITY, 'probe_sha256': rds.PROGRAM_SHA,
                'boundary': rds.BOUNDARY, 'snapshot_id': snapshot,
                'scenario': rds.SCENARIO, 'status': 'COMPLETE', 'returncode': 0,
                'output_limited': False, 'timed_out': False, 'checks': [
                    {**item, 'statement': delta.specification(rds)['checks'][item['id']]}
                    for item in rds.compare(rows)]}]
    data = {'schema_version': 'ce.method_behavior_probes.v1', 'case_id': rds.CASE,
            'snapshot_id': snapshot, 'status': 'COMPLETE', 'elapsed_seconds': 12.2,
            'source_unchanged': True, 'private_materials_loaded': False,
            'hidden_semantic_evaluation': 'NOT_RUN', 'probes': reports,
            'cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'}}
    (root/'report.json').write_text(json.dumps(data))
    return data


@pytest.mark.parametrize('bad', [
    lambda r: r.update(snapshot_id='stale'), lambda r: r.update(case_id='other'),
    lambda r: r.update(private_materials_loaded=True),
    lambda r: r.update(hidden_semantic_evaluation='PASS'),
    lambda r: r.update(source_unchanged=False), lambda r: r['cleanup'].update(status='UNKNOWN'),
    lambda r: r['probes'][0].update(snapshot_id='old'),
    lambda r: r['probes'][0].update(timed_out=True), lambda r: r['probes'][0].update(output_limited=True),
    lambda r: r['probes'][0].update(probe_sha256='unknown'), lambda r: r['probes'][0].update(returncode=True),
    lambda r: r['probes'][0]['checks'][0].update(status='FAIL'),
])
def test_stale_or_unconfirmed_probe_never_yields_positive_feedback(tmp_path, bad):
    r = receipt(tmp_path, observations(), 'before')
    bad(r)
    (tmp_path/'report.json').write_text(json.dumps(r))
    with pytest.raises(ValueError):
        obs.checked_results(rds, r, tmp_path, 'before')


def test_capture_is_recomputed_and_unknown_stays_unknown(tmp_path):
    r = receipt(tmp_path, observations(), 'snap')
    (tmp_path/rds.IDENTITY/'stdout').write_text('[]')
    with pytest.raises(ValueError):
        obs.checked_results(rds, r, tmp_path, 'snap')
    r.update(status='PROBE_ERROR')
    r['probes'][0].update(status='PROBE_ERROR', returncode=1, checks=[])
    (tmp_path/'report.json').write_text(json.dumps(r))
    assert obs.project(rds, obs.checked_results(rds, r, tmp_path, 'snap'))['status'] == 'UNOBSERVED'


def test_ambiguous_data_rejected():
    for s in ['[' * 4100, '{"calls":1,"calls":3}', '[]\n[]']:
        with pytest.raises(ValueError):
            delta.from_stdout(rds, s)


def observation_setup(root, monkeypatch, *, cite=True):
    task = 'Check log-export changes.'
    monkeypatch.setattr(rds, 'REQUIREMENT', sha256(task.encode()).hexdigest())
    p = {**profile(), 'budget': {'calls': 250}, 'model': {'request_seconds': 300}}
    model = SimpleNamespace(profile=p, deadline=time.monotonic()+2400, n_calls=20)
    source = {'document': 'task', 'start_line': 1, 'end_line': 1, 'quote': task}
    h = {'clear_requirements': [{'type': 'change', 'sources': [source]}]} if cite else {}
    ws = root/'copy'
    ws.mkdir()
    (ws/'source').mkdir()
    (ws/'workspace.json').write_text(json.dumps({'source_root': str(ws/'source')}))
    return fb.Feedback(p, h, task, root, model, request_context=(ws, root))


def edit(i, snapshot, execution='EXECUTION_PASS'):
    build = {'public_snapshot_id': snapshot, 'source_sha256': 's', 'status': execution}
    return {'sequence': i, 'start_monotonic': time.monotonic(),
            'literal': {'candidate_snapshot': snapshot, 'edits_applied': True, 'before_snapshot': 'a'},
            'system_observation': json.dumps({'public_build': build})}


def test_only_new_edits_receive_request_feedback_and_recheck(tmp_path, monkeypatch):
    fbk = observation_setup(tmp_path, monkeypatch)
    frozen = SimpleNamespace(snapshot_id='b')
    monkeypatch.setattr(obs, 'compute_snapshot', lambda src: frozen)
    monkeypatch.setattr(common_checks, 'source_tree_sha', lambda src: 's')
    calls = []

    def fake(workspace, directory, tools, specs, timeout_seconds):
        assert specs == [delta.specification(rds)] and timeout_seconds == 480
        assert (directory.parent/'intent.json').exists()
        calls.append(frozen.snapshot_id)
        rows = observations()
        if len(calls) == 1:
            rows[0].update(enable=[], present=False)
        return receipt(directory, rows, frozen.snapshot_id)

    monkeypatch.setattr(obs.probes, 'run_method_probes', fake)
    monkeypatch.setattr(obs.os, 'statvfs', lambda _: SimpleNamespace(
        f_bavail=5000000, f_frsize=4096, f_favail=1000000))
    assert fbk.guide()
    assert fbk.scope == 'BUILD_ONLY'
    assert fbk.request_observer.active
    for i, (snapshot, state) in enumerate([('b', 'MISMATCH'), ('b', 'NOT_RUN'),
                                          ('c', 'OBSERVED_MATCH'), ('d', 'NOT_RUN')], 1):
        frozen.snapshot_id = snapshot
        result = {}
        record = edit(i, snapshot)
        fbk.observe(record, result, 's')
        note = result['public_feedback_note']
        assert note['status'] == 'COMPILED_ONLY' and note['snapshot'] == snapshot
        supplement = note['supplemental_request']
        assert supplement['status'] == state
        if i == 1:
            assert supplement['failed'] == ['add']
            assert supplement['example']['expected']['enable'] == ['slowquery']
            assert supplement['example']['observed']['enable'] == []
        elif i == 2:
            assert supplement['reason'] == 'SNAPSHOT_ALREADY_ATTEMPTED'
        elif i == 3:
            assert note['prior_check_stale'] is True
        else:
            assert supplement['reason'] == 'LIMIT'
        raw = Template(fb.NOTE_TEMPLATE).render(output=result)
        assert len(json.dumps(raw).encode()) < fbk.preview_bytes
        fbk.project(raw, note)
    assert calls == ['b', 'c']
    assert len((tmp_path/'public-feedback-projections.jsonl').read_text().splitlines()) == 4


def test_no_extra_run_without_verified_edit_or_citation(tmp_path, monkeypatch):
    f = observation_setup(tmp_path, monkeypatch, cite=False)
    result = {}
    f.observe(edit(1, 'a'), result, 's')
    assert result == {}
    f.observe(edit(2, 'b'), result, 's')
    assert result['public_feedback_note']['supplemental_request']['reason'] == 'MISSING_PUBLIC_CITATION'
    explicit = {'public_execution_receipt': {'execution_status': 'EXECUTION_PASS', 'snapshot_id': 'b'}}
    f.observe({'sequence': 3}, explicit, 's')
    assert 'supplemental_request' not in explicit['public_feedback_note']
    assert not f.request_observer.started
    with pytest.raises(ValueError):
        f.observe(edit(4, 'c'), {}, 'new-source')


def test_time_calls_space_and_snapshot_gates(tmp_path, monkeypatch):
    f = observation_setup(tmp_path, monkeypatch)
    f.model.n_calls = 249
    def reason(n):
        result = {}
        f.observe(edit(n, 'snap'), result, 's')
        return result['public_feedback_note']['supplemental_request']['reason']
    assert reason(1) == 'INSUFFICIENT_BUDGET'
    f.model.n_calls = 20
    f.model.deadline = time.monotonic()+1110
    assert reason(2) == 'INSUFFICIENT_BUDGET'
    f.model.deadline += 800
    fs = SimpleNamespace(f_bavail=100, f_frsize=4096, f_favail=1000)
    monkeypatch.setattr(obs.os, 'statvfs', lambda _: fs)
    assert reason(3) == 'INSUFFICIENT_SPACE'
    fs.f_bavail, fs.f_favail = 5000000, 1000000
    monkeypatch.setattr(obs, 'compute_snapshot', lambda src: SimpleNamespace(snapshot_id='other'))
    with pytest.raises(ValueError, match='Changed request'):
        reason(4)
    assert not f.request_observer.started


def test_disabled_configuration_preserves_feedback_and_needs_no_runner(tmp_path):
    p = profile()
    p.pop(delta.OPTION)
    f = fb.Feedback(p, {}, '', tmp_path, SimpleNamespace(profile={'budget': {'calls': 250}}, n_calls=18))
    result = {}
    f.observe(edit(1, 'b'), result, 's')
    assert f.request_observer is None
    assert 'supplemental_request' not in result['public_feedback_note']
    assert not (tmp_path/'request-observations').exists()


def test_existing_alarm_compare_final_state_not_a_prescribed_algorithm():
    rows = [{'id': name, 'read_matched': False, 'tag_delta': True, 'external': dict(goal)}
            for name, (_, goal) in alarm.MODES.items()]
    # The public requirement is the stored state. No specific SDK call is mandatory.
    assert all(c['status'] == 'PASS' for c in alarm.compare(rows))
    for row in rows:
        row['external'] = alarm.BASE
    changed = alarm.compare(rows)
    note = obs.project(alarm, changed)
    assert note['failed'] == ['add', 'change', 'remove', 'remove_all', 'mixed']
    assert note['example']['observed']['external'] == alarm.BASE
    assert note['example']['expected']['external']['tier'] == 'service'
    for value in ({'untrusted': 'content'}, {'stage': 'unrecognized'}, False):
        rows[0]['external'] = value
        with pytest.raises(ValueError):
            alarm.compare(rows)


@pytest.mark.parametrize('adapter', [rds, alarm])
def test_selector_is_research_only_and_cannot_change_other_methods(adapter, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]/'release'))
    import research_selection as rs
    from contractedge.graph_repair.harness import investigation as inv
    key = adapter.CASE
    option = {delta.OPTION: delta.VERSION}
    unit = {'planning_unit': 1, 'planning_seed_only': 110,
            'case_order': [key], 'arm_order': [{'case': key, 'arm': 'RESEARCH'}]}
    selection = {'mode': 'research', inv.FIELD: 'investigation-window-v3',
                 fb.FIELD: fb.FOCUSED, 'units': [unit], rs.FIELD: {key: option}}
    assert rs.unit_options(selection, 1, [key], 110) == {key: option}
    for change in ({'mode': 'baseline'}, {fb.FIELD: fb.VERSION},
                   {rs.FIELD: {key: {delta.OPTION: 'unknown'}}},
                   {rs.FIELD: {key: {**option, 'public_dependency_locator': 'public-dependency-locator-v1'}}}):
        with pytest.raises(ValueError):
            rs.validate({**selection, **change})
    wrong = 'unregistered'
    unit.update(case_order=[wrong], arm_order=[{'case': wrong, 'arm': 'RESEARCH'}])
    with pytest.raises(ValueError):
        rs.validate({**selection, rs.FIELD: {wrong: option}})


def test_reject_workspace_overlay_collision_and_spec_substitution(tmp_path, monkeypatch):
    src, inputs = tmp_path/'source', tmp_path/'inputs'
    (src/rds.PACKAGE).mkdir(parents=True)
    inputs.mkdir()
    (inputs/'environment.json').write_text('{"public_mounts":[]}')
    (inputs/'requirement.md').write_text('log-export')
    for name, key in [('environment.json', 'ENVIRONMENT'), ('requirement.md', 'REQUIREMENT')]:
        monkeypatch.setattr(rds, key, sha256((inputs/name).read_bytes()).hexdigest())
    ws = {'case_id': rds.CASE, 'source_sha256': rds.SOURCE, 'private_materials_loaded': False,
          'source_root': str(src), 'inputs_root': str(inputs)}
    (tmp_path/'workspace.json').write_text(json.dumps(ws))
    spec = delta.specification(rds)
    delta.validate_workspace(tmp_path, spec)
    for other in (delta.specification(alarm), {**spec, 'program': '// different program'}):
        with pytest.raises(ValueError):
            delta.validate_workspace(tmp_path, other)
    (src/rds.VIRTUAL).symlink_to('not-created')
    with pytest.raises(ValueError, match='overlay'):
        delta.validate_workspace(tmp_path, spec)


def test_only_a_located_public_change_can_select_a_matrix(monkeypatch):
    task = 'Newly requested exports must be enabled.'
    monkeypatch.setattr(rds, 'REQUIREMENT', sha256(task.encode()).hexdigest())
    source = {'document': 'task', 'quote': task, 'start_line': 1, 'end_line': 1}
    def citation(kind='change', **kwargs):
        return {'clear_requirements': [{'type': kind, 'sources': [{**source, **kwargs}]}]}
    assert obs.cited(rds, citation(), task)
    assert not obs.cited(rds, citation('preserve'), task)
    assert not obs.cited(rds, citation(start_line=2), task)
    assert not obs.cited(rds, citation(document='file'), task)
    with pytest.raises(ValueError, match='task'):
        obs.cited(rds, citation(), task+'!')


def test_check_is_not_issued_on_failed_compile(tmp_path, monkeypatch):
    f = observation_setup(tmp_path, monkeypatch)
    result = {}
    record = edit(1, 'b', 'NO_VALID_OBSERVATION')
    f.observe(record, result, 's')
    assert 'request_observation' not in record
    assert 'supplemental_request' not in result['public_feedback_note']
    assert not f.request_observer.started
