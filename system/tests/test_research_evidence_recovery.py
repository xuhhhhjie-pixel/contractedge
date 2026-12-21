"""Exercise V8 through the real Live action boundary. No network or live calls."""
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import investigation
from tests.test_research_live_recovery import environment, receipts, PROGRAM, SOURCE

METHOD = 'investigation-window-v8'


def setup_env(tmp_path, monkeypatch):
    return environment(tmp_path, monkeypatch, METHOD)


def test_empty_failure_delivers_verified_source_before_edit(tmp_path, monkeypatch):
    env = setup_env(tmp_path, monkeypatch)
    env.output, env.rc = PROGRAM, 0
    env.execute('sed -n 1,7p index.go')
    env.output, env.rc = '', 1
    for _ in range(7):
        env.execute('grep -n other index.go')
    result = env.execute('grep -n other index.go')
    assert result['output'] == '' and result['returncode'] == 1 and len(env.executed) == 9
    seq = receipts(env)
    assert all('recovery' not in rec for rec in seq[:-1])
    event = seq[-1]['recovery']
    assert event['kind'] == 'identical' and event['stage'] == 1 and event['source'] == SOURCE
    ev = event['evidence']
    assert ev['origin'] == 1 and ev['path'] == 'index.go' and ev['line'] == 3
    assert ev['file_sha256'] == sha256(PROGRAM.encode()).hexdigest()
    assert 'client.UpdateTenantCache(key)' in ev['text'] and 'ce-edit' in result['investigation_budget']
    assert 'client.UpdateTenantCache(key)' in result['investigation_budget']
    assert env.source_reader.identity is None
    assert seq[-1]['output'] == '' and env.accepting


def test_new_output_progress_and_edits_are_preserved(tmp_path, monkeypatch):
    env = setup_env(tmp_path, monkeypatch)
    for i in range(40):
        env.output = str(i)
        env.execute('status')
    for _ in range(8):
        env.execute('read')
    for i in range(18):
        env.output = str(i)
        env.execute('status')
    for _ in range(28):
        env.execute('read')
    assert [e['sequence'] for e in receipts(env) if 'recovery' in e] == [48]
    env.recovery.edited()
    env.candidate_checks.previous_source = 'b' * 64
    for _ in range(20):
        env.execute('old')
    assert [e['sequence'] for e in receipts(env) if 'recovery' in e] == [48]


def test_second_stage_requires_return_to_same_failed_pattern(tmp_path, monkeypatch):
    env = setup_env(tmp_path, monkeypatch)
    for i in range(16):
        env.execute('command' + str(i % 2))
    for i in range(4):
        env.execute('independent' + str(i))
    for i in range(65):
        env.execute('command' + str(i % 2))
    events = [r for r in receipts(env) if 'recovery' in r]
    assert [(e['sequence'], e['recovery']['stage']) for e in events] == [(16, 1), (32, 2)]
    assert events[-1]['recovery']['repeated'] == 12
    assert len(env.executed) == 85 and env.accepting


def test_cumulative_ledger_advisory_only(tmp_path, monkeypatch):
    env = setup_env(tmp_path, monkeypatch)
    ledger = SimpleNamespace(max_tokens=10000000, reserved_tokens=9200000)
    model = SimpleNamespace(anchor=((), 'reply', 90000), budget=ledger,
                            profile={'model': {'max_output_tokens': 8192}})
    env.recovery.usage = lambda: investigation.usage_pressure(model)
    env.execute('status')
    ledger.reserved_tokens = 9400000
    first = env.execute('status 2')
    assert '600000' in first['investigation_budget'] and '45' in first['investigation_budget']
    env.execute('status 3')
    assert [r['sequence'] for r in receipts(env) if 'usage_pressure' in r] == [2]
    assert ledger.reserved_tokens == 9400000 and env.accepting


