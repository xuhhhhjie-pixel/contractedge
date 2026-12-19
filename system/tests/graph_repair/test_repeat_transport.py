"""Actual Common Live serializer and budget lifecycle. Loopback only."""
from dataclasses import replace
import json
from pathlib import Path
import time

from minisweagent.agents.default import FormatError
from minisweagent.environments.docker import DockerEnvironment
import pytest

from contractedge.experiments import m1
from contractedge.graph_repair.agent import ContractGraphAgent
from contractedge.graph_repair.config import variant
from contractedge.graph_repair.harness import common_model, investigation as inv, research_fusion
from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
from contractedge.graph_repair.prompts.build import agent_config
from tests.test_common_live_paid import fixture
from tests.test_research_investigation import env  # noqa: F401


def exchange(root, env, version, kind, *, small_budget=False):
    out = root / version
    out.mkdir()
    from tests.graph_repair.test_rerun_standard import ordered_research_profile

    profile = ordered_research_profile()
    profile.update({'round_unit': {'number': 1}})
    profile.update({inv.FIELD: version})
    profile['pricing']['usage_kind'] = 'SYNTHETIC_LOCAL'
    inv.validate(profile)
    active = replace(variant('live-equivalent'), m2_retrieval=True, salvage_dsml=kind == 'recovered')
    raw = (Path(__file__).parent / 'livesweagent.fixture.yaml').read_text()
    cfg = agent_config(raw, active, formal_live=True, prefer_m2=True)['agent']
    cfg = research_fusion.prompt_settings(cfg, {'allowed_paths': ['*.py'], 'forbidden_paths': []}, active=active)
    cfg['action_observation_template'] += OBSERVATION_TEMPLATE + inv.NOTE_TEMPLATE
    ticks = chr(96) * 3
    truncated = kind == 'length'
    cmd = '同样的调查。' * 46 + '\n' + ticks + 'bash\ninspect\n' + ('' if truncated else ticks)
    if kind == 'recovered':
        cmd = '完整的后备指令。' * 40 + '<｜｜DSML｜｜ parameter name="command" string="true">inspect</｜｜DSML｜｜ parameter>'
    payload = json.dumps(
        {
            'model': 'deepseek-flash',
            'id': 'fixture',
            'choices': [
                {
                    'message': {'content': cmd},
                    'finish_reason': 'length' if truncated or kind == 'recovered' else 'stop',
                }
            ],
            'usage': {'prompt_tokens': 35, 'completion_tokens': 6, 'total_tokens': 41},
        }
    ).encode()
    with fixture(cmd, extra_bytes=payload) as (server, url, _, arrived):
        server.run = out
        model = common_model.LiveModel(profile, url, out, time.monotonic() + 60, transport_fixture=True)
        agent = ContractGraphAgent(
            model,
            env,
            ce_variant=active,
            ce_state=out / 'state',
            **{k: cfg[k] for k in ('action_observation_template', 'format_error_template')},
        )
        agent.messages = [
            dict(role='system', content='Local prompt test'),
            dict(role='user', content='Review the sample.' + inv.ADAPTIVE_GUIDE),
        ]
        env.window = inv.Window.for_version(out / 'tools.jsonl', version)
        if version == inv.REFERENCE:
            model.repeat_view = env.window.repeat_view
        env.investigation_budget = lambda: inv.budget_before_observation(model, agent.messages)
        env.out, env.commands, env.tool_count = out, [], 0
        model.query_stage(m1.request_for({'documents': []}, {'m1': 'evidence-roles', **m1.MODEL_PROFILE}), 65536)
        for _ in range(5):
            try:
                agent.step()
                assert not truncated
            except FormatError as exc:
                assert truncated
                agent.add_message('user', str(exc))
            if small_budget and model.n_calls == 5:
                # A full estimate no longer fits. The unchanged append-only wire still fits.
                model.budget.max_tokens = 11000
        last = model.query(agent.messages)
        assert last['content'] == cmd
        assert len(arrived) == model.n_calls == 7
        assert len([t for t in agent.messages if t['role'] == 'assistant' and t['content'] == cmd]) == 5
        assert env.commands == ([] if truncated else ['inspect'] * 5)
        assert len(json.loads((out / 'money.json').read_bytes())['calls']) == 7
        assert len((out / 'capacity.jsonl').read_text().splitlines()) == 7
        decisions = out / 'repeat_views.jsonl'
        active_view = version == inv.REFERENCE and kind not in ['vary', 'recovered']
        assert decisions.exists() == active_view
        if active_view:
            events = [json.loads(t) for t in decisions.read_text().splitlines()]
            assert [t['for_request'] for t in events] == [6, 7]
            assert [t['decision'] for t in events] == ['KEEP_CAPACITY' if small_budget else 'REFERENCE'] * 2
        audit = [json.loads(t) for t in (out / 'request_audit.jsonl').read_text().splitlines()]
        assert [r['reserved_tokens_after'] for r in audit] == [41 * i for i in range(1, 8)]
        assert all(r['estimate_method'] == 'USAGE_ANCHORED' for r in audit[2:5])
        style = 'FULL_BYTE_BOUND' if active_view and not small_budget else 'USAGE_ANCHORED'
        assert all(r['estimate_method'] == style for r in audit[5:])
        for j, data in enumerate(arrived, 1):
            wire = (out / 'provider-attempts' / f'{j:02d}' / 'request.body').read_bytes()
            assert data == json.loads(wire)
            assert all(set(t) == {'role', 'content'} for t in data['messages'])
            if j >= 3:
                old = arrived[j - 2]['messages']
                assert data['messages'][: len(old)] == old
        if active_view and not small_budget:
            expected = 3
            assert arrived[-1]['messages'][-2]['role'] == 'user'
            assert arrived[-1]['messages'][-2]['content'].startswith('[Controller:')
        else:
            expected = 5
        assert sum(t['role'] == 'assistant' and t['content'] == cmd for t in arrived[-1]['messages']) == expected
        assert [x['content'] for x in arrived[-1]['messages'][3::2]] == [
            x['content'] for x in agent.messages[3::2]
        ]
        return arrived


