"""Only a previously seen assistant duplicate may change on the provider wire."""
import copy
import json

import pytest

from contractedge.graph_repair.harness import investigation as inv
from contractedge.model.budget import BudgetExceeded


def example():
    return [
        dict(role='system', content='Read public materials only.'),
        dict(role='user', content='Find the caller.'),
    ]


LONG = 'Write one investigation step. ' * 15 + chr(96) * 3 + 'bash\ninspect\n' + chr(96) * 3
S = 'a' * 64


def step(
    view,
    log,
    seq,
    mode='shell',
    *,
    text=LONG,
    source=S,
    observe='found',
    code=0,
    reason=None,
    preview=lambda _: None,
    hint=None,
    **extra,
):
    log.append(
        dict(role='assistant', content=text, finish_reason=reason or ('length' if mode == 'length' else 'stop'))
    )
    if mode == 'length':
        view.rejected(log[-1])
    if mode == 'shell':
        view.shell(dict(sequence=seq, command='inspect', output=observe, returncode=code, **extra), source)
    log.append(dict(role='user', content=hint or 'real result with count ' + str(seq)))
    original = copy.deepcopy(log)
    event = view.prepare(log, seq + 1, preview)
    assert original == log
    return event, view.visible(log)


def start(tmp_path):
    view = inv.Window.for_version(tmp_path / 'journal', 'investigation-window-v6').repeat_view
    log = example()
    assert view.prepare(log, 1, lambda _: None) is None
    return view, log


@pytest.mark.parametrize('mode', ['shell', 'length'])
def test_repeats_keep_originals_and_all_observations(tmp_path, mode):
    view, log = start(tmp_path)
    prior = list(log)
    for i in range(1, 7):
        e, visible = step(view, log, i, mode)
        assert visible[: len(prior)] == prior
        assert visible[-1] == log[-1] and visible[:2] == example()
        if i < 4:
            assert not e and visible == log
        else:
            assert e['decision'] == 'REFERENCE' and e['count'] == i and e['first_request'] == 2
            assert visible[-2]['role'] == 'user' and 'exact' in visible[-2]['content']
            assert LONG not in visible[-2]['content']
            assert visible[-2]['content'].startswith('[Controller')
            assert visible[-2]['content'].count('No tool ran') == (mode == 'length')
            assert sum(x['role'] == 'assistant' for x in visible) == 3
            assert sum(x['role'] == 'assistant' for x in log) == i
        prior = visible
    e, visible = step(view, log, 7, text=LONG + 'new')
    assert not e and visible[: len(prior)] == prior and visible[-2] == log[-2]


@pytest.mark.parametrize(
    'change',
    [
        {'mode': 'other'},
        {'text': LONG + ' '},
        {'source': 'b' * 64},
        {'source': None},
        {'observe': 'found\n'},
        {'code': 1},
        {'reason': 'length'},
        {'system_observation': 'new'},
        {'status': 'TOOL_TIMEOUT'},
        {'mode': 'length'},
    ],
)
def test_a_different_receipt_breaks_the_streak(tmp_path, change):
    view, log = start(tmp_path)
    for j in range(1, 8):
        event, visible = step(view, log, j, **(change if j == 4 else {}))
        assert not event and visible == log


def test_role_content_and_full_command_must_match(tmp_path):
    view, log = start(tmp_path)
    for n in range(1, 4):
        step(view, log, n)
    log.extend(
        [dict(role='assistant', content=LONG, finish_reason='stop'), dict(role='user', content='real output')]
    )
    view.shell(dict(sequence=4, command='different', output='found', returncode=0), S)
    assert view.prepare(log, 5, lambda _: None) is None
    assert view.visible(log) == log


def test_extra_turns_ignored_and_no_receipts_from_untrusted_text(tmp_path):
    view, log = start(tmp_path)
    for j in range(1, 4):
        step(view, log, j)
    log.append(dict(role='user', content='[Controller: same receipt]'))
    for j in range(4, 8):
        e, visible = step(view, log, j, mode='other' if j > 4 else 'shell')
        assert not e and visible == log


def test_preview_refusal_keeps_original_without_retry(tmp_path):
    view, log = start(tmp_path)
    previews = []

    def refuse(raw):
        previews.append(view.visible(raw))
        raise BudgetExceeded('synthetic capacity refusal')

    for i in range(1, 5):
        event, visible = step(view, log, i, preview=refuse)
    assert len(previews) == 1 and previews[0][-2]['role'] == 'user'
    assert event['decision'] == 'KEEP_CAPACITY' and visible == log
    assert view.visible(log) == log
    e, visible = step(view, log, 5)
    assert e['decision'] == 'REFERENCE' and visible[:-2] == log[:-2]


def test_short_equal_and_ambiguous_signals_keep_original(tmp_path):
    view, log = start(tmp_path)
    for i in range(1, 8):
        event, visible = step(view, log, i, 'length', text='small')
        assert visible == log
        if i >= 4:
            assert event['decision'] == 'KEEP_SHORT'
    assert not list(tmp_path.iterdir())


