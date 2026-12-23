"""research150-v3.1: the context limit is compared with measured tokens. Synthetic data only."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import research150_v3 as v3
import research150_v3_1 as v31
from contractedge.graph_repair.agent import ContractGraphAgent
from contractedge.graph_repair.harness import common_model, investigation
from contractedge.model.budget import BudgetExceeded

FIELD = investigation.FIELD


def user(text):
    return {'role': 'user', 'content': text}


def reply(text):
    return {'role': 'assistant', 'content': text}


def model(version, limit=131072, anchor=None, calls=10):
    live = object.__new__(common_model.LiveModel)
    live.profile = {FIELD: version, 'request_capacity': {'context_limit': limit},
                    'model': {'max_output_tokens': 8192}, 'budget': {'calls': 250}}
    live.budget = SimpleNamespace(calls=[None] * calls)
    live.anchor = anchor
    live.measured_density = version == investigation.MEASURED
    live.request_for = lambda messages: SimpleNamespace(
        messages=tuple({k: m[k] for k in ('role', 'content')} for m in messages))
    return live


def test_only_the_investigation_version_differs_from_v3():
    old, new = v3.load(), v31.load()
    assert new.pop(FIELD) == investigation.MEASURED == 'investigation-window-v14'
    assert old.pop(FIELD) == investigation.REVIEWED
    assert old == new


def test_v14_keeps_every_v12_switch():
    for group in (investigation.REVIEW_VERSIONS, investigation.GROUNDED_VERSIONS, investigation.EVIDENCE_VERSIONS,
                  investigation.RECOVERIES, investigation.ADAPTIVE_VERSIONS, investigation.VERSIONS):
        assert investigation.REVIEWED in group and investigation.MEASURED in group


def test_space_subtracts_tokens_not_bytes():
    history, answer = [user('x' * 120000)], reply('y' * 3000)
    anchor = (tuple(history), answer['content'], 36000)
    old = investigation.budget_before_observation(model(investigation.REVIEWED, anchor=anchor), [*history, answer])
    new = investigation.budget_before_observation(model(investigation.MEASURED, anchor=anchor), [*history, answer])
    assert old == (240, 0)
    assert new == (240, 3 * (131072 - 8192 - 36000))


def test_the_page_stays_wide_until_the_tokens_run_low(tmp_path):
    window = investigation.Window(tmp_path / 'tools.jsonl', adaptive=True, wide=True)
    history, answer = [user('x' * 120000)], reply('y' * 3000)

    def page(version, tokens):
        live = model(version, anchor=(tuple(history), answer['content'], tokens))
        return window.limit(investigation.budget_before_observation(live, [*history, answer])[1])
    assert page(investigation.REVIEWED, 36000) == 2000
    assert page(investigation.MEASURED, 36000) == investigation.WIDE_PAGE
    assert page(investigation.MEASURED, 131072 - 8192 - 4000) == 2000


def test_space_never_goes_below_zero():
    history, answer = [user('x')], reply('y')
    live = model(investigation.MEASURED, anchor=(tuple(history), 'y', 130000))
    assert investigation.budget_before_observation(live, [*history, answer]) == (240, 0)


def test_a_changed_history_is_priced_by_measured_density():
    history, answer = (user('a' * 30000), reply('b' * 30000), user('c' * 30000)), reply('d' * 10000)
    folded = [user('a' * 30000), user('c' * 30000), answer]
    anchor = (history, answer['content'], 25000)
    size = sum(len(m['content']) + 16 for m in folded)
    old = model(investigation.REVIEWED, anchor=anchor)
    new = model(investigation.MEASURED, anchor=anchor)
    assert old.anchored_estimate(old.request_for(folded)) == (size, 'FULL_BYTE_BOUND')
    tokens, method = new.anchored_estimate(new.request_for(folded))
    assert method == 'MEASURED_DENSITY' and size / 4 < tokens < size / 2
    # An appended history stays anchored for both, exactly as in the ordinary arm.
    grown = [*history, answer, user('e' * 100)]
    assert old.anchored_estimate(old.request_for(grown)) == new.anchored_estimate(new.request_for(grown)) == (25116, 'USAGE_ANCHORED')


def test_without_usage_the_byte_bound_remains():
    live = model(investigation.MEASURED)
    assert live.anchored_estimate(live.request_for([user('x' * 100)])) == (116, 'FULL_BYTE_BOUND')


def test_the_estimate_is_off_by_default():
    assert common_model.LiveModel.measured_density is False


@pytest.mark.parametrize('version', [investigation.REVIEWED, investigation.MEASURED])
def test_a_preview_is_admitted_with_the_estimate_of_its_version(version):
    history, answer = (user('x' * 150000),), reply('y')
    live = model(version, anchor=(history, 'y', 45000))
    live.standard, live.deadline, seen = True, None, []
    live.budget.quote_request = lambda request: common_model_quote(150100)
    live.budget.require_admission = lambda quote, deadline: seen.append(quote.input_tokens)
    live.check_capacity = lambda quote, record: seen.append(quote.total_tokens)
    live.admit_preview([*history, answer, user('z' * 84)])
    assert seen == ([45100, 45100 + 8192] if version == investigation.MEASURED else [150100, 150100 + 8192])


def common_model_quote(tokens):
    from dataclasses import make_dataclass
    return make_dataclass('Quote', ['input_tokens', 'output_tokens', 'total_tokens'])(tokens, 8192, tokens + 8192)


def test_v14_measures_the_messages_that_are_sent():
    live = SimpleNamespace(messages=['stored'], request_view=lambda: ['sent'])
    assert investigation.conversation(live, {FIELD: investigation.MEASURED}) == ['sent']
    assert investigation.conversation(live, {FIELD: investigation.REVIEWED}) == ['stored']
    assert investigation.conversation(live, {}) == ['stored']


@pytest.mark.parametrize('measured,expected', [(True, 'sent'), (False, 'stored')])
def test_an_automatic_check_is_quoted_on_the_same_messages(measured, expected):
    seen = []
    agent = SimpleNamespace(
        env=SimpleNamespace(window=None, public_feedback=None), config=SimpleNamespace(action_observation_template=''),
        render_template=lambda *a, **k: 'o', render_automatic_public=lambda envelope: 'p', messages=[user('stored')],
        request_view=lambda: [user('sent')], ce_retrieval_active=False, ce_retrieval_handoff=False,
        model=SimpleNamespace(measured_density=measured, admit_preview=lambda messages: seen.extend(messages)))
    ContractGraphAgent.quote_automatic_public(agent, {}, 's')
    assert seen[0]['content'] == expected and len(seen) == 3


def test_a_folded_view_is_no_longer_rejected_for_its_bytes():
    stored = [user('long ' * 10), reply('r')]
    view = [user('short')]

    def agent(admit):
        env = SimpleNamespace(loop_fold=SimpleNamespace(view=lambda m: view), reply_trim=None)
        return SimpleNamespace(env=env, messages=stored, model=SimpleNamespace(admit_preview=admit))

    def refuse(messages):
        raise BudgetExceeded('CONTEXT_LIMIT')
    assert ContractGraphAgent.request_view(agent(lambda m: None)) is view
    assert ContractGraphAgent.request_view(agent(refuse)) is stored
