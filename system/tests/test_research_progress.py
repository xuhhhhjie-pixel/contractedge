"""Deterministic boundary tests for opt-in research investigation feedback."""
import json
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import investigation as inv
from tests.test_research_investigation import env  # noqa: F401 — shared isolated runtime fixture


GUARD = 'investigation-window-v4-guard'
GUIDED = 'investigation-window-v4'


def station(tmp_path, version=GUIDED):
    return inv.Window.for_version(tmp_path / 'tools.jsonl', version)


def action(window, sequence, command='search', output='', code=1, source='a'*64,
           *, calls=170, tokens=None, m2=None):
    row = dict(sequence=sequence, command=command, output=output, returncode=code)
    if m2 is None:
        visible = window.shell(row, source, 70000)
        if visible != output:
            row['model_output'] = visible
    else:
        row['m2'] = {'status': m2, 'source': source}
    window.track(row, source)
    note = window.note(row, calls, 70000, tokens)
    return row, note


@pytest.mark.parametrize('output,code', [('', 1), ('x'*59, 0), ('x'*2648, 0), ('bad', 2)],
                         ids=['empty', 'short', 'long', 'error'])
def test_controller_reports_same_receipt_even_after_focus(tmp_path, output, code):
    window = station(tmp_path, GUARD)
    for i in range(1, 6):
        row, note = action(window, i, output=output, code=code)
        assert row['output'] == output and row['returncode'] == code
        if i in (3, 5):
            assert row['progress_repeat']['count'] == i
            assert 'same command' in note and 'search' not in note
            assert row['decision_hint'] == 'pivot'
        else:
            assert row.get('decision_hint') != 'pivot'
    if len(output) >= 384:
        assert row['same_output_as'] == 1


def test_tally_pressure_distinct_from_calls_or_context(tmp_path):
    model = SimpleNamespace(profile={'request_capacity': {'context_limit': 1048576},
        'model': {'max_output_tokens': 8192}, 'budget': {'calls': 250}, inv.FIELD: GUIDED},
        budget=SimpleNamespace(max_tokens=10_000_000, reserved_tokens=9_920_000),
        n_calls=210, anchor=((), 'reply', 60000))
    calls, space, tokens = inv.budget_before_observation(model, [{'content':'a'}])
    row, note = action(station(tmp_path), 209, calls=calls, tokens=tokens)
    assert calls == 40 and space > 1000000
    assert '80000' in note and '40' in note and 'ce-edit' in note
    assert row['decision_hint'] == 'finish'
    assert row['token_budget']['reference_turns'] == 1


@pytest.mark.parametrize('change', ['exit', 'command', 'raw', 'source', 'edit', 'gap'])
def test_no_stale_warning_across_boundaries(tmp_path, change):
    w = station(tmp_path)
    original = dict(command='inspect "a  b"', output='same', code=0)
    for i in (1, 2):
        action(w, i, **original)
    updated = dict(original)
    if change == 'edit':
        w.edited()
    if change == 'source':
        updated['source'] = 'b'*64
    if change == 'command':
        updated['command'] = 'inspect "a b"'
    if change == 'exit':
        updated['code'] = 1
    if change == 'raw':
        updated['output'] += ' '
    assert 'progress_repeat' not in action(w, 8 if change == 'gap' else 3, **updated)[0]
    assert 'progress_repeat' not in action(w, 9 if change == 'gap' else 4, **original)[0] or change == 'command'


def test_interleaving_and_cooldown_bounded_even_for_many_commands(tmp_path):
    w = station(tmp_path)
    rows = [action(w, i, command='cmd%d' % (i % 2))[0] for i in range(1, 101)]
    assert [r['sequence'] for r in rows[:9] if r.get('decision_hint') == 'pivot'] == [5, 6, 9]
    assert rows[4]['progress_repeat']['recent_actions'] == [1, 3, 5]
    assert len([r for r in rows if r.get('decision_hint') == 'pivot']) <= 14
    for i in range(101, 501):
        action(w, i, command=str(i))
    assert len(w.traces) <= 6


def test_changed_bytes_hidden_by_paging_are_distinct(tmp_path):
    w = station(tmp_path)
    for i in range(1, 4):
        row, _ = action(w, i, output='日'*2200+str(i)+'a'*1900, code=0)
        assert 'progress_repeat' not in row and 'same_output_as' not in row


def test_post_edit_and_low_budget_take_priority(tmp_path):
    w = station(tmp_path)
    w.edited()
    for i in range(1, 4):
        row, note = action(w, i)
    assert 'latest diff' in note and 'ce-edit' not in note
    for i in (4, 5):
        row, note = action(w, i, calls=6-i)
    assert row.get('decision_hint') != 'pivot'


@pytest.mark.parametrize('version', [inv.VERSION, inv.EFFICIENT, inv.ADAPTIVE, GUARD, GUIDED])
def test_ordered_research_versions_require_research_role(version, tmp_path):
    from tests.test_research_candidate import selection
    import research_selection
    case = selection()
    case[inv.FIELD] = version
    research_selection.validate(case)
    with pytest.raises(ValueError):
        research_selection.validate(dict(case, mode='baseline'))
    with pytest.raises(ValueError):
        inv.validate({inv.FIELD: version, 'fusion_pair': {'arm': 'BASELINE'},
                      'research_fusion': {'bound': True}, 'round_unit': {'number': 1}})
    with pytest.raises(ValueError):
        station(tmp_path, version + '-unknown')


