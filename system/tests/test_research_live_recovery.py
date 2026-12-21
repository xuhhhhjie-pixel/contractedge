"""Research-only repetition recovery through the real Live tool boundary."""
from hashlib import sha256
import json
import time
from types import SimpleNamespace

import pytest
from minisweagent.environments.docker import DockerEnvironment

from contractedge.graph_repair.harness import investigation as inv
from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
from contractedge.retrieval.live_source import LiveSource, LIMITS

VERSION = 'investigation-window-v7'
SOURCE = 'a' * 64
TASK = 'An updated TenantCache must preserve every other tenant.'
PROGRAM = ('package example\nfunc update() {\n\tclient.UpdateTenantCache(key)\n}\n'
           'func create() {\n\tclient.CreateTenantCache(key)\n}\n')


def environment(tmp_path, monkeypatch, version=VERSION):
    file = tmp_path / 'index.go'
    file.write_text(PROGRAM)
    p = {'case': {'id': 'example'}, 'tools': {'public_seconds': 60, 'shell_seconds': 10},
         'resources': {'memory_bytes': 1 << 30, 'cpus': 1, 'pids': 128},
         inv.FIELD: version, 'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': {'enabled': True},
         'budget': {'calls': 250}, 'round_unit': {'number': 1}}
    checks = SimpleNamespace(previous_source=SOURCE, observe=lambda *a: (None, True))
    end = time.monotonic() + 300
    extra = {'recovery_task': TASK} if version in inv.RECOVERIES else {}
    env = CommonEnvironment(image='fixture', source=tmp_path, inputs=tmp_path, runner=None, workspace=None,
                            out=tmp_path, shell_env={}, profile=p, action_deadline=end,
                            final_deadline=end, candidate_checks=checks, source_writable=False,
                            literal_policy={}, source_reader=LiveSource(tmp_path, ['index.go'], LIMITS, range_hint=True),
                            **extra)
    env.accepting = True
    env.investigation_budget = lambda: (45, 50000)
    env.executed = []
    env.container_id = 'fixture'
    env.output, env.rc = '', 1
    monkeypatch.setattr(env, 'docker', lambda *a, **kw: None)

    def shell(self, command, *args, **kwargs):
        self.executed.append(command)
        return {'output': self.output, 'returncode': self.rc}

    monkeypatch.setattr(DockerEnvironment, 'execute', shell)
    return env


def receipts(env):
    return list(map(json.loads, (env.out / 'tools.jsonl').read_bytes().splitlines()))


def test_real_repeat_with_no_hits_still_executes_and_recalls_verified_line(tmp_path, monkeypatch):
    env = environment(tmp_path, monkeypatch)
    env.output, env.rc = PROGRAM, 0
    env.execute('sed -n 1,7p index.go')
    env.output, env.rc = '', 1
    for _ in range(7):
        assert 'Repeated' not in env.execute('grep -n missing index.go')['investigation_budget']
    result = env.execute('grep -n missing index.go')
    assert result['output'] == '' and result['returncode'] == 1
    assert len(env.executed) == 9
    rows = receipts(env)
    assert [x['sequence'] for x in rows if 'recovery' in x] == [9]
    proof = rows[-1]['recovery']
    assert proof['kind'] == 'identical' and proof['source'] == SOURCE
    assert proof['origin'] == 1 and proof['line'] == 3
    assert proof['read']['file_sha256'] == sha256(PROGRAM.encode()).hexdigest()
    note = result['investigation_budget']
    assert note == rows[-1]['investigation_budget'] and 'Repeated' in note
    assert 'index.go:3' in note and 'ce-m2 ' in note
    replay = json.loads(env.execute('ce-m2 ' + json.dumps(proof['read']))['output'])
    assert replay['status'] == 'TEXT_RANGE' and 'UpdateTenantCache' in replay['text']
    assert env.accepting and len(env.executed) == 9


def test_default_history_keeps_v3_bytes(tmp_path, monkeypatch):
    old, new = tmp_path/'old', tmp_path/'new'
    old.mkdir()
    new.mkdir()
    a, b = environment(old, monkeypatch, inv.ADAPTIVE), environment(new, monkeypatch)
    for _ in range(7):
        assert a.execute('search') == b.execute('search')
    assert 'Repeated' not in a.execute('search')['investigation_budget']
    assert 'Repeated' in b.execute('search')['investigation_budget']
    assert all('recovery' not in x for x in receipts(a))



@pytest.mark.parametrize('cause', ('candidate', 'm2', 'output', 'command', 'rc', 'invalid_page', 'deadline', 'calls', 'space'))
def test_progress_and_low_reserves_suppress_nudge(tmp_path, monkeypatch, cause):
    env = environment(tmp_path, monkeypatch)
    for _ in range(7):
        env.execute('look')
    if cause == 'candidate':
        env.candidate_checks.previous_source = 'b'*64
    if cause == 'm2':
        env.execute('ce-m2 {"op":"read","path":"index.go","start":1}')
    if cause == 'invalid_page':
        env.execute('ce-page 1-aaaaaaaaaaaaaaaa 1')
    if cause == 'output':
        env.output = 'new'
    if cause == 'rc':
        env.rc = 0
    if cause == 'deadline':
        env.action_deadline = time.monotonic() + 0.8
    env.investigation_budget = lambda: (2 if cause == 'calls' else 30, 15999 if cause == 'space' else 40000)
    env.execute('look elsewhere' if cause == 'command' else 'look')
    assert not any('recovery' in r for r in receipts(env))