@pytest.mark.parametrize('kind', ['shell', 'length', 'vary', 'recovered'])
def test_wire_differences_begin_only_after_four_confirmed_replies(env, tmp_path, monkeypatch, kind):
    def shell(self, command, *args, **kwargs):
        self.commands.append(command)
        return {'output': 'line\n' * 1200 + (str(len(self.commands)) if kind == 'vary' else ''), 'returncode': 0}

    monkeypatch.setattr(DockerEnvironment, 'execute', shell)
    for key in (
        'OPENAI_API_KEY',
        'DEEPSEEK_API_KEY',
        'OPENAI_BASE_URL',
        'HTTP_PROXY',
        'HTTPS_PROXY',
        'ALL_PROXY',
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    left, right = [exchange(tmp_path, env, v, kind) for v in (inv.ADAPTIVE, inv.REFERENCE)]
    assert left[:5] == right[:5]
    if kind in ['vary', 'recovered']:
        assert left == right
    else:
        assert left[5] != right[5]
        assert len(json.dumps(left[5])) > len(json.dumps(right[5]))


def test_full_bound_falls_back_without_losing_a_previously_admissible_call(env, tmp_path, monkeypatch):
    for key in (
        'OPENAI_API_KEY',
        'DEEPSEEK_API_KEY',
        'OPENAI_BASE_URL',
        'HTTP_PROXY',
        'HTTPS_PROXY',
        'ALL_PROXY',
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    left, right = [exchange(tmp_path, env, v, 'length', small_budget=True) for v in (inv.ADAPTIVE, inv.REFERENCE)]
    assert left == right