def test_v3_and_guard_are_identical_until_stall_and_v3_never_pivots(tmp_path):
    old = station(tmp_path, inv.ADAPTIVE)
    guarded = station(tmp_path, GUARD)
    for i in range(1, 9):
        word = 'distinct' + str(i) if i <= 5 else 'again'
        a = action(old, i, command=word, output='a'*700, code=0)
        b = action(guarded, i, command=word, output='a'*700, code=0)
        assert 'progress_repeat' not in a[0]
        if i < 8:
            assert a == b
        else:
            assert b[0]['decision_hint'] == 'pivot' and a[0]['model_output'] == b[0]['model_output']


def test_budget_estimate_missing_and_legacy_tuple():
    model = SimpleNamespace(profile={'request_capacity': {'context_limit': 30000},
        'model': {'max_output_tokens': 1000}, 'budget': {'calls': 8}, inv.FIELD: GUIDED},
        budget=SimpleNamespace(max_tokens=10000, reserved_tokens=9999), n_calls=4, anchor=None)
    assert inv.budget_before_observation(model, []) == (4, 29000, {'remaining': 1})
    for v in [inv.ADAPTIVE, GUARD]:
        model.profile[inv.FIELD] = v
        assert inv.budget_before_observation(model, []) == (4, 29000)


@pytest.mark.parametrize('reply,term', [
    ({'status': 'PATH_OUTSIDE_PUBLIC_SCOPE'}, 'omit path'),
    ({'status': 'SCAN_INCOMPLETE', 'next_scan': {'cursor':'a'}}, 'next_scan'),
    ({'status': 'INDEX_PAGE', 'hits': [], 'next': {'source': 'x'}}, 'this page'),
    ({'status': 'INVALID_OPERATION_OR_FIELDS'}, '"text"'),
    ({'status': 'PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER'}, '"text"'),
    ({'status': 'PROVIDE_ONE_SINGLE_LINE_TEXT_OR_IDENTIFIER'}, '"text"'),
])
def test_hints_are_static_and_usable(reply, term):
    hint = inv.retrieval_hint(dict(reply, path='untrusted text here'))
    assert term in hint and 'untrusted' not in hint
    assert len(hint.encode()) < 175


@pytest.mark.parametrize('reply', [
    {'status':'INDEX_PAGE', 'hits':[{}], 'next':{}}, {'status':'INDEX_PAGE', 'hits':[]},
    {'status':'NOT_FOUND_IN_SCANNED_SCOPE'}, {'status':'SCAN_INCOMPLETE', 'hits':[{}]},
])
def test_no_invented_continuation(reply):
    assert not inv.retrieval_hint(reply)


@pytest.mark.parametrize('version', [GUARD, GUIDED])
def test_real_environment_and_agent_render_exactly_one_feedback(tmp_path, env, version):
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
    from contractedge.graph_repair.harness import research_fusion
    from contractedge.graph_repair.prompts.build import agent_config
    from dataclasses import replace
    from pathlib import Path
    active = replace(variant('live-equivalent'), m2_retrieval=True)
    template = Path(__file__).with_name('graph_repair').joinpath('livesweagent.fixture.yaml').read_text()
    settings = agent_config(template, active, formal_live=True, prefer_m2=True)['agent']
    settings = research_fusion.prompt_settings(settings, {'allowed_paths':['*.py'],'forbidden_paths':[]},
                                               active=active)
    settings['action_observation_template'] += OBSERVATION_TEMPLATE
    guide = inv.configure(settings, version, build_only=True)
    assert (guide == inv.ADAPTIVE_GUIDE) == (version == GUARD)
    env.window = station(tmp_path, version)
    if version == GUIDED:
        env.investigation_budget = lambda: (171, 65000, {'remaining': 700000, 'reference_turns': 15})
    env.stdout = ''
    env.candidate_checks.observe = lambda *a: ('diagnostic kept', True)
    stub = SimpleNamespace(n_calls=79, get_template_vars=lambda: {})
    agent = ContractGraphAgent(stub, env, ce_variant=active, ce_state=tmp_path/'state',
                               action_observation_template=settings['action_observation_template'])
    agent.extra_template_vars = {}
    for _ in range(3):
        agent.get_observation({'content': 'THOUGHT: check\n```bash\ninspect\n```'})
    assert len(agent.messages) == 3 and env.commands == ['inspect']*3
    text = agent.messages[-1]['content']
    assert text.count('<investigation_budget>') == 1 and 'diagnostic kept' in text
    assert 'same command' in text and '<returncode>1</returncode>' in text
    assert ('700000' in text) == (version == GUIDED)
    assert 'Reflect on' not in text
    log = list(map(json.loads, (tmp_path/'tools.jsonl').read_text().splitlines()))
    assert len(log)==3 and log[-1]['investigation_budget'] in text and log[-1]['output']==''


