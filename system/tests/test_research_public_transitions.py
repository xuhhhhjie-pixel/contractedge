"""Production behavior observations are never inferred from a successful build."""
import json
from hashlib import sha256
from pathlib import Path
import sys

import pytest

from contractedge.execution import field_observation as fo
from contractedge.graph_repair.harness import investigation, public_feedback

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
try:
    import research_selection
finally:
    sys.path.pop(0)


SYNC = 'RW-ARGO-CD-27136'
BLOCK = 'RW-TEMPO-6509'
METHOD = 'public-fields-v2'
TASKS = {
    SYNC: 'During Argo CD Application sync, RespectIgnoreDifferences normalization for strategic-merge replace '
          'fields such as PodDisruptionBudget.spec.selector must preserve desired sibling fields that are not '
          'ignored, while aligning only the ignored fields to live state.',
    BLOCK: 'When Tempo LiveStore is configured with a non-default block encoding version, newly completed '
           'blocks must use that declared version; the default configuration must continue to use its default version.',
}


def selection(cid, method=METHOD):
    return {'mode': 'research', investigation.FIELD: investigation.ADAPTIVE,
            public_feedback.FIELD: public_feedback.FOCUSED,
            research_selection.FIELD: {cid: {fo.OPTION: method}},
            'units': [{'planning_unit': 1, 'planning_seed_only': 31, 'case_order': [cid],
                       'arm_order': [{'case': cid, 'arm': 'RESEARCH'}]}]}


@pytest.mark.parametrize('cid', [SYNC, BLOCK])
def test_opt_in_only_for_new_explicit_research_slots(cid):
    research_selection.validate(selection(cid))
    for other in (fo.VERSION, 'public-fields-v3', True, None, []):
        with pytest.raises(ValueError):
            research_selection.validate(selection(cid, other))
    with pytest.raises(ValueError):
        research_selection.validate(selection('R4-PROVIDER-AWS-2339'))


def test_minimal_differential_inputs():
    spec = fo.variants()[SYNC]
    rows = [{'id': 'ignore-zone', 'zone': 'east', 'track': 'new', 'minAvailable': '40%'},
            {'id': 'ignore-track', 'zone': 'west', 'track': 'old', 'minAvailable': '40%'},
            {'id': 'zone-equal', 'zone': 'east', 'track': 'new', 'minAvailable': '40%'},
            {'id': 'track-equal', 'zone': 'west', 'track': 'old', 'minAvailable': '40%'}]
    assert fo.evaluate(spec, rows)['status'] == 'OBSERVED_MATCH'
    rows[0]['track'] = 'old'
    feedback = fo.evaluate(spec, rows)
    assert feedback['differences'] == {'ignore-zone': {'track': {'expected': 'new', 'observed': 'old'}}}
    assert feedback['sample_input']['ignored'] == 'zone'
    assert feedback['sample_input']['target']['track'] == 'new'
    rows[1]['track'] = 'new'
    assert 'ignore-track' in fo.evaluate(spec, rows)['differences']
    rows[2]['zone'] = 'other'
    with pytest.raises(ValueError):
        fo.evaluate(spec, rows)


def test_completion_version_is_checked_on_disk_and_in_memory():
    spec = fo.variants()[BLOCK]
    rows = [{'id': 'configured', 'completed': 'vParquet5', 'persisted': 'vParquet5'},
            {'id': 'explicit-default', 'completed': 'vParquet4', 'persisted': 'vParquet4'},
            {'id': 'implicit-default', 'completed': 'vParquet4', 'persisted': 'vParquet4'}]
    assert fo.evaluate(spec, rows)['status'] == 'OBSERVED_MATCH'
    rows[0]['persisted'] = 'vParquet4'
    note = fo.evaluate(spec, rows)
    assert note['differences'] == {'configured': {'persisted': {'expected': 'vParquet5', 'observed': 'vParquet4'}}}
    rows[2]['completed'] = 'vParquet5'
    assert 'implicit-default' in fo.evaluate(spec, rows)['differences']
    for malformed in ['wrong', None, 4, [], True]:
        rows[1]['persisted'] = malformed
        assert fo.summarize(spec, fo.PREFIX + json.dumps(rows), True)['status'] == 'UNOBSERVED'



def field_profile(cid):
    from tests.test_research_public_fields import profile
    spec = fo.variants()[cid]
    return profile(**{fo.OPTION: METHOD, investigation.FIELD: investigation.EVIDENCE,
                      'case': {'id': cid, 'task_manifest_sha256': spec.manifest, 'source_sha256': spec.source},
                      'shared_public': {'kind': 'published-build', 'scenario': spec.scenario,
                                        'environment_sha256': spec.environment}})


def handoff(*claims):
    return {'clear_requirements': [
        {'type': role, 'sources': [{'document': 'task', 'start_line': 1, 'end_line': 1, 'quote': text}]}
        for role, text in claims]}


@pytest.mark.parametrize('cid', [BLOCK, SYNC])
def test_only_grounded_pairs_of_clauses_qualify(cid):
    cfg = field_profile(cid)
    task, spec = TASKS[cid], fo.variants()[cid]
    assert fo.select(cfg, handoff(('change', task)), task) == spec
    assert fo.select(cfg, handoff(('preserve', task)), task) is None
    first, second = task.split(';' if cid == BLOCK else 'must preserve')
    assert fo.select(cfg, handoff(('change', first)), task) is None
    assert fo.select(cfg, handoff(('change', first), ('preserve', second)), task) == spec
    partial = handoff(('change', first), ('preserve', second))
    partial['clear_requirements'][1]['sources'][0]['start_line'] = 2
    assert fo.select(cfg, partial, task) is None
    with pytest.raises(ValueError, match='task mismatch'):
        fo.select(cfg, handoff(('change', task)), task + '\n')
    for key, value in [('fusion_pair', {'arm': 'ORDINARY'}), (fo.OPTION, fo.VERSION),
                       ('round_unit', None), ('public_product_check', True)]:
        with pytest.raises(ValueError):
            fo.validate({**cfg, key: value})