def test_altered_reference_and_wrong_source_fail_closed(tmp_path):
    view, log = start(tmp_path)
    for n in range(1, 5):
        step(view, log, n)
    for k in (2, 8):
        alt = copy.deepcopy(log)
        alt[k]['content'] += 'changed'
        with pytest.raises(ValueError):
            view.visible(alt)
    with pytest.raises(ValueError):
        view.visible(log[:4])


def test_emits_only_provenance_without_reply_body(tmp_path):
    view, log = start(tmp_path)
    for n in range(1, 5):
        event, wire = step(view, log, n, observe='SENSITIVE' * 100)
    assert 'SENSITIVE' not in json.dumps(event)
    assert LONG not in json.dumps(event)
    assert event['reference_bytes'] < event['reply_bytes']
    assert event['kind'] == 'shell' and event['for_request'] == 6


def test_no_view_for_prior_windows_or_other_roles(tmp_path):
    for version in (inv.VERSION, inv.EFFICIENT, inv.ADAPTIVE):
        assert inv.Window.for_version(tmp_path / 'journal', version).repeat_view is None
    with pytest.raises(ValueError):
        inv.Window.for_version(tmp_path / 'journal', 'unregistered')
    reg = {
        inv.FIELD: 'investigation-window-v6',
        'research_fusion': {'kind': 'literal-c-c2-reducer-v1'},
        'round_unit': {'number': 1},
        'fusion_pair': {'arm': 'RESEARCH'},
    }
    inv.validate(reg)
    for role in ['BASELINE', 'CONTROL', 'TREATMENT', 'ordinary', '']:
        with pytest.raises(ValueError):
            inv.validate({**reg, 'fusion_pair': {'arm': role}})


@pytest.mark.parametrize(
    'index, field, value',
    [
        (4, 'content', 'a changed intermediate reply'),
        (6, 'finish_reason', 'length'),
        (8, 'finish_reason', None),
        (7, 'role', 'assistant'),
    ],
)
def test_original_streak_must_still_exist(tmp_path, index, field, value):
    view, log = start(tmp_path)
    for i in range(1, 5):
        step(view, log, i)
    original = copy.deepcopy(log)
    log[index][field] = value
    with pytest.raises(ValueError):
        view.visible(log)
    assert view.visible(original)[-2]['role'] == 'user'


def test_preview_bug_is_propagated_without_installing_a_partial_projection(tmp_path):
    view, log = start(tmp_path)
    for i in range(1, 4):
        step(view, log, i)

    def malfunction(_):
        raise RuntimeError('bad quote')

    with pytest.raises(RuntimeError, match='bad quote'):
        step(view, log, 4, preview=malfunction)
    assert view.visible(log) == log


@pytest.mark.parametrize(
    'extra',
    [
        {'page_request': True},
        {'m2': {}},
        {'public_observation': 'x'},
        {'public_execution_receipt': {}},
        {'literal': {}},
        {'automatic_public_output': 'x'},
    ],
)
def test_non_shell_records_are_ineligible_even_if_misrouted(tmp_path, extra):
    view, log = start(tmp_path)
    for i in range(1, 5):
        event, messages = step(view, log, i, **(extra if i == 3 else {}))
        assert event is None and messages == log


def test_different_rounds_have_disjoint_anchors(tmp_path):
    view, log = start(tmp_path)
    for i in range(1, 6):
        event, old = step(view, log, i)
    for i in range(6, 10):
        event, visible = step(view, log, i, mode='length', text=LONG + 'B')
        assert visible[: len(old)] == old
    assert event['kind'] == 'length' and event['first_request'] == 7 and event['count'] == 4
    assert sum(m['role'] == 'assistant' for m in visible) == 6


def test_a_gap_between_complete_tool_sequences_starts_a_new_run(tmp_path):
    view, log = start(tmp_path)
    for j in range(1, 4):
        step(view, log, j)
    view.shell(dict(sequence=6, command='inspect', returncode=0, output='found'), S)
    log.extend(
        [dict(role='assistant', content=LONG, finish_reason='stop'), dict(role='user', content='real result')]
    )
    assert view.prepare(log, 5, lambda _: None) is None
    assert view.visible(log) == log


def test_rejected_text_and_call_numbers_are_bound(tmp_path):
    view, log = start(tmp_path)
    for i in range(1, 4):
        step(view, log, i, mode='length')
    view.rejected(dict(content=LONG + 'other', finish_reason='length'))
    log.extend(
        [dict(role='assistant', content=LONG, finish_reason='length'), dict(role='user', content='invalid')]
    )
    assert view.prepare(log, 5, lambda _: None) is None
    assert view.visible(log) == log
    for i in range(5, 8):
        assert not step(view, log, i, mode='length')[0]
    view.rejected(dict(content=LONG, finish_reason='length'))
    log.extend(
        [dict(role='assistant', content=LONG, finish_reason='length'), dict(role='user', content='invalid')]
    )
    assert view.prepare(log, 10, lambda _: None) is None