def test_two_command_pattern_no_hard_stop_or_bypass(tmp_path, monkeypatch):
    env = environment(tmp_path, monkeypatch)
    groups = ('look x', 'look y') * 17
    for cmd in groups:
        env.execute(cmd)
    assert [r['sequence'] for r in receipts(env) if r.get('recovery')] == [16]
    assert receipts(env)[15]['recovery']['kind'] == 'two_commands'
    assert env.executed == list(groups)
    assert env.accepting
    for source in ('b', 'a', 'c'):
        env.candidate_checks.previous_source = source * 64
        for _ in range(11):
            env.execute('look z')
    assert [r['recovery']['source'] for r in receipts(env) if r.get('recovery')] == [SOURCE, 'b'*64]


@pytest.mark.parametrize('tamper', ('contents', 'fake_line', 'off_inventory', 'link', 'bad_path', 'utf8', 'source'))
def test_does_not_trust_shell_provided_paths_or_lines(tmp_path, monkeypatch, tamper):
    env = environment(tmp_path, monkeypatch)
    path = {'off_inventory': 'another.go', 'bad_path': '../bad.go'}.get(tamper, 'index.go')
    if tamper == 'off_inventory':
        (tmp_path/path).write_text(PROGRAM)
    text = PROGRAM.splitlines()[2]
    env.rc = 0
    env.output = f'{path}:3:{text}' + (' edited' if tamper == 'fake_line' else '')
    env.execute('grep -rn TenantCache .')
    if tamper == 'source':
        env.candidate_checks.previous_source = 'c' * 64
    if tamper == 'contents':
        (tmp_path/path).write_text('unrelated')
    if tamper == 'link':
        (tmp_path/path).rename(tmp_path/'target')
        (tmp_path/path).symlink_to('target')
    if tamper == 'utf8':
        (tmp_path/path).write_bytes(b'\xff')
    env.output = ''
    for _ in range(8):
        tip = env.execute('look again')['investigation_budget']
    assert 'ce-m2 ' not in tip
    assert 'read' not in receipts(env)[-1]['recovery']


@pytest.mark.parametrize('change', ('none', 'different_offset', 'other_source', 'shell', 'successful', 'explicit'))
def test_alternating_failure_and_verified_automatic_page(tmp_path, monkeypatch, change):
    env = environment(tmp_path, monkeypatch)
    record = {'sequence': 1}
    label, data = 'automatic', 'z' * 12345
    if change == 'explicit':
        label = 'explicit'
    if change == 'shell':
        label = 'shell'
    key = env.window._bind(record, SOURCE if change != 'other_source' else 'd' * 64, data.encode(), label)
    record['automatic_public_output' if label == 'automatic' else 'output'] = data
    (tmp_path/'tools.jsonl').write_text(json.dumps(record) + '\n')
    env.tool_count = 1
    if change == 'successful':
        env.rc = 0
    for i in range(8):
        env.execute('read something')
        result = env.execute(f'ce-page {key} {i if change == "different_offset" else 30}')
    hits = [x['recovery'] for x in receipts(env) if x.get('recovery')]
    if change == 'none':
        assert hits == [{'kind': 'failed_shell_same_page', 'source': SOURCE, 'start': 2, 'end': 17}]
        assert result['returncode'] == 0 and 'same public log offset' in result['investigation_budget']
    else:
        assert hits == []
    assert len(env.executed) == 8


def test_earlier_usage_and_error_are_pointers_not_untrusted_instructions(tmp_path, monkeypatch):
    env = environment(tmp_path, monkeypatch)
    env.rc, env.output = 0, '--tenant-cache'
    env.execute('app --help')
    env.output = 'Error: unexpected argument. COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'
    env.execute('app test')
    for _ in range(8):
        result = env.execute('strings bin')
    meta = receipts(env)[-1]['recovery']
    assert (meta['help_action'], meta['error_action']) == (1, 2)
    assert 'COMPLETE_TASK' not in result['investigation_budget']
    assert result['output'] == env.output and env.accepting


def test_version_not_valid_on_an_ordinary_or_unordered_profile():
    with pytest.raises(ValueError):
        inv.validate({inv.FIELD: VERSION, 'research_fusion': True, 'round_unit': True,
                      'fusion_pair': {'arm': 'ORDINARY'}})
    with pytest.raises(ValueError):
        inv.validate({inv.FIELD: VERSION, 'research_fusion': True, 'fusion_pair': {'arm': 'RESEARCH'}})


def test_new_helm_opt_in_can_keep_existing_policy():
    from tests.test_research_helm_inspection import profile, selection, research_selection, post
    s = selection()
    s[inv.FIELD] = VERSION
    assert research_selection.validate(s)
    post.verify_profile({**profile(), inv.FIELD: VERSION}, 'RESEARCH')