def test_declared_tempo_fixture_is_pinned_and_not_symlinked(tmp_path, monkeypatch):
    from dataclasses import replace

    inputs = tmp_path.resolve()
    (inputs / 'environment.json').write_bytes(b'{}')
    spec = fo.variants()[BLOCK]
    path = inputs / spec.fixture[0]
    path.parent.mkdir(parents=True)
    path.write_bytes(b'fixture')
    spec = replace(spec, environment=sha256(b'{}').hexdigest(),
                   fixture=(spec.fixture[0], sha256(b'fixture').hexdigest()))
    monkeypatch.setattr(fo, 'variants', lambda: {BLOCK: spec})
    ws = {'case_id': BLOCK, 'source_sha256': spec.source, 'private_materials_loaded': False}
    assert fo.verified_spec(ws, spec.manifest, inputs, METHOD) == spec
    with pytest.raises(ValueError):
        fo.verified_spec(ws, spec.manifest, inputs)
    path.write_bytes(b'other')
    with pytest.raises(ValueError, match='sample'):
        fo.verified_spec(ws, spec.manifest, inputs, METHOD)
    other = inputs / 'other'
    other.write_bytes(b'fixture')
    path.unlink()
    path.symlink_to(other)
    with pytest.raises(ValueError, match='sample'):
        fo.verified_spec(ws, spec.manifest, inputs, METHOD)


@pytest.mark.parametrize('cid', [SYNC, BLOCK])
def test_complete_single_observations_only(cid):
    spec = fo.variants()[cid]
    rows = [dict(id=mode, **expected) for mode, expected in spec.modes.items()]
    good = fo.PREFIX + json.dumps(rows)
    for bad in [good + '\n' + good, good.replace('"id":', '"id":"extra", "id":', 1),
                fo.PREFIX + json.dumps(rows[::-1]), fo.PREFIX + json.dumps(rows[1:]),
                fo.PREFIX + json.dumps(rows + rows[:1])]:
        assert fo.summarize(spec, bad, True)['status'] == 'UNOBSERVED'
    assert fo.summarize(spec, good, False)['status'] == 'UNOBSERVED'
    assert fo.summarize(spec, good, True)['status'] == 'OBSERVED_MATCH'
    if cid == BLOCK:
        rows[-1]['persisted'] = 'vParquet5'
        assert fo.evaluate(spec, rows)['sample_input'] == {
            'mode': 'implicit-default', 'explicit_versions_supplied': False}


@pytest.mark.parametrize('cid', [SYNC, BLOCK])
def test_live_notes_preserve_fresh_evidence_and_exhaustion(cid, tmp_path):
    from types import SimpleNamespace
    from tests.test_research_public_fields import proof_fixture

    spec, profile, task = fo.variants()[cid], field_profile(cid), TASKS[cid]
    model = SimpleNamespace(profile=profile, n_calls=6)
    feedback = public_feedback.Feedback(profile, handoff(('change', task)), task, tmp_path, model)
    previous = '0' * 64
    for seq, status in enumerate(['MISMATCH', 'OBSERVED_MATCH', 'COMPILED_ONLY'], 1):
        source, snap = sha256(str(seq).encode()).hexdigest(), str(seq) * 64
        begin = {'status': 'EXECUTION_PASS', 'public_snapshot_id': snap, 'source_sha256': source,
                 'scope': 'PUBLISHED_BUILD_ONLY', 'public_field_checks_left': max(2 - seq, 0)}
        if seq < 3:
            folder = tmp_path / str(seq)
            rows = [dict(id=k, **v) for k, v in spec.modes.items()]
            if seq == 1:
                for row in rows:
                    for key, value in row.items():
                        if key != 'id':
                            row[key] = '' if cid == SYNC else 'vParquet3'
            receipt = proof_fixture(folder, spec, snap, rows)
            proof = fo.project(spec, folder, receipt, snap)
            begin.update(scope='PUBLISHED_BUILD_AND_FIELDS', public_fields=proof)
            with pytest.raises(ValueError):
                fo.project(spec, folder, receipt, previous)
        else:
            begin['public_fields_skipped'] = 'FIELD_LIMIT'
        record = {'sequence': seq, 'system_observation': json.dumps({'public_build': begin}),
                  'literal': {'edits_applied': True, 'before_snapshot': previous, 'candidate_snapshot': snap}}
        result = {}
        feedback.observe(record, result, source)
        note = result['public_feedback_note']
        assert note['status'] == status and note['snapshot'] == snap
        assert note['prior_check_stale'] == (seq > 1)
        assert note['public_field_checks_left'] == max(2 - seq, 0)
        assert len(json.dumps(json.dumps(note)).encode()) + 100 <= feedback.preview_bytes
        if seq == 1:
            assert note['sample_input']['mode'] == next(iter(spec.modes))
            assert list(note['failed_fields_by_mode']) == list(spec.modes)
        elif seq == 2:
            assert note['failed_fields_by_mode'] == {}
        else:
            assert note['scope'] == 'BUILD_ONLY' and note['failed_fields_by_mode'] is None
            assert note['public_fields_skipped'] == 'FIELD_LIMIT'
        previous = snap
