"""Exercise the actual tool boundary without launching a container or sending a request."""
import json
import time
from types import SimpleNamespace

import pytest
from minisweagent.environments.docker import DockerEnvironment

from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
from contractedge.retrieval.live_source import LIMITS, LiveSource

FIELD = 'research_investigation'
VERSION = 'investigation-window-v1'


@pytest.fixture
def env(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    (source/'test.py').write_text('def f():\n    return "' + '语言' * 2300 + '"\n')
    profile = {'case': {'id': 'fixture'}, 'tools': {'public_seconds': 60, 'shell_seconds': 10},
               'resources': {'memory_bytes': 1 << 30, 'cpus': 1, 'pids': 128},
               FIELD: VERSION, 'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': {'kind':'literal-c-c2-reducer-v1'},
               'budget': {'calls': 24}, 'round_unit': {'number': 1}}
    checks = SimpleNamespace(previous_source='a'*64, observe=lambda *a: (None, True))
    end = time.monotonic() + 300
    obj = CommonEnvironment(image='fixture', source=source, inputs=tmp_path, runner=None, workspace=None,
                            out=tmp_path, shell_env={}, profile=profile, action_deadline=end,
                            final_deadline=end, candidate_checks=checks, source_writable=False,
                            literal_policy={}, source_reader=LiveSource(source, ['test.py'], LIMITS, range_hint=True))
    obj.accepting = True
    obj.investigation_budget = lambda: (9, 50000)
    obj.commands = []
    obj.container_id = 'fixture'
    monkeypatch.setattr(obj, 'docker', lambda *a, **kw: None)

    def shell(self, command, *args, **kwargs):
        self.commands.append(command)
        return {'output': self.stdout, 'returncode': 1}
    monkeypatch.setattr(DockerEnvironment, 'execute', shell)
    return obj


def test_large_shell_preserves_original_and_exit(env):
    env.stdout = '日志📊\n' * 2000 + 'last error'
    result = env.execute('inspect')
    assert len(result['output'].encode()) <= 4000
    assert result['returncode'] == 1
    receipt = json.loads((env.out/'tools.jsonl').read_bytes())
    assert receipt['output'] == env.stdout and receipt['model_output'] == result['output']


def test_range_error_offers_valid_end(env):
    result = env.execute('ce-m2 {"op":"read","path":"test.py","start":1,"end":400}')
    assert json.loads(result['output'])['last_valid_line'] == 3


def test_pages_reconstruct_utf8_without_rerun(env):
    import re
    env.stdout = '甲乙🧪\r\n' * 1800 + 'ERROR'
    first = env.execute('one command')['output']
    header, content = first.split('\n', 1)
    head, tail = re.split(r'\n\[Tail bytes \d+:\d+\]\n', content)
    while 'Next: ' in header:
        command = header.split('Next: ')[1][:-1]
        result = env.execute(command)
        assert result['returncode'] == 0 and len(result['output'].encode()) <= 4000
        header, body = result['output'].split('\n', 1)
        head += body
    assert head + tail == env.stdout
    env.candidate_checks.previous_source = 'new'
    assert env.execute(command)['output'].startswith('STALE_PAGE')
    assert env.commands == ['one command']


def test_invalid_commands_never_dispatch_or_read_arbitrary_paths(env):
    for command in ('ce-page', 'ce-page ../../other 0', 'ce-page 2-0123456789abcdef 1;echo x'):
        assert env.execute(command)['returncode'] == 1
    assert not env.commands


def test_corrupt_tool_receipt_stops(env):
    from contractedge.graph_repair.harness.common_runtime import ToolStop
    env.stdout = 'long' * 2000
    header = env.execute('observe')['output'].splitlines()[0]
    command = header.split('Next: ')[1][:-1]
    path = env.out/'tools.jsonl'
    row = json.loads(path.read_text())
    row['output'] += 'changed'
    path.write_text(json.dumps(row) + '\n')
    with pytest.raises(ToolStop):
        env.execute(command)
    assert not env.accepting


def test_source_page_and_search_preserve_protocol(env):
    result = env.execute('ce-m2 {"op":"read","path":"test.py","start":2}')
    receipt = json.loads((env.out/'tools.jsonl').read_bytes())
    assert receipt['model_output'] == result['output']
    assert len(result['output'].encode()) <= 4000 < len(receipt['output'].encode())
    page = json.loads(result['output'])
    query = 'ce-m2 ' + json.dumps(page['next_read'])
    assert json.loads(env.execute(query)['output'])['start_byte'] == page['end_byte']
    env.candidate_checks.previous_source = 'new'
    assert json.loads(env.execute(query)['output'])['status'].startswith('SOURCE_CHANGED')
    result = env.execute('ce-m2 {"op":"uses","path":".","text":"return"}')
    assert json.loads(result['output'])['hits'][0]['path'] == 'test.py'
    assert not env.commands


def test_public_and_submission_kept_intact(env, monkeypatch):
    large = 'diagnosis' * 1200
    monkeypatch.setattr(env, 'public_check', lambda *a: {'output': large, 'returncode': 1})
    result = env.execute('ce-public')
    assert result == {'output': large, 'returncode': 1}
    marker = 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\n' + large
    monkeypatch.setattr(DockerEnvironment, 'execute', lambda *a, **k: {'output': marker, 'returncode': 0})
    assert env.execute('submit')['output'] == marker
    assert not env.window.refs


def test_budget_includes_m1_and_actual_history():
    from contractedge.graph_repair.harness import investigation as inv
    model = SimpleNamespace(n_calls=20, profile={'budget': {'calls': 24},
                            'request_capacity': {'context_limit': 102400}, 'model': {'max_output_tokens': 8192}})
    assert inv.budget_before_observation(model, [{'content': '甲'}]) == (4, 94205)


@pytest.mark.parametrize('change', [
    {'fusion_pair': {'arm': 'BASELINE'}}, {'fusion_pair': {'arm': 'TREATMENT'}},
    {'round_unit': None}, {'research_fusion': None}, {FIELD: 'unknown'}, {'m2_read_presentation': 'old'},
])
def test_research_only(change):
    from contractedge.graph_repair.harness import investigation as inv
    profile = {FIELD: VERSION, 'fusion_pair': {'arm': 'RESEARCH'},
               'research_fusion': {'kind': 'literal-c-c2-reducer-v1'}, 'round_unit': {'number': 1}}
    inv.validate(profile)
    inv.validate({})
    with pytest.raises(ValueError):
        inv.validate({**profile, **change})


def test_disabled_keeps_original_tool_result(env):
    env.window = None
    env.stdout = 'raw' * 6000
    assert env.execute('inspect') == {'output': env.stdout, 'returncode': 1}
    assert 'model_output' not in json.loads((env.out/'tools.jsonl').read_bytes())


def test_find_keeps_coordinates_and_exposes_omitted_declaration(env):
    (env.source/'test.py').write_text('def f():\n    return "' + 'x' * 4600 + '"\n')
    result = env.execute('ce-m2 {"op":"find","symbol":"f"}')
    original = json.loads(json.loads((env.out/'tools.jsonl').read_bytes())['output'])
    assert original['material']['complete_declaration']
    view = json.loads(result['output'])
    assert view['hits'] == original['hits'] and view['scope_complete'] == original['scope_complete']
    assert not view['material']['complete_declaration'] and 'text' not in view['material']
    query = view['material']['next_read']
    assert query['file_sha256'] == original['material']['file_sha256']
    assert json.loads(env.execute('ce-m2 ' + json.dumps(query))['output'])['text'].startswith('def f():')


def test_pressure_reduces_shell_preview(env):
    env.stdout = 'x' * 5000
    env.investigation_budget = lambda: (3, 5200)
    result = env.execute('inspect')
    assert len(result['output'].encode()) <= 2000
    assert 'Prioritize' in result['investigation_budget']


def test_wire_feedback_and_single_controller_turn(env, tmp_path):
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.harness import investigation as inv
    from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
    from contractedge.graph_repair.harness.common_runtime import ToolStop
    env.stdout = 'x' * 9000
    env.candidate_checks.observe = lambda *a: ('diagnostic kept', True)
    stub = SimpleNamespace(n_calls=15, get_template_vars=lambda: {})
    agent = ContractGraphAgent(stub, env, ce_variant=variant('live-equivalent'), ce_state=tmp_path/'state',
                               action_observation_template='{{output.output}}' + OBSERVATION_TEMPLATE + inv.NOTE_TEMPLATE)
    agent.extra_template_vars = {}
    agent.get_observation({'content': 'THOUGHT: check\n```bash\ninspect\n```'})
    text = agent.messages[-1]['content']
    assert 'ce-page ' in text and 'diagnostic kept' in text and 'Calls left including next: 9' in text
    assert len(agent.messages) == 1 and env.commands == ['inspect']
    env.accepting = False
    with pytest.raises(ToolStop):
        env.execute('ce-page anything')


def test_selection_rejects_baseline_and_unversioned(tmp_path):
    import prepare_round
    for i, (mode, option) in enumerate([('baseline', VERSION), ('pairs', 'typo'), ('pairs', None)]):
        selection = tmp_path/'selection.json'
        selection.write_text(json.dumps({'mode': mode, FIELD: option, 'units': []}))
        with pytest.raises(ValueError, match='[Rr]esearch'):
            prepare_round.assemble(selection, tmp_path/str(i), tmp_path, tmp_path)
