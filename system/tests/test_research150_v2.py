"""research150-v2: nothing changes until a recorded problem, and v1 stays frozen."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'release'))

from contractedge.execution import field_observation as fields
from contractedge.graph_repair.agent import ContractGraphAgent
from contractedge.graph_repair.harness import investigation as inv
from contractedge.graph_repair.harness import ordinary_batch, post_edit_public, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post
from contractedge.graph_repair.harness.loop_fold import INSIST, START, LoopFold
from contractedge.model.budget import BudgetExceeded
from tests.test_post_edit_public import controller, put  # noqa: F401  (fixture)
from tests.test_research_live_recovery import environment, receipts, PROGRAM

V1_SHA256 = '1c166f4d7865e106bf0a27c11c39c986900a920c60db93657cc9815188f2854d'


class Model:
    """Return scripted commands and keep the exact messages of every request."""
    def __init__(self, commands, refuse=False):
        self.commands, self.sent, self.refuse = list(commands), [], refuse
        self.n_calls, self.cost = 0, 0

    def get_template_vars(self):
        return {}

    def admit_preview(self, messages):
        if self.refuse:
            raise BudgetExceeded('synthetic')

    def query(self, messages, **_):
        self.sent.append(deepcopy([{k: m[k] for k in ('role', 'content')} for m in messages]))
        self.n_calls += 1
        return {'content': f'THOUGHT: next\n\n```bash\n{self.commands.pop(0)}\n```'}


def live(tmp_path, monkeypatch, version, commands, outputs=None, refuse=False):
    tmp_path.mkdir(exist_ok=True)
    env = environment(tmp_path, monkeypatch, version)
    model = Model(commands, refuse)
    agent = ContractGraphAgent(
        model, env, ce_state=tmp_path / 'state', ce_variant=SimpleNamespace(any_mechanism=False),
        action_observation_template='<rc>{{output.returncode}}</rc>\n{{output.output}}\n{{output.investigation_budget}}')
    agent.add_message('system', 'fixture')
    agent.add_message('user', 'task')
    for index in range(len(commands)):
        env.output, env.rc = (outputs or {}).get(index, ('', 1))
        agent.step()
    return agent, model, env


def test_runs_without_a_loop_send_the_exact_v3_requests(tmp_path, monkeypatch):
    # Five repeats is the longest streak that any saved run escaped by itself.
    commands = ['look a', *['search x'] * 5, 'look b', *['search x'] * 7, 'look c', 'look a']
    _, old, _ = live(tmp_path / 'v3', monkeypatch, inv.ADAPTIVE, commands)
    agent, new, env = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, commands)
    assert old.sent == new.sent
    assert agent.request_view() is agent.messages
    assert not (env.out / 'loop-folds.jsonl').exists()


def test_repeats_leave_the_request_but_never_the_record(tmp_path, monkeypatch):
    commands = ['sed -n 1,7p index.go', *['grep -n missing index.go'] * START, 'look elsewhere', 'look again']
    agent, model, env = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, commands, {0: (PROGRAM, 0)})
    before, folded, after = model.sent[START], model.sent[START + 1], model.sent[START + 2]
    # One copy of the command and its observation stay, followed by the controller note.
    assert folded[:5] == before[:5]
    assert len(folded) == 6 and folded[5]['role'] == 'user'
    assert folded[5]['content'].startswith(before[5]['content'])
    note = folded[5]['content'][len(before[5]['content']):]
    assert f'ran {START} times' in note and 'ce-edit' in note
    assert 'client.UpdateTenantCache(key)' in note  # verified current source, never tool text
    # The new action continues from the folded view.
    assert after[:6] == folded and 'look elsewhere' in after[6]['content']
    # Every command ran, and the conversation and journal still contain every turn.
    assert len(env.executed) == len(commands) == len(receipts(env))
    assert len(agent.messages) == 2 + 2 * len(commands)
    rows = [json.loads(line) for line in (env.out / 'loop-folds.jsonl').read_text().splitlines()]
    assert rows == [{'action': START + 1, 'kept_observation': 5, 'omitted_turns': START - 1,
                     'insist': False, 'evidence': True}]


def test_a_returning_loop_gets_a_firmer_note_not_a_longer_history(tmp_path, monkeypatch):
    _, model, env = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, ['grep x'] * (INSIST + 3))
    assert {len(sent) for sent in model.sent[START:]} == {4}
    notes = [sent[-1]['content'] for sent in model.sent[START:]]
    assert len(set(notes)) == len(notes)  # The count changes, so temperature 0 sees a new request.
    assert 'exhaust the run' not in notes[0] and 'exhaust the run' in notes[-1]
    assert len(env.executed) == INSIST + 3 and env.accepting


@pytest.mark.parametrize('cause', ('output', 'rc', 'candidate', 'gap'))
def test_only_identical_adjacent_turns_fold(cause):
    fold = LoopFold()
    first = ('a' * 64, 'grep x', 1, '')
    for n in range(START - 1):
        assert fold.observe(first, 2 + 2 * n, 3 + 2 * n) is None
    position = 2 + 2 * (START - 1)
    other = {'output': ('a' * 64, 'grep x', 1, 'new'), 'rc': ('a' * 64, 'grep x', 0, ''),
             'candidate': ('b' * 64, 'grep x', 1, ''), 'gap': first}[cause]
    if cause == 'gap':
        position += 1  # An error message or handoff came in between.
    assert fold.observe(other, position, position + 1) is None
    messages = [{'role': 'user', 'content': 'x'}]
    assert fold.view(messages) is messages


def test_refused_folded_quote_keeps_the_original_history(tmp_path, monkeypatch):
    agent, model, _ = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, ['grep x'] * (START + 2), refuse=True)
    assert len(model.sent[-1]) == 2 + 2 * (START + 1)
    assert agent.request_view() is agent.messages


def test_folded_requests_keep_the_agent_step_and_cost_limits(tmp_path, monkeypatch):
    from minisweagent.agents.default import LimitsExceeded
    agent, model, _ = live(tmp_path / 'v9', monkeypatch, inv.FOLDED, ['grep x'] * (START + 1))
    assert agent.request_view() is not agent.messages
    sent = len(model.sent)
    monkeypatch.setattr(agent.config, 'step_limit', 1)
    monkeypatch.setattr(model, 'n_calls', 1, raising=False)
    with pytest.raises(LimitsExceeded):
        agent.query()
    assert len(model.sent) == sent


REPEAT = {post.OPTION: post.HELM_REPEAT_POLICY}


def repeat(factory, **extra):
    return factory({**REPEAT, **extra})


def test_second_check_needs_a_closed_first_run_and_a_new_candidate(controller):  # noqa: F811
    factory, env, _, edit = controller
    policy = repeat(factory)
    first = edit()
    assert policy.after_edit(first, {}) and env.runner.starts == 1
    policy.rendered_feedback('first')
    env.tool_count = 2
    second = edit('// corrected\n')
    assert policy.after_edit(second, {}) and env.runner.starts == 2
    policy.rendered_feedback('second')
    env.tool_count = 3
    assert policy.after_edit(edit('// third\n'), {}) is None and env.runner.starts == 2
    policy.delivery()
    names = {p.name for p in env.out.glob('automatic-public-*.json')}
    assert names == {f'automatic-public-{kind}{suffix}.json' for suffix in ('', '-2')
                     for kind in ('intent', 'complete', 'projection', 'delivery')}
    rows = [json.loads((env.out / f'automatic-public-intent{s}.json').read_text())['snapshot_id'] for s in ('', '-2')]
    assert rows == [first['candidate_snapshot'], second['candidate_snapshot']]
    for suffix in ('', '-2'):
        ordinary_batch.require_automatic_closure(env.out, policy.profile, {'id': env.case_id}, suffix)
    # The earlier policies still accept exactly one run.
    single = {**policy.profile, post.OPTION: post.HELM_RECHECK_POLICY}
    with pytest.raises(ValueError, match='second'):
        ordinary_batch.require_automatic_closure(env.out, single, {'id': env.case_id}, '-2')
    (env.out / 'automatic-public-complete-2.json').unlink()
    with pytest.raises(FileNotFoundError):
        ordinary_batch.require_automatic_closure(env.out, policy.profile, {'id': env.case_id}, '-2')


def test_interrupted_first_run_never_opens_the_second_slot(controller):  # noqa: F811
    factory, env, _, edit = controller
    env.runner.closed = False
    policy = repeat(factory)
    with pytest.raises(Exception):
        policy.after_edit(edit(), {})
    env.runner.closed = True
    assert repeat(factory).after_edit(edit('// later\n'), {}) is None
    assert env.runner.starts == 1


@pytest.mark.parametrize('option, started', [(post.HELM_RECHECK_POLICY, 0), (post.MATRIX_POLICY, 0),
                                             (post.POLICY, 0), (post.HELM_REPEAT_POLICY, 1),
                                             (post.MATRIX_REPEAT_POLICY, 1)])
def test_follow_up_reserve_changes_only_the_new_policies(controller, option, started):  # noqa: F811
    factory, env, _, edit = controller
    # 1,800 s check under the rerun standard, first edit 20 minutes into the action window.
    env.action_deadline = 1000 + 3420 - 1200
    limits = {'model': {'request_seconds': 300}, 'budget': {'calls': 250},
              'tools': {'shell_seconds': 300, 'public_seconds': 1800}}
    factory({post.OPTION: option, **limits}).after_edit(edit(), {})
    assert env.runner.starts == started
    assert post_edit_public.follow_up_seconds(20) == 20


@pytest.mark.parametrize('cid', sorted(fields.cited()))
def test_verified_quotes_select_a_registered_observer_without_a_role_label(cid, monkeypatch):
    spec = fields.registered(cid, fields.CITED)
    for old in (fields.VERSION, fields.TRANSITIONS, fields.CROSSED):
        other = fields.registered(cid, old)
        if other and other.digest == spec.digest:
            assert (other.modes, other.manifest, other.source) == (spec.modes, spec.manifest, spec.source)
            break
    else:
        pytest.fail('A cited observer must reuse a registered program')
    task = ' and '.join(spec.anchors)
    monkeypatch.setattr(fields, 'validate', lambda _: SimpleNamespace(
        version=spec.version, anchors=spec.anchors, requirement=sha256(task.encode()).hexdigest()))

    def handoff(role, quote=task):
        return {'clear_requirements': [{'type': role, 'sources': [
            {'document': 'task', 'start_line': 1, 'end_line': 1, 'quote': quote}]}]}
    assert fields.select({}, handoff('preserve'), task) and fields.select({}, handoff('change'), task)
    assert not fields.select({}, handoff('preserve', spec.anchors[0]), task)
    assert not fields.select({}, handoff('preserve', 'not in the task'), task)
    assert not fields.select({}, {'clear_requirements': []}, task)


def test_matrix_grounding_ignores_only_the_role_label():
    cid = 'R3-YTT-550'
    word = public_feedback.FOCUSED_RULES[cid].anchors[0]
    row = {'type': 'preserve', 'sources': [{'document': 'task', 'start_line': 1, 'end_line': 1, 'quote': word}]}
    data = {'clear_requirements': [row]}
    assert not public_feedback.grounded(cid, data, word)
    assert public_feedback.grounded(cid, data, word, any_role=True)
    assert not public_feedback.grounded(cid, data, 'another task', any_role=True)


def test_v1_panel_is_unchanged_and_v2_differs_only_in_method(tmp_path):
    import benchmark_index
    import research150 as v1
    import research150_v2 as v2
    assert sha256(v1.MASTER.read_bytes()).hexdigest() == V1_SHA256
    old, new = v1.load(), v2.load()
    assert old['units'] == new['units']
    assert {k for k in old if old[k] != new[k]} == {inv.FIELD, 'research_case_options'}
    assert new[inv.FIELD] == inv.FOLDED and new['rerun_standard'] == old['rerun_standard']
    a, b = old['research_case_options'], new['research_case_options']
    index = benchmark_index.case_index()
    changed = {cid for cid in a if a[cid] != b[cid]}
    helm = {cid for cid in a if index[cid]['track'] == 'R1'}
    assert changed == helm | set(public_feedback.FOCUSED_RULES) | set(fields.cited())
    # No route loses anything that v1 gave it.
    assert all(set(a[cid]) <= set(b[cid]) for cid in a)
    with pytest.raises(ValueError):
        v1.validate(new)
    with pytest.raises(ValueError):
        v2.validate(old)
    v2.write(tmp_path / 'plan')
    v2.check(tmp_path / 'plan')
    assert json.loads((tmp_path / 'plan/PLAN.json').read_text())['version'] == 'research150-v2'
