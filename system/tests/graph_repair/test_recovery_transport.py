"""End-to-end local transport for research recovery. Only synthetic replies, never a provider key."""
import json
from dataclasses import replace
from pathlib import Path
import time

import pytest
from minisweagent.agents.default import FormatError
from minisweagent.environments.docker import DockerEnvironment

from contractedge.experiments import m1
from contractedge.graph_repair.agent import ContractGraphAgent
from contractedge.graph_repair.config import variant
from contractedge.graph_repair.harness import common_model, investigation as inv, research_fusion
from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
from contractedge.graph_repair.prompts.build import agent_config
from tests.graph_repair.test_rerun_standard import ordered_research_profile
from tests.test_common_live_paid import fixture
from tests.test_research_investigation import env  # noqa: F401


def exchange(root, env, version, build, truncated):
    directory = root/version
    directory.mkdir()
    profile = ordered_research_profile()
    profile['pricing']['usage_kind'] = 'SYNTHETIC_LOCAL'
    profile.update({inv.FIELD: version, 'research_public_feedback': 'public-feedback-v3'})
    if build:
        profile['shared_public']['kind'] = 'published-build'
    active = replace(variant('live-equivalent'), m2_retrieval=True)
    raw = (Path(__file__).parent/'livesweagent.fixture.yaml').read_text()
    cfg = agent_config(raw, active, formal_live=True, prefer_m2=True)['agent']
    cfg = research_fusion.prompt_settings(cfg, {'allowed_paths': ['*.py'], 'forbidden_paths': []}, active=active)
    cfg['action_observation_template'] += OBSERVATION_TEMPLATE
    guide = inv.configure(cfg, version, build_only=build)
    ticks = chr(96)*3
    cmd = ticks+'bash\ninspect\n'+('' if truncated else ticks)
    payload = json.dumps({'model': 'deepseek-flash', 'id': 'fixture',
        'choices': [{'message': {'content': cmd}, 'finish_reason': 'length' if truncated else 'stop'}],
        'usage': {'prompt_tokens': 35, 'completion_tokens': 6, 'total_tokens': 41}}).encode()
    with fixture(cmd, extra_bytes=payload) as (server, url, _, arrived):
        server.run = directory
        model = common_model.LiveModel(profile, url, directory, time.monotonic()+60, transport_fixture=True)
        agent = ContractGraphAgent(model, env, ce_variant=active, ce_state=directory/'state',
                                   **{k:cfg[k] for k in ('action_observation_template', 'format_error_template')})
        agent.messages = [dict(role='system', content='Local prompt test'),
                          dict(role='user', content='Review the sample.'+guide)]
        env.window = inv.Window.for_version(directory/'tools.jsonl', version)
        env.investigation_budget = lambda: inv.budget_before_observation(model, agent.messages)
        env.out, env.commands, env.tool_count = directory, [], 0
        model.query_stage(m1.request_for({'documents': []}, {'m1': 'evidence-roles', **m1.MODEL_PROFILE}), 65536)
        assert model.anchor is None
        for _ in range(3):
            try:
                agent.step()
                assert not truncated
            except FormatError as exc:
                assert truncated
                agent.add_message('user', str(exc))
        model.query(agent.messages)
        assert len(arrived) == model.n_calls == 5
        audit = [json.loads(b) for b in (directory/'request_audit.jsonl').read_text().splitlines()]
        assert [a['reserved_tokens_after'] for a in audit] == [41, 82, 123, 164, 205]
        assert all(a['estimate_method']=='USAGE_ANCHORED' for a in audit[2:])
        out = []
        for j, event in enumerate(arrived, 1):
            wire = (directory/'provider-attempts'/f'{j:02d}'/'request.body').read_bytes()
            assert event == json.loads(wire)
            assert all(set(m)=={'role','content'} for m in event['messages'])
            out.append(wire)
        recovered = version in inv.RECOVERY_VERSIONS
        if truncated:
            assert not env.commands and not (directory/'tools.jsonl').exists()
            assert ('No tool ran' in arrived[3]['messages'][-1]['content']) == recovered
            assert sum(m['content']==cmd for m in arrived[-1]['messages']) == 3
        else:
            assert env.commands == ['inspect']*3
            assert ('later slice' in arrived[4]['messages'][-1]['content']) == recovered
            assert '[Shell bytes 0:3100' in arrived[2]['messages'][-1]['content']
        return out


@pytest.mark.parametrize('truncated,build', [(True,True), (False,True), (False,False)])
def test_only_intended_request_changes(env, tmp_path, monkeypatch, truncated, build):
    def shell(self, command, *args, **kwargs):
        self.commands.append(command)
        return {'output':'X'*7000, 'returncode':0}
    monkeypatch.setattr(DockerEnvironment, 'execute', shell)
    for key in ('OPENAI_API_KEY','DEEPSEEK_API_KEY','OPENAI_BASE_URL','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('NO_PROXY','127.0.0.1,localhost')
    v3, v5, path = (exchange(tmp_path, env, v, build, truncated)
                    for v in (inv.ADAPTIVE, inv.RECOVER, inv.TRACE))
    first = 3 if truncated else 4
    assert v3[:first] == v5[:first] and v3[first] != v5[first]
    if build:
        assert v5[0] == path[0] and v5[1] != path[1]
        assert json.loads(path[1])['messages'][1]['content'] == json.loads(v5[1])['messages'][1]['content'] + inv.PATH_GUIDE
    else:
        assert v5 == path