def test_recovery_guide_with_actual_m2_and_unchanged_permissions(env, tmp_path):
    env.window = station(tmp_path)
    for query, error in [
        ({'op':'find','path':'','symbol':'Thing'}, 'PATH_OUTSIDE_PUBLIC_SCOPE'),
        ({'op':'uses','symbol':'example-key'}, 'PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER'),
        ({'op':'uses','symbol':'example-key','kind':'literal'}, 'INVALID_OPERATION_OR_FIELDS')]:
        result = env.execute('ce-m2 ' + json.dumps(query))
        assert json.loads(result['output'])['status'] == error
        if error=='PATH_OUTSIDE_PUBLIC_SCOPE':
            assert 'omit path' in result['investigation_budget']
        if error=='PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER':
            hint = result['investigation_budget']
            suggested = hint[hint.index('ce-m2 '):hint.index('}.')+1]
            assert json.loads(env.execute(suggested)['output'])['status'] == 'NOT_FOUND_IN_SCANNED_SCOPE'
    assert not env.commands


def test_pages_and_submissions_never_receive_a_pivot(env, tmp_path, monkeypatch):
    from minisweagent.environments.docker import DockerEnvironment
    env.window = station(tmp_path)
    for _ in range(6):
        result = env.execute('ce-page invalid')
        assert 'same command' not in result['investigation_budget']
    assert env.window.traces == {}
    marker = {'output': 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT', 'returncode': 0}
    monkeypatch.setattr(DockerEnvironment, 'execute', lambda *a, **k: marker.copy())
    for _ in range(3):
        assert 'investigation_budget' not in env.execute('submit')
    assert not env.window.traces


@pytest.mark.parametrize('version', [GUARD, GUIDED])
def test_new_selection_changes_one_field_never_replaces_file(tmp_path, version):
    from tests.test_research_candidate import selection
    from derive_investigation_selection import derive
    original = selection()
    a, b = tmp_path/'original.json', tmp_path/'new.json'
    a.write_text(json.dumps(original))
    result = derive(a, b, version)
    assert result['cases'] == 2 and result['status'] == 'SELECTION_ONLY'
    assert json.loads(b.read_text()) == {**original, inv.FIELD: version}
    with pytest.raises(FileExistsError):
        derive(a, b, version)
    with pytest.raises(FileExistsError):
        derive(a, a, version)
    assert json.loads(a.read_text()) == original
    for bad in ({**original, 'mode':'baseline'}, {**original, inv.FIELD:version}):
        a.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            derive(a, tmp_path/'reject.json', version)
        assert not (tmp_path/'reject.json').exists()


def test_old_runtime_without_anchor_uses_only_real_balance():
    model = SimpleNamespace(profile={'request_capacity': {'context_limit': 30000},
        'model': {'max_output_tokens': 1000}, 'budget': {'calls': 24}, inv.FIELD: GUIDED},
        budget=SimpleNamespace(max_tokens=10000, reserved_tokens=3300), n_calls=3)
    assert inv.budget_before_observation(model, [dict(content='abc')]) == (21, 28997, {'remaining': 6700})


@pytest.mark.parametrize('version', [inv.ADAPTIVE, GUARD, GUIDED])
def test_behavior_review_is_scoped_to_build_only(tmp_path, version):
    from contractedge.graph_repair.harness import public_feedback as fb
    observations = {'action_observation_template': '{{output.output}}'}
    assert inv.configure(dict(observations), version, build_only=False) == inv.ADAPTIVE_GUIDE
    guide = inv.configure(dict(observations), version, build_only=True)
    assert ('active caller' in guide) == (version == GUIDED)
    profile = {inv.FIELD: version, fb.FIELD: fb.FOCUSED,
               'case': {'id': 'public-build', 'task_manifest_sha256': 'f'*64},
               'shared_public': {'kind': 'published-build'},
               'public_execution_feedback': 'public-execution-receipt-v1',
               'round_unit': {'number': 1}, 'fusion_pair': {'arm': 'RESEARCH'},
               'research_fusion': {'kind': 'literal'}, 'budget': {'calls': 250}}
    model = SimpleNamespace(profile=profile, n_calls=17)
    f = fb.Feedback(profile, {}, '', tmp_path, model)
    source = 'd'*64
    def observe(execution):
        build = dict(public_snapshot_id='new', source_sha256=source, status=execution,
                     stderr_excerpt='', launcher=dict(timed_out=False))
        edit = dict(edits_applied=True, candidate_snapshot='new', before_snapshot='old', changed_paths=[])
        row = dict(sequence=1, literal=edit, command='ce-edit {}',
                   system_observation=json.dumps({'public_build': build}))
        result = {}
        f.observe(row, result, source)
        return result['public_feedback_note']
    note = observe('EXECUTION_PASS')
    assert note['status'] == 'COMPILED_ONLY' and note['failed_fields_by_mode'] is None
    assert ('final output' in note['next']) == (version == GUIDED)
    assert 'final output' not in observe('EXECUTION_FAILED')['next']
    model.n_calls = 249
    assert 'final output' not in observe('EXECUTION_PASS')['next']
