"""Public bridge guidance is additive to one selected observation only."""
import json
from types import SimpleNamespace

import pytest
from minisweagent.agents.default import DefaultAgent

from contractedge.graph_repair.harness import common_checks, common_entry

FLAG='post_edit_public_bridge_hint'
PROFILE={
    FLAG:'public-bridge-post-edit-v1',
    'research_fusion':{},
    'research':{'m4':{'kind':'unregistered'}},
    'shared_public':{'kind':'published-bridge'},
}


def render(profile, observation):
    stub=SimpleNamespace(get_template_vars=lambda:{})
    return DefaultAgent(stub,stub).render_template(
        common_checks.candidate_observation_template(profile),
        output={'system_observation':json.dumps(observation)} if observation is not None else {})


def test_research_bridge_abstention_has_optional_guidance():
    abstained={'status':'ABSTAINED','reason':'NO_REGISTERED_PUBLIC_SCENARIO',
               'source_sha256':'a'*64,'m5_execution':'NOT_RUN','m6_coverage':'UNKNOWN'}
    control=render({},abstained)
    treated=render(PROFILE,abstained)
    assert control.strip()==f'<public_candidate_check>\n{json.dumps(abstained)}\n</public_candidate_check>'
    assert treated.startswith(control)
    assert 'standalone `ce-public`' in treated
    for observation in (None,{'status':'EXECUTION_FAILED'}, {'status':'EXECUTION_PASS'},
                        {'status':'ABSTAINED','reason':'OTHER','public_build':{'status':'EXECUTION_PASS'}}):
        assert render(PROFILE,observation)==render({},observation)


@pytest.mark.parametrize('changes', [
    {FLAG:True},
    {'research_fusion':None},
    {'shared_public':{'kind':'published-build'}},
    {'research':{'m4':{'kind':'offline-krusty'}}},
])
def test_option_fails_closed_outside_unregistered_fusion_bridge(changes):
    with pytest.raises(ValueError,match='public bridge guidance'):
        common_entry.validate_public_bridge_hint({**PROFILE,**changes})


@pytest.mark.parametrize('profile, enabled', [({}, False), (PROFILE, True)])
@pytest.mark.parametrize('status, exit_code', [('EXECUTION_PASS', 0), ('EXECUTION_FAILED', 1)])
def test_explicit_bridge_receipt_survives_log_rendering(tmp_path, profile, enabled, status, exit_code):
    from time import monotonic

    from contractedge.graph_repair.harness import common_runtime

    report = {
        'status': status,
        'process_status': status,
        'snapshot_id': 'a' * 64,
        'launcher': {'returncode': exit_code, 'timed_out': False},
        'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'},
        'hidden_semantic_evaluation': 'NOT_RUN',
    }

    def observe(workspace, output):
        raw = output / 'raw'
        raw.mkdir(parents=True)
        (raw / 'scenario.stdout').write_text('raw log\n' * 3000)
        return report

    env = common_runtime.CommonEnvironment(
        image='fixture', source=tmp_path, inputs=tmp_path,
        runner=SimpleNamespace(observe=observe), workspace=tmp_path / 'workspace',
        out=tmp_path, shell_env={},
        profile={**profile, 'tools': {'public_seconds': 30, 'shell_seconds': 30},
                 'resources': {'memory_bytes': 1048576, 'cpus': 1, 'pids': 64}},
        action_deadline=monotonic() + 30, final_deadline=monotonic() + 60,
    )
    env.container_id = 'fixture'
    env.docker = lambda *args, **kwargs: ''
    env.accepting = True
    output = env.execute('ce-public')
    assert output['returncode'] == exit_code
    assert output['output'] == 'raw log\n' * 3000
    stub = SimpleNamespace(get_template_vars=lambda: {})
    text = DefaultAgent(stub, stub).render_template(
        common_checks.candidate_observation_template(profile), output=output)
    if not enabled:
        assert set(output) == {'output', 'returncode'}
        assert text == render({}, None)
        return
    receipt = text.split('<public_bridge_execution>\n', 1)[1].split('\n</public_bridge_execution>', 1)[0]
    assert json.loads(receipt) == {k: report[k] for k in
                                  ('status', 'process_status', 'snapshot_id', 'hidden_semantic_evaluation')}
    assert 'raw log' not in receipt
    assert 'automatic behavior check abstained' not in text
