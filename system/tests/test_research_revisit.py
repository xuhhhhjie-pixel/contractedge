"""investigation-window-v10 and public-fields-cited-v2: opt-in, earlier versions unchanged."""
import pytest

from contractedge.execution import field_observation as fields
from contractedge.graph_repair.harness import investigation as inv
from contractedge.graph_repair.harness.loop_fold import INSIST, START, LoopFold, RevisitFold
from tests.test_research150_v2 import live

A, B, C = (('s' * 64, name, 0, name) for name in 'abc')


def feed(fold, turns, at=2):
    found = []
    for turn in turns:
        found.append(fold.observe(turn, at, at + 1))
        at += 2
    return found


@pytest.mark.parametrize('cycle', [(A,), (A, B), (A, B, C)])
def test_any_short_cycle_of_known_results_folds(cycle):
    fold = RevisitFold()
    turns = [cycle[i % len(cycle)] for i in range(len(cycle) + START)]
    found = feed(fold, turns)
    assert found[:-1] == [None] * (len(turns) - 1) and found[-1]['omitted_turns'] == START
    messages = [{'role': 'x', 'content': str(i)} for i in range(2 + 2 * len(turns))]
    view = fold.view(messages)
    # The first copy of every result stays. The last of them carries the note.
    assert [m['content'].partition('\n')[0] for m in view] == [str(i) for i in range(2 + 2 * len(cycle))]
    assert '<controller_note>' in view[-1]['content'] and messages[-1]['content'] == str(len(messages) - 1)


def test_alternation_escapes_v9_but_not_v10():
    turns = [A, B] * 20
    assert not any(feed(LoopFold(), turns)) and any(feed(RevisitFold(), turns))


@pytest.mark.parametrize('breaker', ['new', 'edit', 'source'])
def test_new_information_restarts_the_count(breaker):
    turn = {'new': C, 'edit': None, 'source': ('t' * 64, *A[1:])}[breaker]
    fold = RevisitFold()
    turns = [A, B] + [A, B] * 3 + [A, turn] + [A, B] * 3
    assert not any(feed(fold, turns))
    messages = [{'role': 'x', 'content': 'y'}]
    assert fold.view(messages) is messages


def test_a_message_between_turns_is_never_dropped():
    fold = RevisitFold()
    feed(fold, [A] * START)
    at = 2 + 2 * START + 1  # one unrelated message
    assert fold.observe(A, at, at + 1) is None and not fold.folds


def test_insists_only_after_a_longer_streak():
    fold = RevisitFold()
    found = feed(fold, [A] * (1 + INSIST))
    assert [bool(f and f['insist']) for f in found][-2:] == [False, True]
    assert 'Issue ce-edit now' in fold._note(INSIST, False) and 'Review the current diff' in fold._note(INSIST, True)


def test_live_requests_shrink_while_the_record_keeps_every_turn(tmp_path, monkeypatch):
    commands = ['look a', 'look b'] + ['look a', 'look b'] * (START // 2) + ['look c']
    _, old, _ = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, commands)
    agent, new, _ = live(tmp_path / 'v10', monkeypatch, inv.REVISIT, commands)
    assert old.sent[:-1] == new.sent[:-1]            # identical until the fold
    assert len(new.sent[-1]) == 6 < len(old.sent[-1])
    assert len(agent.messages) == 2 + 2 * len(commands)


def spec(version):
    return fields.registered('RW-TEMPO-6509', version)


def stream(body, code=1):
    return f'built{fields.START}{body}{fields.END}{code}\n'


FATAL = f'=== RUN   T\n    {fields.VIRTUAL}:59: failed for version :  is not valid\n--- FAIL: T (0.02s)\nFAIL\n'


def test_the_candidate_error_reaches_only_the_new_version():
    _, old = fields.split_output(spec(fields.CITED), stream(FATAL), True)
    _, new = fields.split_output(spec(fields.STOPPED), stream(FATAL), True)
    assert old['reason'] == 'NO_COMPLETE_FIELD_OBSERVATION' and 'run_error' not in old
    assert new['status'] == 'UNOBSERVED' and new['run_error'] == 'failed for version :  is not valid'
    assert spec(fields.STOPPED).digest == spec(fields.CITED).digest


@pytest.mark.parametrize('body', ['', 'ordinary noise\n', FATAL + FATAL])
def test_no_unique_fatal_line_stays_a_plain_unobserved(body):
    _, proof = fields.split_output(spec(fields.STOPPED), stream(body), True)
    assert proof['status'] == 'UNOBSERVED' and 'run_error' not in proof


def test_error_text_is_one_bounded_printable_line():
    body = f'    {fields.VIRTUAL}:7: ' + 'x\x1b' * 900 + '\n'
    _, proof = fields.split_output(spec(fields.STOPPED), stream(body), True)
    assert len(proof['run_error']) == fields.MAX_STOP and proof['run_error'].isprintable()