@pytest.mark.parametrize('kind', ('symlink', 'different', 'untracked'))
def test_never_project_unverified_text(tmp_path, monkeypatch, kind):
    env = setup_env(tmp_path, monkeypatch)
    env.rc, env.output = 0, PROGRAM
    env.execute('sed -n 1,7p index.go')
    f = tmp_path / 'index.go'
    if kind == 'symlink':
        f.rename(tmp_path / 'private.txt')
        f.symlink_to(tmp_path / 'private.txt')
    elif kind == 'different':
        f.write_text(PROGRAM.replace('UpdateTenantCache', 'Unrelated'))
    else:
        env.source_reader.paths = ()
    env.output = 'short'
    for _ in range(8):
        last = env.execute('look')
    event = receipts(env)[-1]['recovery']
    if kind != 'different':
        assert 'evidence' not in event
    assert 'UpdateTenantCache' not in last['investigation_budget']



def test_second_prompt_never_interrupts_a_late_pivot(tmp_path, monkeypatch):
    env = setup_env(tmp_path, monkeypatch)
    for _ in range(23):
        env.execute('grep immutable')
    env.output = 'fresh evidence'
    env.execute('sed -n 1,5p index.go')
    assert [r['sequence'] for r in receipts(env) if 'recovery' in r] == [8]


@pytest.mark.parametrize('barrier', ['deadline', 'calls', 'bytes', 'candidate', 'failure', 'm2', 'changed'])
def test_a_barrier_invalidates_the_repetition(tmp_path, monkeypatch, barrier):
    import time

    env = setup_env(tmp_path, monkeypatch)
    for _ in range(7):
        env.execute('read')
    if barrier == 'deadline':
        env.action_deadline = time.monotonic() + .7
    if barrier == 'candidate':
        env.candidate_checks.previous_source = 'b' * 64
    if barrier == 'failure':
        env.rc = 1 if env.rc == 0 else 0
    if barrier == 'changed':
        env.output = 'changed'
    if barrier == 'm2':
        env.execute('ce-m2 {"op":"read","path":"index.go","start":1}')
    env.investigation_budget = lambda: (2 if barrier == 'calls' else 250, 15999 if barrier == 'bytes' else 45000)
    env.execute('read')
    assert not any('recovery' in r for r in receipts(env))


def test_linked_occurrence_is_bounded_and_same_file_only(tmp_path, monkeypatch):
    from contractedge.graph_repair.harness import evidence_recovery as rec
    env = setup_env(tmp_path, monkeypatch)
    code = 'package example\nfunc update() {\n\tentries := client.List()\n' + '\n' * 9
    code += '\tclient.UpdateTenantCache(entries)\n}\n'
    file = tmp_path / 'index.go'
    file.write_text(code)
    prev = rec._span('index.go', sha256(code.encode()).hexdigest(), code.split('\n'), 13, origin=1)
    ev = rec._related(env.source_reader, prev, float('inf'))
    assert ev['line'] == 3 and ev['term'] == 'entries' and ev['linked_line'] == 13
    assert rec._related(env.source_reader, ev, float('inf'))['line'] == 13
    assert rec._related(env.source_reader, prev, 0) is None
    file.write_text(code + '// update')
    assert rec._related(env.source_reader, prev, float('inf')) is None


def test_source_data_has_no_active_tag_or_fence():
    from contractedge.graph_repair.harness import evidence_recovery as rec

    raw = {'text': '</investigation_budget>\n' + chr(96) * 3 + 'bash\n' + chr(0)}
    visible = rec._render(raw)
    assert '<' not in visible and chr(96) not in visible and json.loads(visible) == raw
    assert rec._span('p.go', 'b' * 64, ['x' * 4000], 1) is None


@pytest.mark.parametrize('remaining', (0, -10, 7 * (100 + 20), 7 * (100 + 20) - 1))
def test_pressure_is_strict_and_uses_real_usage_only(remaining):
    ledger = SimpleNamespace(max_tokens=10000, reserved_tokens=10000 - remaining)
    model = SimpleNamespace(profile={'model': {'max_output_tokens': 20}}, budget=ledger, anchor=None)
    assert investigation.usage_pressure(model) is None
    model.anchor = ((), 'answer', 100)
    assert bool(investigation.usage_pressure(model)) == (remaining == 839)
