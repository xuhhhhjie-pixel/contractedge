"""The presence and absence of a requested flag are distinct public controls."""
from hashlib import sha256
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from contractedge.execution import field_observation as fo
from contractedge.graph_repair.harness import public_feedback
from tests.test_research_public_fields import proof_fixture
from tests.test_research_public_transitions import field_profile, handoff, research_selection, selection

CASE = 'R4-ACK-S3-2965'
METHOD = 'public-fields-v2'


def rows():
    return [
        {'id': 'requested-absent', 'enabled': False, 'difference': True},
        {'id': 'unrequested-absent', 'enabled': False, 'difference': False},
        {'id': 'requested-enabled', 'enabled': True, 'difference': False},
    ]


def test_no_inferred_observation_from_legacy_or_ordinary_config():
    assert fo.registered(CASE, fo.VERSION) is None
    assert fo.validate({}) is None
    research_selection.validate(selection(CASE))
    with pytest.raises(ValueError):
        research_selection.validate(selection(CASE, fo.VERSION))
    config = field_profile(CASE)
    assert fo.validate(config).case == CASE
    for override in ({'fusion_pair': {'arm': 'ORDINARY'}}, {'research_fusion': None},
                     {'public_dependency_locator': 'public-dependency-locator-v1'},
                     {'post_edit_public_validation': 'post-edit-public-validation-v1'},
                     {'shared_public': dict(config['shared_public'], environment_sha256='0' * 64)},
                     {'case': dict(config['case'], source_sha256='x')}, {fo.OPTION: fo.VERSION}):
        with pytest.raises(ValueError):
            fo.validate({**config, **override})


@pytest.mark.parametrize('mode', range(3))
@pytest.mark.parametrize('field', ['enabled', 'difference'])
def test_each_public_mismatch_names_the_input_and_failed_field(mode, field):
    spec = fo.registered(CASE, METHOD)
    observations = rows()
    assert fo.evaluate(spec, observations)['status'] == 'OBSERVED_MATCH'
    selected = observations[mode]
    want = selected[field]
    selected[field] = not want
    result = fo.evaluate(spec, observations)
    assert result['status'] == 'MISMATCH'
    assert result['differences'] == {selected['id']: {field: {'expected': want, 'observed': not want}}}
    assert result['sample_input'] == {'mode': selected['id'], 'requested': mode != 1, 'external_enabled': mode == 2}


@pytest.mark.parametrize('bad', [0, 1, None, 'false', {}, []])
def test_typed_boolean_inputs_are_not_truthiness_or_integer_equality(bad):
    spec = fo.registered(CASE, METHOD)
    observations = rows()
    observations[1]['difference'] = bad
    assert fo.summarize(spec, fo.PREFIX + json.dumps(observations), True)['status'] == 'UNOBSERVED'


def test_incomplete_or_untrusted_state_is_not_a_public_result():
    spec = fo.registered(CASE, METHOD)
    body = fo.PREFIX + json.dumps(rows())
    assert fo.summarize(spec, body, True)['status'] == 'OBSERVED_MATCH'
    assert fo.summarize(spec, body, False)['status'] == 'UNOBSERVED'
    for invalid in (rows()[1:], rows()[::-1], [*rows(), rows()[0]], [dict(rows()[0], extra=True), *rows()[1:]]):
        assert fo.summarize(spec, fo.PREFIX + json.dumps(invalid), True)['status'] == 'UNOBSERVED'
    assert fo.summarize(spec, body + '\n' + body, True)['status'] == 'UNOBSERVED'


def test_m1_coverage_and_version_bound_delivery(tmp_path, monkeypatch):
    real = fo.registered(CASE, METHOD)
    first, second = real.anchors[0], ' '.join(real.anchors[1:])
    task = first + ' ' + second
    spec = replace(real, requirement=sha256(task.encode()).hexdigest())
    monkeypatch.setattr(fo, 'variants', lambda: {CASE: spec})
    profile = field_profile(CASE)
    assert fo.select(profile, handoff(('change', first)), task) is None
    assert fo.select(profile, handoff(('preserve', task)), task) is None
    evidence = handoff(('change', first), ('preserve', second))
    assert fo.select(profile, evidence, task) == spec
    feedback = public_feedback.Feedback(profile, evidence, task, tmp_path, SimpleNamespace(profile=profile, n_calls=7))
    before = '0' * 64
    for seq, status in enumerate(['MISMATCH', 'OBSERVED_MATCH', 'COMPILED_ONLY'], 1):
        snap, digest = str(seq) * 64, sha256(str(seq).encode()).hexdigest()
        build = dict(status='EXECUTION_PASS', public_snapshot_id=snap, source_sha256=digest,
                     scope='PUBLISHED_BUILD_ONLY', public_field_checks_left=max(2-seq, 0))
        if seq < 3:
            observations = rows()
            if seq == 1:
                for observation in observations:
                    for key in ['enabled', 'difference']:
                        observation[key] = not observation[key]
            folder = tmp_path / str(seq)
            receipt = proof_fixture(folder, spec, snap, observations)
            with pytest.raises(ValueError):
                fo.project(spec, folder, receipt, before)
            build.update(scope='PUBLISHED_BUILD_AND_FIELDS', public_fields=fo.project(spec, folder, receipt, snap))
        else:
            build['public_fields_skipped'] = 'FIELD_LIMIT'
        record = dict(sequence=seq, literal=dict(edits_applied=True, before_snapshot=before, candidate_snapshot=snap),
                      system_observation=json.dumps({'public_build': build}))
        result = {}
        feedback.observe(record, result, digest)
        note = result['public_feedback_note']
        assert note['snapshot'] == snap and note['status'] == status
        assert note['prior_check_stale'] == (seq > 1)
        assert note['public_field_checks_left'] == max(2-seq, 0)
        if seq == 1:
            assert note['sample_input']['mode'] == 'requested-absent'
            assert set(note['failed_fields_by_mode']) == set(spec.modes)
        else:
            assert 'sample_input' not in note
        before = snap



@pytest.mark.parametrize('case,expected', [(CASE, False), ('RW-TEMPO-6509', True),
                                           ('R4-PROVIDER-AWS-2339', True), ('RW-ARGO-CD-27136', True)])
def test_probe_uses_the_public_build_cgo_mode_and_original_timeout(case, expected, tmp_path):
    spec = fo.registered(case, fo.VERSION if case == 'R4-PROVIDER-AWS-2339' else METHOD)
    src = tmp_path.resolve()
    (src / spec.package).mkdir(parents=True)
    command = ['sh', '/work/.contractedge-deps/setup/build.sh']
    config = dict(timeout_seconds=1200, public_mounts=[],
                  scenarios=[{'name': spec.scenario, 'argv': command}])
    result = fo.augment(spec, src / 'driver', src, [], config, command)
    assert result[-2:] == command
    body = result[3]
    assert ('CGO_ENABLED=0' in body) is expected
    assert 'CGO_ENABLED=1' not in body
    assert 'timeout -k 3s 120s' in body
    assert 'GOPROXY=off' in body and 'GOSUMDB=off' in body
    assert body.index('"$@" || exit $?') < body.index('go test')
