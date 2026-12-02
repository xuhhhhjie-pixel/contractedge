from pathlib import Path
import pytest

import json

from contractedge.graph_repair.harness import research_fusion as fusion


def test_literal_uses_strict_shape_and_transaction(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    target = source / 'allowed.txt'
    target.write_text('old\n')
    policy = {'allowed_paths': ['allowed.txt'], 'forbidden_paths': []}
    payload = {'edits': [{'change_id': 'one', 'path': 'allowed.txt', 'operation': 'MODIFY',
                          'old_text': 'old', 'new_text': 'new'}]}
    bad = fusion.edit(source, policy, json.dumps({**payload, 'type': 'extra'}))
    assert bad['status'] == 'DELIVERY_INVALID_SHAPE' and target.read_text() == 'old\n'
    reject = fusion.edit(source, policy, json.dumps(payload), finish_reason='length')
    assert reject['status'] == 'DELIVERY_TRUNCATED' and target.read_text() == 'old\n'
    good = fusion.edit(source, policy, json.dumps(payload))
    assert good['status'] == 'DELIVERY_LITERAL_EDITS' and good['before_snapshot'] != good['candidate_snapshot']
    assert target.read_text() == 'new\n'


def test_reducer_preserves_stale_unknown_and_independent_assertion_values(tmp_path):
    recorder = fusion.Feedback(tmp_path, 'route', 'broken', {
        'kind': 'target', 'basis': [{'document':'task'}], 'condition':'scope',
        'checks': [{'path': ['left'], 'value': 'wanted'}, {'path': ['right'], 'value': 'wanted'}],
    })
    observations = [{'index': 0, 'state': 'PASS', 'actual': 'wanted'},
                    {'index': 1, 'state': 'FAIL', 'actual': 'other'}]
    calibrated = recorder.observe('broken', {'status': 'OBSERVED_ASSERTION_FAIL', 'source_sha256': 'broken',
                                              'assertion_observations': observations})
    assert calibrated['coverage']['observed_pass'][0]['calibrated'] is False
    assert len(calibrated['coverage']['failed']) == 1
    assert any(action['type'] == 'REPAIR' for action in calibrated['next_actions'])
    assert recorder.observe('new', {'status': 'OBSERVED_ASSERTION_FAIL', 'source_sha256': 'broken',
                                     'assertion_observations': observations})['status'] == 'STALE_EVIDENCE'
    failed = recorder.observe('new', {'status': 'CHECK_BUILD_FAILED', 'source_sha256': 'new'})
    assert len(failed['coverage']['unknown']) == 2 and failed['stale_from_previous']
    assert all(action['type'] == 'READ' for action in failed['next_actions'])


def test_resource_preflight_detects_measured_inodes_and_prior_retention(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest

    device = str(tmp_path.stat().st_dev)
    monkeypatch.setattr(
        fusion.os, 'statvfs',
        lambda _: SimpleNamespace(f_bavail=3 * 1024**3, f_frsize=1, f_favail=100),
    )
    spec = {'score_root': str(tmp_path),
            'devices_by_role': dict.fromkeys(('run', 'score', 'tmp', 'docker'), device),
            'live_required_free': {device: {'bytes': 2 * 1024**3, 'inodes': 100}},
            'sealed_retained': {}, 'score_required_free': {device: {'bytes': 0, 'inodes': 0}},
            'prior_group_retained': {}, 'score_start_margin': {}}
    out = tmp_path / 'run'
    assert fusion.resource_check(out, spec, docker_root=tmp_path)['by_device'][device]['available']['inodes'] == 100
    spec['prior_group_retained'] = {device: {'bytes': 0, 'inodes': 1}}
    with pytest.raises(ValueError, match='resource floor refused'):
        fusion.resource_check(out, spec, docker_root=tmp_path)
    assert not out.exists()


def test_m4_abstains_when_m1_has_no_verified_task_link(tmp_path):
    from pathlib import Path
    from contractedge.dataset.benchmark import file_sha

    source = tmp_path / 'source'
    source.mkdir()
    check = tmp_path / 'check.json'
    check.write_text(json.dumps({'kind': 'target', 'basis': [{'document': 'task', 'quote': 'basis'}]}))
    handoff = {'clear_requirements': [], 'pending_requirements': [], 'unresolved_questions': ['unknown']}
    fused = fusion.FusedChecks(Path(tmp_path / 'profile.json'), {'m4': {
        'kind': 'offline-krusty', 'file': check.name, 'sha256': file_sha(check),
    }}, handoff, source, None, None, tmp_path)
    assert fused.calibrate(1)
    assert fused.selection['reason'] == 'NO_MECHANICALLY_ACCEPTED_PUBLIC_TASK_BINDING'
    assert not (tmp_path / 'candidate-checks').exists()
    assert 'UNKNOWN' in fused.task('public requirement')


def test_fused_prompt_exposes_source_edit_policy_without_changing_task():
    from pathlib import Path

    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.prompts.build import agent_config

    template = Path(__file__).parent / 'graph_repair/livesweagent.fixture.yaml'
    settings = agent_config(template.read_text(), variant('live-equivalent'), formal_live=True)['agent']
    text = fusion.prompt_settings(settings, {
        'allowed_paths': ['src/*.go'], 'forbidden_paths': ['src/*_test.go'],
    }, active=variant('live-equivalent'))['instance_template']
    assert '{{task}}' in text
    assert 'Allowed literal edit paths: ["src/*.go"]' in text
    assert 'Forbidden edit paths: ["src/*_test.go"]' in text
    assert 'candidate mount is read-only to Bash' in text


def test_formal_research_prompt_preserves_literal_submission_command():
    from pathlib import Path
    from types import SimpleNamespace

    from minisweagent.agents.default import DefaultAgent
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.prompts.build import agent_config

    template = Path(__file__).parent / 'graph_repair/livesweagent.fixture.yaml'
    submission = '`echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`'
    for prefer_m2 in (False, True):
        settings = agent_config(template.read_text(), variant('live-equivalent'),
                                formal_live=True, prefer_m2=prefer_m2)['agent']
        policy = {'allowed_paths': ['src/*.go'], 'forbidden_paths': ['src/*_test.go']}
        stub = SimpleNamespace(get_template_vars=lambda: {})
        rendered = DefaultAgent(stub, stub).render_template(
            fusion.prompt_settings(settings, policy, active=variant('live-equivalent'))['instance_template'], task='Public task',
            system='Linux', release='fixture', version='fixture', machine='x86_64')
        assert rendered.count(submission) == 1
        assert 'ce-edit' in rendered and 'candidate mount is read-only to Bash' in rendered


def test_shared_public_build_and_behavior_abstention_stay_separate(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    target = source / 'main.go'
    target.write_text('package main\n')
    handoff = {'clear_requirements': [], 'pending_requirements': [], 'unresolved_questions': []}
    initial = fusion.source_tree_sha(source)

    class Build:
        previous_source = initial
        calls = 0

        def observe(self, sequence, deadline):
            self.calls += 1
            self.previous_source = fusion.source_tree_sha(source)
            return json.dumps({'scope': 'PUBLISHED_BUILD_ONLY', 'status': 'EXECUTION_PASS',
                               'source_sha256': self.previous_source, 'behavior_assertions': 'NOT_RUN'}), True

    build = Build()
    checks = fusion.FusedChecks(tmp_path / 'profile.json', {'m4': {'kind':'unregistered'}},
                               handoff, source, None, None, tmp_path, published_build=build)
    assert checks.calibrate(10) and build.calls == 0
    target.write_text('package renamed\n')
    note, closed = checks.observe(1, 10)
    feedback = json.loads(note)
    assert closed and build.calls == 1
    assert feedback['public_build']['status'] == 'EXECUTION_PASS'
    assert feedback['m4']['status'] == 'ABSTAINED'
    assert feedback['m6_coverage'] == 'UNKNOWN'
    assert feedback['source_sha256'] == feedback['public_build']['source_sha256'] == checks.previous_source


def test_fused_pair_accepts_common_public_build_without_changing_literal_contract(tmp_path):
    from pathlib import Path
    from contractedge.graph_repair.harness import common_entry, common_paid

    system = Path(__file__).resolve().parents[1]
    base = json.loads((system/'configs/common-live-paid-research-5940.json').read_text())
    base.update(case={**base['case'], 'dataset_main':'a'*40, 'public_manifest_sha256':'b'*64},
                initial_retrieval=True, m2_prefer=True, request_capacity=common_paid.RESEARCH_CAPACITY,
                budget={'calls':24, 'tokens':1_600_000, 'wall_seconds':3600, 'finalization_seconds':180})
    base['pricing'].update(usage_kind='PROVIDER_REPORTED', limit_cny='7.20')
    from contractedge.retrieval.live_source import LIMITS
    base['m2']={'m2_retrieval':True,'m2_dedupe':True,'m2_checks':False,'m2_summarizer':'off','limits':LIMITS}
    base['research']={'editing':'literal-c','m4':{'kind':'unregistered'},
                      'm1':{'kind':'live-b-prime','sha256':'c'*64,'file':'m1.json'}}
    base['research_fusion']={'kind':'literal-c-c2-reducer-v1', 'implementation_sha256':'d'*64,
                            'resources':{'sha256':'e'*64, 'file':'resources.json'}}
    base['fusion_pair']={'arm':'RESEARCH','manifest':'pair.json','sha256':'f'*64,
                         'implementation_sha256':'d'*64}
    base['shared_public']={'kind':'published-build','environment_sha256':'a'*64,
                           'scenario':'registered-build'}
    path=tmp_path/'profile.json'
    path.write_text(json.dumps(base))
    assert common_entry.load_profile(path)==base
    # Old loader silently ignored this field, so the contract boundary had no
    # way to reject a non-recognized shared entry.
    import pytest
    base['shared_public']['kind']='model-supplied-command'
    path.write_text(json.dumps(base))
    with pytest.raises(ValueError, match='shared public'):
        common_entry.load_profile(path)


@pytest.mark.parametrize('published_build_only', (False, True))
def test_fused_live_wire_preserves_m2_protocol_and_retrieval_preference(published_build_only):
    import dataclasses
    from types import SimpleNamespace

    from minisweagent.agents.default import DefaultAgent
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.prompts.build import agent_config

    template = Path(__file__).parent / 'graph_repair/livesweagent.fixture.yaml'
    active = dataclasses.replace(variant('live-equivalent'), m2_retrieval=True)
    settings = agent_config(template.read_text(), active, formal_live=True, prefer_m2=True,
                            published_build_only=published_build_only)['agent']
    policy = {'allowed_paths': ['src/*.go'], 'forbidden_paths': []}
    stub = SimpleNamespace(get_template_vars=lambda: {})
    prompt = DefaultAgent(stub, stub).render_template(
        fusion.prompt_settings(settings, policy, active=active)['instance_template'], task='Public task',
        system='Linux', release='fixture', version='fixture', machine='x86_64')
    assert prompt.count('## Local retrieval notes') == 1
    assert 'Put the entire action in your single Bash fence' in prompt
    assert '"op":"find"' in prompt and '"op":"read"' in prompt
    assert 'next_scan continues an incomplete scan' in prompt
    assert 'For source questions that fit M2' in prompt
    assert 'Use ordinary Bash for other investigation and ce-edit for editing.' in prompt
    assert 'Use ordinary Bash for other investigation and editing.' not in prompt
    assert 'a single ce-edit action' in prompt
