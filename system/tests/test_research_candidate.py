"""Counterexamples for research-only execution and bounded observations."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

import pytest

from contractedge.graph_repair.harness import investigation as inv, public_feedback as feedback

sys.path.insert(0, str(Path(__file__).parents[1]/'release'))


def selection():
    case = 'R3-KUBESPAWNER-451'
    return {'mode': 'research', inv.FIELD: 'investigation-window-v3',
            feedback.FIELD: 'public-feedback-v3', 'research_case_options': {
                case: {'public_dependency_locator': 'public-dependency-locator-v1',
                       'post_edit_public_validation': 'post-edit-public-validation-v1'},
                'other': {}},
            'units': [{'planning_unit': 1, 'planning_seed_only': 100,
                       'case_order': [case, 'other'], 'arm_order': [
                           {'case': c, 'arm': 'RESEARCH'} for c in (case, 'other')]}]}


def test_research_mode_is_ordered_bound_and_has_no_baseline_slot():
    import research_selection as rs
    data = selection()
    assert rs.validate(data) == data['research_case_options']
    for mutate in (lambda d: d['units'][0]['arm_order'][1].update(arm='BASELINE'),
                   lambda d: d['units'][0]['case_order'].reverse(),
                   lambda d: d['units'].append(d['units'][0]),
                   lambda d: d['research_case_options'].pop('other'),
                   lambda d: d['research_case_options'].update(unknown={}),
                   lambda d: d.update(mode='baseline'),
                   lambda d: d.update(calls_per_arm=26),
                   lambda d: d.update(research_public_dependency_locator='a'),
                   lambda d: d['research_case_options']['other'].update(
                       post_edit_public_validation='post-edit-public-validation-v1')):
        changed = deepcopy(data)
        mutate(changed)
        with pytest.raises(ValueError):
            rs.validate(changed)


def test_paged_public_feedback_retains_raw_and_preserves_exact_utf8(tmp_path):
    window = inv.Window(tmp_path/'log', adaptive=True)
    source = 'a'*64
    original = ('故障🧪\r\n' + chr(0)*40 + '"\\') * 600 + 'last error'
    row = {'sequence': 3, 'output': 'edits applied'}
    result = dict(output=original, returncode=1, public_execution_receipt={'snapshot_id':'checked'})
    view = window.public(row, source, result, automatic=True)
    assert row['output'] == 'edits applied' and row['automatic_public_output'] == original
    assert result['output'] == original and view['returncode'] == 1
    assert view['public_execution_receipt'] == result['public_execution_receipt']
    assert len(json.dumps(view['output'], ensure_ascii=False).encode()) - 2 <= inv.PUBLIC_WIRE_BYTES
    header, text = view['output'].split('\n', 1)
    head, tail = re.split(r'\n\[Tail bytes \d+:\d+\]\n', text)
    assert tail.endswith('last error')
    window.journal.write_text(json.dumps(row)+'\n')
    while 'Next: ' in header:
        command = header.split('Next: ')[1][:-1]
        assert window.read(command, 'new')['returncode'] != 0
        page = window.read(command, source)['output']
        assert len(page.encode()) <= inv.PAGE
        assert inv.wire_bytes(page) <= inv.PUBLIC_WIRE_BYTES
        header, chunk = page.split('\n', 1)
        head += chunk
    assert head + tail == original
    row['automatic_public_output'] += 'x'
    window.journal.write_text(json.dumps(row)+'\n')
    with pytest.raises(ValueError, match='identity'):
        window.read(command, source)


def test_repeated_m2_uses_keep_every_location_scope_and_native_cursor():
    hits = [dict(path='foo', file_sha256='a'*64, parser='LEXICAL_ONLY',
                 start_line=n, end_line=n) for n in (5, 7, 11, 98)]
    response = dict(op='uses', status='INDEX_PAGE', hits=hits, limitations=[{'reason':'large'}],
                    next={'source':'candidate', 'hit_offset':4})
    expected = deepcopy(response)
    view = inv.index_view(response)
    assert response == expected
    assert len(json.dumps(view)) < len(json.dumps(expected))
    assert view['next'] == response['next'] and view['limitations'] == response['limitations']
    assert view['hit_groups'] == [dict(path='foo', file_sha256='a'*64,
                                       parser='LEXICAL_ONLY', lines=[5, 7, 11, 98])]
    hits[-1]['new_field'] = 'cannot drop this'
    assert inv.index_view(response) == response


def test_cross_version_admission_is_conditional_and_exact():
    import audit_research_compatibility as ar
    from compare_contracts import pair_key
    old, new = '0'*64, '1'*64
    common = dict(system_implementation_sha256=old, budget={'calls':24},
                  case={'id':'x'}, score={'timeout_seconds':3600})
    other = {**common, 'system_implementation_sha256':new}
    assert pair_key(common) != pair_key(other)
    assert ar.common_diff(common, other, old, new) == []
    for key in ('budget', 'case', 'score', 'system_implementation_sha256'):
        assert ar.common_diff(common, {**other, key:False}, old, new) == [key]
    assert ar.common_diff(common, {**other, 'unknown':None}, old, new) == ['unknown']
    assert ar.common_diff(common, {**other, 'budget':{'calls':24.0}}, old, new) == ['budget']


def test_runtime_fingerprint_requires_every_request_and_response(tmp_path):
    import audit_research_compatibility as audit
    model = 'deepseek-flash'
    def write(path, row):
        path.write_text(json.dumps(row))
        return sha256(path.read_bytes()).hexdigest()
    def provision(index, version):
        directory = tmp_path/'provider-attempts'/f'{index:02d}'
        directory.mkdir(parents=True, exist_ok=True)
        req = write(directory/'request.body', dict(model=model))
        res = write(directory/'response.body', dict(model=model, system_fingerprint=version))
        entry = dict(mode='paid', start_monotonic=index, expected_url='https://api.deepseek.com/chat/completions',
                     body_sha256=req)
        write(directory/'transport_entry.json', entry)
        write(directory/'transport_result.json', dict(entry, response_sha256=res, final_url=entry['expected_url']))
        write(directory/'http.json', dict(status=200))
        return directory
    assert audit.backend(tmp_path, 0, model) is None
    provision(1, 'a')
    assert audit.backend(tmp_path, 1, model) == (model, 'a')
    first = sha256((tmp_path/'provider-attempts/01/request.body').read_bytes()).hexdigest()
    assert audit.backend(tmp_path, 1, model, first) == (model, 'a')
    assert audit.backend(tmp_path, 1, model, '0'*64) is None
    assert audit.backend(tmp_path, 2, model) is None
    for other in ('b', None, '', 1):
        provision(2, other)
        assert audit.backend(tmp_path, 2, model) is None
    last = provision(2, 'a')
    assert audit.backend(tmp_path, 2, model) == (model, 'a')
    assert audit.backend(tmp_path, 1, model) is None
    for filename in ['request.body', 'response.body', 'transport_result.json', 'http.json']:
        write(last/filename, {})
        assert audit.backend(tmp_path, 2, model) is None
        provision(2, 'a')


def test_reviewed_transition_preserves_missing_cases_and_metrics(monkeypatch):
    import audit_research_compatibility as audit
    old, new = 'a'*64, 'b'*64
    def row(role, version):
        return {'common': {audit.IMPLEMENTATION: version, 'model': {'id': 'model'}},
                'identity': dict(system_commit=version[:40], arm=role, pair_key_sha256=version, freeze_sha256=version),
                'method_sha256': 'e'*64}
    base = {'case': row(audit.BASE, old)}
    study = {'case': row(audit.STUDY, new), 'missing': row(audit.STUDY, new)}
    proof = dict(implementations=[old, new], changed_protected_files=[], delta_sha256='3'*64)
    monkeypatch.setattr(audit, 'transition', lambda *args: proof)
    initial = audit.audit(base, study, old, new, set(), {})
    assert initial['completed_pairs'] == 0 and initial['preflight_matches'] == 1
    assert [r['status'] for r in initial['cases']] == ['REQUIRES_SOURCE_REVIEW', 'MISSING_BASELINE']
    with pytest.raises(ValueError, match='Stale'):
        audit.audit(base, study, old, new, {'8'*64}, {})
    review = set(initial['source_transitions'])
    state = {'execution': 'COMPLETED', 'legal_delivery': True, 'replayed': True, 'score_receipt_verified': True,
             'score_calls_confirmed': 1, 'score_status_raw': 'PASS', 'behavior': 'PASS'}
    costs = dict(model_requests_dispatched=1, confirmed_transport_entries=1, settled_requests=1,
                 usage_origin='PROVIDER_REPORTED', unknown_reservations=0, unknown_reserved_micro_cny=0,
                 settled_micro_cny=100, provider_cache_hit_tokens=100, provider_cache_miss_tokens=20)
    a = dict(state=dict(state, behavior='SEMANTIC_FAIL', score_status_raw='SEMANTIC_FAIL'),
             accounting=costs, gt={}, time={})
    b = dict(state=state, accounting=dict(costs, settled_micro_cny=80), gt={}, time={})
    fingerprints = ['original', 'different']
    monkeypatch.setattr(audit, '_arm', lambda r, gt: (a, fingerprints[0]) if r['identity']['arm'] == audit.BASE
                        else (b, fingerprints[1]))
    def result():
        return audit.audit(base, study, old, new, review, {})
    assert result()['cases'][0]['status'] == 'BACKEND_UNVERIFIED_OR_CHANGED'
    fingerprints[1] = 'original'
    assert result()['completed_pairs'] == 1
    assert result()['pass_discordance']['research_only'] == 1
    assert result()['paired']['settled_micro_cny']['mean_delta'] == -20
    assert result()['paired']['f1']['n'] == 0
    assert result()['paired']['provider_cache_hit_tokens']['mean_delta'] == 0
    assert result()['status_counts'] == {'MISSING_BASELINE': 1, 'PAIRED': 1}
    assert result()['cases'][0]['observations']['RESEARCH']['behavior'] == 'PASS'
    assert result()['cases'][0]['observations']['BASELINE']['settled_micro_cny'] == 100
    assert result()['cases'][0]['observations']['BASELINE']['f1'] is None
    b['accounting']['unknown_reservations'] = 1
    assert result()['cases'][0]['status'] == 'INCOMPLETE_ACCOUNTING'
    state['execution'] = 'TECHNICAL_STOP'
    assert result()['cases'][0]['status'] == 'NO_COMPLETED_PAIR'
    base['case']['common']['seed'] = 2
    assert result()['cases'][0]['status'] == 'CONTRACT_MISMATCH'


def test_adaptive_anchor_recovery_uses_only_prior_visible_coordinates(tmp_path):
    w = inv.Window(tmp_path/'journal', adaptive=True)
    row = {'sequence': 1, 'output': 'ignored'}
    reply = dict(op='uses', source='a'*64, status='INDEX_PAGE', hits=[
        dict(start_line=8, end_line=8, file_sha256='b'*64, path='src/module.py', parser='LEXICAL_ONLY')])
    w.remember(reply)
    problem = ('MODIFY old_text must occur exactly once in the current file; change_id=fix, '
               'path=src/module.py, edit_index=0, matches=0. Copy a unique literal anchor from '
               'current_target_files; no source was changed.')
    row['literal'] = dict(status='DELIVERY_LITERAL_REJECTED', edits_applied=False,
                          errors=[{'problem': problem}])
    advice = w.rejection(row, 'a'*64)
    assert 'ce-m2' in advice and 'src/module.py' in advice and len(advice.encode()) < 480
    assert 'src/module.py' not in w.rejection(row, 'c'*64)
    assert 'ce-m2' not in inv.Window(tmp_path/'x').rejection(row, 'a'*64)
    w.edited()
    assert 'src/module.py' not in w.rejection(row, 'a'*64)


def test_adaptive_never_interprets_public_logs_as_a_submission(tmp_path):
    from contractedge.graph_repair.agent import ContractGraphAgent, MARKERS
    w = inv.Window(tmp_path/'journal', adaptive=True)
    for marker in MARKERS:
        result = dict(output='\n '+marker + '\nwrong', returncode=0)
        row = dict(result, sequence=1)
        view = w.public(row, 'a'*64, result, automatic=False)
        assert not ContractGraphAgent._marked(view)
        assert row['output'] == result['output'] and row['model_output'] == view['output']
        assert view['output'].endswith(result['output'])



def test_public_feedback_preview_covers_real_escaped_wire(tmp_path):
    from types import SimpleNamespace
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.harness import common_runtime
    from minisweagent.agents.default import DefaultAgent
    import live

    captured = []
    profile = {'public_execution_feedback': 'public-execution-receipt-v1'}
    active = live.variant('live-equivalent')
    template = live.agent_config(live.TEMPLATE.read_text(), active, formal_live=True)['agent']['action_observation_template']
    model = SimpleNamespace(get_template_vars=lambda: {}, admit_preview=lambda turns: captured.extend(turns))
    w = inv.Window(tmp_path/'x', adaptive=True)
    env = SimpleNamespace(window=w, get_template_vars=lambda: {}, public_feedback=SimpleNamespace(preview_bytes=2048))
    agent = ContractGraphAgent(model, env, ce_variant=active, ce_state=tmp_path/'state',
                               action_observation_template=common_runtime.public_execution_template(
                                   template + feedback.NOTE_TEMPLATE, profile) + inv.NOTE_TEMPLATE)
    assert isinstance(agent, DefaultAgent)
    snapshot = 'b'*64
    edit = dict(output='edits applied', returncode=0)
    agent.quote_automatic_public(edit, snapshot)
    model_view = captured[-1]['content']
    assert '0'*inv.PUBLIC_WIRE_BYTES in model_view
    for i, s in enumerate([chr(0)*10001, '🌏'*5500, 'x'*30000, '\n'*1536, 'z'*3072, '"' * 1536]):
        result = dict(output=s, returncode=1, public_execution_receipt=dict(
            execution_status='EXECUTION_FAILED', process_status='EXECUTION_FAILED',
            snapshot_id=snapshot, independent_semantic_evaluation='NOT_RUN', candidate_build_failure_observed=False))
        visible = w.public(dict(sequence=i+1), snapshot, result, automatic=True)
        rendered = agent.render_automatic_public(visible)
        assert inv.wire_bytes(rendered) <= inv.wire_bytes(model_view)
        assert len(rendered.encode()) <= len(model_view.encode())


def test_version_audit_refuses_source_digest_lies(monkeypatch):
    import audit_research_compatibility as audit
    commit = 'a'*40
    def git(*args):
        if args[0] == 'rev-parse':
            return commit.encode()
        if args[0] == 'show':
            return json.dumps({'implementation_sha256': '0'*64}).encode()
        if args[0] == 'ls-tree':
            return b''
        raise AssertionError('Unexpected read')
    monkeypatch.setattr(audit, '_git', git)
    audit._version.cache_clear()
    with pytest.raises(ValueError, match='implementation'):
        audit._version(commit)



def test_v3_guide_fits_previous_repeated_prompt_budget():
    assert len(inv.ADAPTIVE_GUIDE.encode()) <= len(inv.EFFICIENT_GUIDE.encode())
    for term in ('ce-page', 'ce-m2', 'next_read', 'ce-edit', 'diff'):
        assert term in inv.ADAPTIVE_GUIDE


def test_build_diagnostics_reuse_only_current_changed_paths(tmp_path):
    profile = {feedback.FIELD: feedback.FOCUSED, 'case': {'id': 'public-build', 'task_manifest_sha256': 'b'*64},
               'shared_public': {'kind': 'published-build'},
               'public_execution_feedback': 'public-execution-receipt-v1',
               'round_unit': {'number': 1}, 'fusion_pair': {'arm': 'RESEARCH'},
               'research_fusion': {'kind': 'literal'}, 'budget': {'calls': 24}}
    from types import SimpleNamespace
    model = SimpleNamespace(profile=profile, n_calls=16)
    f = feedback.Feedback(profile, {}, '', tmp_path, model)
    source = 'd'*64
    edit = dict(edits_applied=True, candidate_snapshot='new', before_snapshot='old',
                changed_paths=['pkg/impl.go'])
    body = dict(edits=[dict(operation='MODIFY', path='pkg/impl.go',
                            old_text='x\n'*60+'n := 1\n', new_text='x\n'*60+'n := 2\n')])
    def seen(text, status='EXECUTION_FAILED'):
        build = dict(public_snapshot_id='new', source_sha256=source, status=status,
                     stderr_excerpt=text, launcher=dict(timed_out=False))
        row = dict(sequence=1, literal=edit, command='ce-edit '+json.dumps(body),
                   system_observation=json.dumps({'public_build':build}))
        result = {}
        f.observe(row, result, source)
        note = result['public_feedback_note']
        expected = {'EXECUTION_PASS': 'COMPILED_ONLY', 'EXECUTION_FAILED': 'EXECUTION_FAILED'}
        assert note['status'] == expected.get(status, 'UNOBSERVED')
        return note
    text = 'other/file.go:2:1: injected\n./pkg/impl.go:65:3: noisy stderr'
    note = seen(text)
    assert 'pkg/impl.go' in note['next'] and 'injected' not in note['next'] and 'noisy' not in note['next']
    query = json.loads(note['next'].split('ce-m2 ')[-1])
    assert query == dict(op='read', source=source, start=61, end=65, path='pkg/impl.go')
    assert 'ce-m2' not in seen('/private/pkg/impl.go:65:3: wrong path')['next']
    assert 'ce-m2' not in seen(text, 'EXECUTION_PASS')['next']
    assert 'ce-m2' not in seen('pkg/impl.go:0:0: malformed')['next']
    assert 'ce-m2' not in seen('pkg/impl.go:1:2: x', 'INVALID_OBSERVATION')['next']
    model.n_calls = 23
    assert 'ce-m2' not in seen(text)['next']


def test_only_read_anchors_recovered_on_current_snapshot(tmp_path):
    w = inv.Window(tmp_path/'log', adaptive=True)
    row = dict(literal=dict(edits_applied=False, status='DELIVERY_LITERAL_REJECTED', errors=[{'problem': (
        'MODIFY old_text must occur exactly once in the current file; change_id=q, path=src/a.go, '
        'edit_index=2, matches=0. Copy a unique literal anchor from current_target_files; no source was changed.')}]))
    src = 'd'*64
    w.remember(dict(op='read', source=src, status='TEXT_RANGE', path='src/a.go',
                    file_sha256='b'*64, start_line=5, end_line=48))
    assert json.loads(w.rejection(row, src).split('ce-m2 ')[1])['end'] == 13
    row['literal']['errors'][0]['problem'] = row['literal']['errors'][0]['problem'].replace('matches=0','matches=3')
    assert 'ce-m2' not in w.rejection(row, src)
    assert 'Extend' in w.rejection(row, src)
    row['literal']['edits_applied'] = True
    assert not w.rejection(row, src)



def test_investigation_metrics_distinguish_pages_from_raw_reads_and_delivery():
    from export_research_feedback import investigation_metrics
    rows = [
        dict(sequence=1, m2={'status':'TEXT_RANGE'}, command='ce-m2 {}', output='raw',
             model_output='{"presentation":{"status":"PARTIAL_SOURCE_RANGE"}}'),
        dict(sequence=2, m2={'status':'TEXT_RANGE'}, command='ce-m2 {"op":"read","byte_offset":45}'),
        dict(sequence=3, m2={'status':'NOT_FOUND_IN_SCANNED_SCOPE'}),
        dict(sequence=4, shell_page={}, output='x'*9000, model_output='x'*3000),
        dict(sequence=5, command='ce-page a 20', page_request=True, returncode=1),
        dict(sequence=6, command='ce-edit ...', literal={'edits_applied':False}),
        dict(sequence=7, command='ce-edit ...', literal={'edits_applied':True}, public_log_page={}),
        dict(sequence=8, command='ce-page b 20', page_request=True, returncode=0)
    ]
    stats = investigation_metrics(rows)
    assert stats == dict(m2_read_ranges=2, m2_paged_ranges=1, m2_read_continuations=1,
                         shell_paged=1, public_logs_paged=1, page_requests=2, page_rejections=1,
                         rejected_edits=1, first_read_action=1)
    assert investigation_metrics([])['first_read_action'] is None
    with pytest.raises(ValueError, match='order'):
        investigation_metrics(rows + rows[-1:])
