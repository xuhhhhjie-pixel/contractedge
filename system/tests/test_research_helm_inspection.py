"""Direct checks for research-only, two-input Helm observations."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

from contractedge.graph_repair.harness import investigation, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
try:
    import research_selection
    from benchmark_index import case_index
finally:
    sys.path.pop(0)

CID = 'RW-CAND-114'
POLICY = 'post-edit-helm-inspection-v1'
INPUT_POLICY = 'post-edit-helm-inspection-v2'
LOG_POLICY = 'post-edit-helm-inspection-v3'
RECHECK_POLICY = 'post-edit-helm-inspection-v4'


def selection(cid=CID):
    return {'mode': 'research', investigation.FIELD: investigation.ADAPTIVE,
            public_feedback.FIELD: public_feedback.FOCUSED,
            research_selection.FIELD: {cid: {post.OPTION: POLICY}},
            'units': [{'planning_unit': 1, 'planning_seed_only': 23, 'case_order': [cid],
                       'arm_order': [{'case': cid, 'arm': 'RESEARCH'}]}]}


def profile():
    row = case_index()[CID]
    return {post.MARKER: post.RESEARCH_OPT_IN, post.OPTION: POLICY,
            'case': {'id': CID, 'dataset_release': row['release'], 'source_sha256': row['source_sha256'],
                     'task_manifest_sha256': row['task_manifest_sha256']},
            'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': {'enabled': True},
            'research': {'m4': {'kind': 'unregistered'}}, 'round_unit': {'number': 1},
            'shared_public': {'kind': 'published-helm', 'scenario': 'published-helm-render',
                              'environment_sha256': 'd'*64},
            'public_execution_feedback': 'public-execution-receipt-v1',
            'tools': {'public_seconds': 120}, investigation.FIELD: investigation.ADAPTIVE,
            public_feedback.FIELD: public_feedback.FOCUSED}


def test_helm_explicit_research_only():
    data = selection()
    assert research_selection.validate(data) == data[research_selection.FIELD]
    post.verify_profile(profile(), 'RESEARCH')
    data[research_selection.FIELD][CID] = {}
    assert research_selection.validate(data) == {CID: {}}
    for bad in [selection('R4-EXTERNAL-SECRETS-6933'), selection('unregistered'),
                dict(selection(), mode='pairs'), dict(selection(), research_investigation=investigation.EFFICIENT),
                dict(selection(), research_public_feedback=public_feedback.VERSION)]:
        with pytest.raises(ValueError):
            research_selection.validate(bad)
    for options in [{post.OPTION: POLICY, post.LOCATOR_FIELD: post.LOCATOR_VERSION},
                    {post.OPTION: post.POLICY}, {post.OPTION: POLICY+'x'}]:
        with pytest.raises(ValueError):
            research_selection.validate(dict(selection(), research_case_options={CID: options}))


@pytest.mark.parametrize('key,value', [
    ('fusion_pair', {'arm': 'BASELINE'}), ('tools', {'public_seconds': 0}),
    (post.MARKER, post.LOCATOR_PAIR), (post.OPTION, post.POLICY),
    (post.LOCATOR_FIELD, post.LOCATOR_VERSION), (public_feedback.FIELD, public_feedback.VERSION),
    (investigation.FIELD, None), ('shared_public', {'kind': 'published-build'}),
    ('shared_public', {'kind': 'published-helm', 'scenario': 'unknown', 'environment_sha256': 'a'*64}),
    ('shared_public', {'kind': 'published-helm', 'scenario': 'published-helm-render'}),
    ('research', {'m4': {'kind': 'registered'}})])
def test_helm_rejects_profile_drift(key, value):
    with pytest.raises(ValueError):
        post.verify_profile({**profile(), key: value}, 'RESEARCH')


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return sha256(path.read_bytes()).hexdigest()


def create_public(tmp_path, p):
    root = tmp_path/'public'
    folder = root/'task'
    task = {'inputs': {'trigger_values': 't.yaml', 'nontrigger_values': 'c.yaml'}}
    files = {'task.yaml': task, 'c.yaml': {}, 'environment.json': {},
             't.yaml': {'serviceAccount': {'name': 'unlikely_name', 'annotations': {'internal': 'rare_value'}},
                        'logging': {'enabled': True}, 'securityContext': {}}}
    hashes = {k: put(folder/k, v) for k, v in files.items()}
    p['shared_public']['environment_sha256'] = hashes['environment.json']
    case = p['case']
    case['task_manifest_sha256'] = put(folder/'manifest.json',
        {'case_id': CID, 'source_sha256': case['source_sha256'], 'files': list(files), 'file_sha256': hashes})
    put(root/'manifest.jsonl', {'task_path': 'task', 'case_id': CID, 'primary_class': 'R1',
                               'task_manifest_sha256': case['task_manifest_sha256'],
                               'source_sha256': case['source_sha256']})
    return root


def render(name, flag, args):
    return {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': name},
            'spec': {'template': {'spec': {'serviceAccountName': 'unlikely_name',
                                         'automountServiceAccountToken': flag,
                                         'containers': [{'args': args, 'securityContext': {}}]}}}}


def example(tmp_path, *, control='control', control_log=None, trigger_log=None):
    p = profile()
    root = create_public(tmp_path, p)
    directory = tmp_path/'run'
    raw = directory/'raw'
    runs = [{'scenario': name, 'timed_out': False, 'output_limited': False, 'exit_code': 0}
            for name in ('trigger', control)]
    put(raw/'public_execution.json', {'case_id': CID, 'status': 'EXECUTION_PASS', 'scenarios': runs,
                                      'private_materials_loaded': False, 'hidden_semantic_evaluation': 'NOT_RUN'})
    first = render('a', True, None)
    second = render('b', False, ['--v=10', '--zap-level=debug', '--invalid-secret=payload'])
    acct = {'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {
        'name': 'unlikely_name', 'annotations': {'internal': 'rare_value'}}, 'automountServiceAccountToken': False}
    c = ('# ' + '中文' * 820 + '\n' + json.dumps(first)) if control_log is None else control_log
    t = json.dumps(acct)+'\n---\n'+json.dumps(second) if trigger_log is None else trigger_log
    put(raw/(control+'.stdout'), c.encode())
    put(raw/'trigger.stdout', t.encode())
    for run in runs:
        put(raw/(run['scenario']+'.stderr'), b'')
    rec = {'sequence': 3, 'literal': {'candidate_snapshot': 'a'*64}}
    msg = {'output': c+t, 'returncode': 0, 'public_execution_receipt': {
        'snapshot_id': 'a'*64, 'execution_status': 'EXECUTION_PASS', 'process_status': 'EXECUTION_PASS',
        'independent_semantic_evaluation': 'NOT_RUN'}}
    win = investigation.Window(tmp_path/'tools.jsonl', adaptive=True)
    response = win.public(rec, 'b'*64, msg, automatic=True)
    return win, rec, response, p, root, directory


@pytest.mark.parametrize('mode', ['control', 'nontrigger-control'])
@pytest.mark.parametrize('version', [POLICY, INPUT_POLICY, LOG_POLICY, RECHECK_POLICY])
def test_project_same_snapshot_and_preserve_public_pages(tmp_path, mode, version):
    from contractedge.graph_repair.harness import helm_inspection
    import re
    win, rec, result, p, root, directory = example(tmp_path, control=mode)
    p[post.OPTION] = version
    before = deepcopy(result)
    reply = helm_inspection.project(rec, result, p, root, directory)
    assert result == before and reply['public_execution_receipt'] == before['public_execution_receipt']
    view = reply['output']
    assert rec['helm_view'] == 'TWO_RENDERS' and rec['public_log_view'] == view
    assert investigation.wire_bytes(view) <= investigation.PUBLIC_WIRE_BYTES
    for s in (mode, 'trigger', 'metadata.annotations=absent', 'input_annotation_pairs_present=1/1',
              'pod.automountServiceAccountToken=false', 'pod.automountServiceAccountToken=true',
              'container[0].args=null', '--v=10', '--zap-* count=1'):
        assert s in view
    assert not any(v in view for v in ('unlikely_name', 'payload', 'rare_value', 'debug', 'PASS'))
    assert 'payload' in rec['automatic_public_output']
    put(tmp_path/'tools.jsonl', rec)
    key = rec['public_log_page']['key']
    offsets = {int(x) for x in re.findall(r'@([0-9]+)', view)}
    assert offsets and f'ce-page {key} 0' in view
    for offset in offsets:
        cmd = f'ce-page {key} {offset}'
        page = win.read(cmd, 'b'*64)
        assert page['returncode'] == 0
        assert rec['automatic_public_output'].encode()[offset:offset+20].decode() in page['output']
        assert win.read(cmd, 'c'*64)['output'].startswith('STALE_PAGE')


@pytest.mark.parametrize('reason', [
    'failed', 'snapshot', 'digest', 'different_log', 'secret', 'wrong_case', 'timeout', 'truncated',
    'mixed', 'omitted', 'link', 'warnings', 'extra', 'values', 'profile', 'unexpected', 'broken',
])
@pytest.mark.parametrize('version', [POLICY, INPUT_POLICY, LOG_POLICY, RECHECK_POLICY])
def test_keep_original_on_missing_evidence(tmp_path, reason, version):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    p[post.OPTION] = version
    raw = directory/'raw'
    path = raw/'public_execution.json'
    data = json.loads(path.read_bytes())
    if reason == 'failed':
        result['public_execution_receipt']['execution_status'] = 'EXECUTION_FAILED'
    elif reason == 'snapshot':
        result['public_execution_receipt']['snapshot_id'] = 'c'*64
    elif reason == 'digest':
        rec['public_log_page']['sha256'] = '0'*64
    elif reason == 'different_log':
        rec['automatic_public_output'] += '\n'
    elif reason == 'secret':
        data['private_materials_loaded'] = True
    elif reason == 'wrong_case':
        data['case_id'] += '9'
    elif reason == 'timeout':
        data['scenarios'][0]['timed_out'] = True
    elif reason == 'truncated':
        data['scenarios'][1]['output_limited'] = True
    elif reason == 'mixed':
        data['scenarios'][1]['exit_code'] = 1
    elif reason == 'omitted':
        (raw/'control.stdout').unlink()
    elif reason == 'link':
        (raw/'control.stdout').rename(raw/'file')
        (raw/'control.stdout').symlink_to(raw/'file')
    elif reason == 'warnings':
        put(raw/'control.stderr', b'keep this warning')
    elif reason == 'extra':
        put(raw/'unknown.stdout', b'')
    elif reason == 'values':
        put(root/'task/t.yaml', {'changed': True})
    elif reason == 'profile':
        p['shared_public']['environment_sha256'] = '0'*64
    elif reason == 'unexpected':
        data['scenarios'].reverse()
    if reason == 'broken':
        put(path, b'{')
    else:
        put(path, data)
    original = deepcopy(result)
    assert helm_inspection.project(rec, result, p, root, directory) == original
    assert rec.get('helm_view') != 'TWO_RENDERS'


@pytest.mark.parametrize('payload', [
    'kind: Pod\nkind: Job', 'x: &x 3\ny: *x', 'not a resource', '---', 'kind: Secret',
    'foo: !!python/object/apply:os.system ["echo"]', '['*55 + ']'*55,
    'bad:\n' + '  k: true\n' * 40001, '{}\n---\n' * 129,
    'key: ' + 'a'*(1024*1024), '---\n'.join([json.dumps(render('a', True, []))+'\n'] * 2),
    json.dumps(render('a', True, ['--v=3'] * 1000)), json.dumps(render('a', True, '--v=3')),
])
def test_ambiguous_oversize_or_uncovered_streams_are_not_interpreted(tmp_path, payload):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path, trigger_log=payload)
    assert helm_inspection.project(rec, result, p, root, directory) is result
    assert rec['helm_view'] == 'ORIGINAL_LOG'


@pytest.mark.parametrize('version', [POLICY, INPUT_POLICY, LOG_POLICY, RECHECK_POLICY])
def test_short_complete_log_needs_no_new_view(tmp_path, version):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path, control_log='short')
    p[post.OPTION] = version
    assert 'public_log_page' not in rec
    assert helm_inspection.project(rec, result, p, root, directory) is result


def test_execution_is_not_success_and_later_edit_invalidates_feedback(tmp_path):
    from types import SimpleNamespace
    p = profile()
    f = public_feedback.Feedback(p, None, None, tmp_path, SimpleNamespace(profile={'budget': {'calls': 24}}, n_calls=5))
    rec = {'sequence': 2, 'literal': {'candidate_snapshot': 'a', 'before_snapshot': 'b', 'edits_applied': True}}
    result = {'automatic_public_feedback': {'public_execution_receipt': {
        'execution_status': 'EXECUTION_PASS', 'snapshot_id': 'a'}}}
    f.observe(rec, result, 'source')
    assert rec['public_feedback']['note']['status'] == 'EXECUTED_ONLY'
    assert rec['public_feedback']['note']['failed_fields_by_mode'] is None
    assert 'Rendering alone' in result['public_feedback_note']['next']
    later = {'sequence': 3, 'literal': {'candidate_snapshot': 'c', 'before_snapshot': 'a', 'edits_applied': True}}
    f.observe(later, {}, 'source2')
    assert later['public_feedback']['note']['status'] == 'NOT_CHECKED'
    assert later['public_feedback']['note']['prior_check_stale'] is True
    assert 'standalone ce-public' in later['public_feedback']['note']['next']


@pytest.mark.parametrize('version', [None, POLICY, INPUT_POLICY, LOG_POLICY, RECHECK_POLICY])
def test_full_literal_controller_and_score_closure(tmp_path, monkeypatch, version):
    import shutil
    import time
    from types import SimpleNamespace
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.harness import ordinary_batch
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.graph_repair.harness.common_runtime import CommonEnvironment, public_execution_template
    from contractedge.graph_repair.harness.post_edit_public import PostEditPublic, START
    from contractedge.source.snapshot import compute_snapshot

    _, _, _, p, root, directory = example(tmp_path)
    eligible = version is not None
    expected = int(eligible)
    if not eligible:
        del p[post.OPTION], p[post.MARKER]
    elif version != POLICY:
        p[post.OPTION] = version
        set_inputs(p, root, {}, {'serviceAccount': {'automount': False}})
        (root / 'trigger-values.yaml').write_bytes((root / 'task/t.yaml').read_bytes())
    p.update(budget={'calls': 24}, model={'request_seconds': 120},
             resources={'memory_bytes': 1 << 30, 'cpus': 1, 'pids': 128})
    p['tools']['shell_seconds'] = 120
    source = tmp_path/'src'
    source.mkdir()
    (source/'code.txt').write_text('before\n')
    previews = []
    model = SimpleNamespace(profile=p, n_calls=4, get_template_vars=lambda: {}, admit_preview=previews.append)
    calls = []

    def runner(workspace, output):
        calls.append(output)
        put(output/START, {'pid': 1})
        shutil.copytree(directory/'raw', output/'raw')
        receipt = {'schema_version': 'ce.public_observation.v1', 'case_id': CID,
                   'status': 'EXECUTION_PASS', 'process_status': 'EXECUTION_PASS',
                   'snapshot_id': compute_snapshot(source).snapshot_id, 'source_unchanged_by_public_build': True,
                   'hidden_semantic_evaluation': 'NOT_RUN', 'launcher': {'returncode': 0, 'timed_out': False},
                   'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'}}
        put(output/'observation.json', receipt)
        return receipt

    def observe(*args):
        checks.previous_source = source_tree_sha(source)
        return json.dumps({'status': 'ABSTAINED'}), True

    checks = SimpleNamespace(previous_source=source_tree_sha(source), observe=observe)
    deadline = time.monotonic()+3000
    env = CommonEnvironment(image='fixture', source=source, inputs=root,
                            runner=SimpleNamespace(observe=runner, public_root=root),
                            workspace=None, out=tmp_path, shell_env={}, profile=p, action_deadline=deadline,
                            final_deadline=deadline, candidate_checks=checks, source_writable=False,
                            literal_policy={'allowed_paths': ['code.txt'], 'forbidden_paths': []})
    env.accepting = True
    env.container_id = 'fixture'
    monkeypatch.setattr(env, 'docker', lambda *args, **kw: None)
    env.public_feedback = public_feedback.Feedback(p, {}, '', tmp_path, model)
    template = public_execution_template('{{ output.output }}'+public_feedback.NOTE_TEMPLATE, p)
    agent = ContractGraphAgent(model, env, ce_state=tmp_path, ce_variant=SimpleNamespace(any_mechanism=False),
                               action_observation_template=template)
    if eligible:
        env.post_edit_public = PostEditPublic(env, model, p, lambda: {}, agent.quote_automatic_public)

    def edit(old, new):
        body = {'edits': [{'path': 'code.txt', 'change_id': 'q', 'operation': 'MODIFY',
                           'old_text': old, 'new_text': new}]}
        return agent.get_observation({'content': '```bash\nce-edit '+json.dumps(body)+'\n```'})

    first = edit('before', 'after')
    assert len(calls) == len(previews) == expected
    if eligible:
        assert first['public_feedback_note']['status'] == 'EXECUTED_ONLY'
        visible = agent.messages[-1]['content']
        assert 'Controller-initiated public Helm render' in visible
        assert ('serviceAccount.automount=false' in visible) == (version != POLICY)
        assert ('/inputs/trigger-values.yaml' in visible) == (version != POLICY)
        assert 'Helm output' in visible and 'pod.automountServiceAccountToken=false' in visible
        assert first['public_feedback_note']['snapshot'] in visible and 'NOT_RUN' in visible
        assert len(json.dumps(agent.messages)) < len(json.dumps(previews[0]))
    else:
        assert 'automatic_public_feedback' not in first
        assert first['public_feedback_note']['status'] == 'NOT_CHECKED'
    model.n_calls += 1
    second = edit('after', 'corrected')
    assert second['public_feedback_note']['prior_check_stale'] is eligible
    assert 'automatic_public_feedback' not in second and len(calls) == expected
    # The new action checks the second edit. It gets one independent raw log,
    # consumes no extra automatic start, and must remain readable by page.
    if eligible:
        model.n_calls += 1
        explicit = agent.get_observation({'content': '```bash\nce-public\n```'})
        assert len(calls) == expected+1
        assert explicit['public_feedback_note']['status'] == 'EXECUTED_ONLY'
        assert explicit['public_execution_receipt']['snapshot_id'] == second['public_feedback_note']['snapshot']
        assert first['public_feedback_note']['snapshot'] != second['public_feedback_note']['snapshot']
        rows = [json.loads(l) for l in (tmp_path/'tools.jsonl').read_text().splitlines()]
        row = rows[-1]
        assert row['command'].strip() == 'ce-public'
        assert 'automatic_public_output' not in row
        assert explicit['output'] == row['public_log_view'] == row['model_output']
        assert row['public_log_view'] in agent.messages[-1]['content']
        key = row['public_log_page']['key']
        page = env.window.read(f'ce-page {key} 0', checks.previous_source)
        assert page['output'].startswith('[Public log bytes') and page['returncode'] == 0
        if version == RECHECK_POLICY:
            assert row['helm_view'] == 'TWO_RENDERS'
            assert 'serviceAccount.automount=false' in explicit['output']
            assert f'ce-page {key} 0' in explicit['output']
            assert page['output'] != explicit['output']
        else:
            assert explicit['output'] == page['output'] and 'helm_view' not in row
    if eligible:
        put(tmp_path/'identity.json', {'profile': p})
        put(tmp_path/'fusion_m5_abstention.json', {'status': 'ABSTAINED', 'execution': 'NOT_RUN',
                                                    'reason': 'NO_REGISTERED_PUBLIC_SCENARIO'})
        slot = {'arm': 'RESEARCH', 'id': CID, post.MARKER: post.RESEARCH_OPT_IN}
        ordinary_batch.require_auto_public_closure(tmp_path, slot)
        put(calls[0]/START, {'pid': 2})
        with pytest.raises(ValueError):
            ordinary_batch.require_auto_public_closure(tmp_path, slot)


def set_inputs(p, root, control, trigger):
    """Bind test inputs exactly like the public manifest. Neither side is a grading oracle."""
    folder = root / 'task'
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    for name, data in [('c.yaml', control), ('t.yaml', trigger)]:
        manifest['file_sha256'][name] = put(folder / name, data)
    digest = put(folder / 'manifest.json', manifest)
    p['case']['task_manifest_sha256'] = digest
    row = json.loads((root / 'manifest.jsonl').read_bytes())
    put(root / 'manifest.jsonl', {**row, 'task_manifest_sha256': digest})


@pytest.mark.parametrize('policy', [INPUT_POLICY, LOG_POLICY, RECHECK_POLICY])
def test_input_version_requires_bound_research_route(policy):
    data = selection()
    data[research_selection.FIELD][CID] = {post.OPTION: policy}
    assert research_selection.validate(data) == data[research_selection.FIELD]
    p = {**profile(), post.OPTION: policy}
    post.verify_profile(p, 'RESEARCH')
    for arm in ('ORDINARY', 'CONTROL', 'TREATMENT'):
        with pytest.raises(ValueError):
            post.verify_profile(p, arm)
    for options in ({post.OPTION: policy, post.LOCATOR_FIELD: post.LOCATOR_VERSION},
                    {post.OPTION: policy + 'x'}):
        with pytest.raises(ValueError):
            research_selection.validate(dict(data, research_case_options={CID: options}))
    with pytest.raises(ValueError):
        research_selection.validate(dict(data, mode='pairs'))
    with pytest.raises(ValueError):
        post.verify_profile({**p, post.MARKER: post.LOCATOR_PAIR}, 'RESEARCH')


@pytest.mark.parametrize('mode', ['control', 'nontrigger-control'])
def test_equal_outputs_can_both_differ_from_their_input(tmp_path, mode):
    from contractedge.graph_repair.harness import helm_inspection
    account = {'apiVersion': 'v1', 'kind': 'ServiceAccount',
               'metadata': {'name': 'not-for-display'}, 'automountServiceAccountToken': True}
    trigger = json.dumps(account) + '\n---\n' + json.dumps(render('demo', True, []))
    _, rec, result, p, root, directory = example(tmp_path, control=mode, trigger_log=trigger)
    control = {'serviceAccount': {'create': False, 'automount': True}}
    changed = {'serviceAccount': {'create': True, 'automount': False,
                                  'name': 'not-for-display', 'extra': 'untrusted_text'},
               'config': {'sessionSecret': 'no-print', 'automount': True}}
    set_inputs(p, root, control, changed)
    baseline = deepcopy(rec)
    original = helm_inspection.project(baseline, result, p, root, directory)
    assert 'serviceAccount.automount=' not in original['output']
    p[post.OPTION] = INPUT_POLICY
    new = helm_inspection.project(rec, result, p, root, directory)
    assert new['public_execution_receipt'] == original['public_execution_receipt']
    assert rec['automatic_public_output'] == baseline['automatic_public_output']
    assert rec['public_log_page'] == baseline['public_log_page']
    first, second = new['output'].split('\ntrigger (')
    assert 'serviceAccount.create=false' in first and 'serviceAccount.automount=true' in first
    assert 'serviceAccount.create=true' in second and 'serviceAccount.automount=false' in second
    assert second.count('automountServiceAccountToken=true') == 2
    assert all(v not in new['output'] for v in ('not-for-display', 'untrusted_text', 'no-print',
                                                'sessionSecret', 'PASS', 'FAIL'))
    assert investigation.wire_bytes(new['output']) <= investigation.PUBLIC_WIRE_BYTES
    assert rec['helm_view'] == 'TWO_RENDERS'
    assert rec['public_log_view'] == new['output']


@pytest.mark.parametrize('supplied,expected', [(False, 'false'), (True, 'true'), ('false', 'set'),
                                               (None, 'null'), (0, 'set'), ({}, 'empty')])
def test_account_input_not_coerced_or_sourced_from_nested_lookalike(tmp_path, supplied, expected):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    p[post.OPTION] = INPUT_POLICY
    set_inputs(p, root, {}, {'serviceAccount': {'automount': supplied},
                             'other': {'serviceAccount': {'automount': 'private-name'}}})
    view = helm_inspection.project(rec, result, p, root, directory)['output']
    before, after = view.split('\ntrigger (')
    assert 'serviceAccount.automount=' not in before
    assert ('serviceAccount.automount=' + expected) in after
    assert 'private-name' not in view and after.count('serviceAccount.automount=') == 1


def test_input_fragments_never_displace_output_or_raw_pages(tmp_path, monkeypatch):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    set_inputs(p, root, {}, {'serviceAccount': {'automount': False}})
    prev = helm_inspection.project(deepcopy(rec), result, p, root, directory)
    p[post.OPTION] = INPUT_POLICY
    monkeypatch.setattr(investigation, 'PUBLIC_WIRE_BYTES', investigation.wire_bytes(prev['output']))
    assert helm_inspection.project(rec, result, p, root, directory) == prev
    assert rec['helm_view'] == 'TWO_RENDERS'
    assert 'ce-page' in rec['public_log_view']


def test_changed_public_parameters_cannot_be_mixed_with_render_output(tmp_path):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    p[post.OPTION] = INPUT_POLICY
    set_inputs(p, root, {}, {'serviceAccount': {'automount': True}})
    put(root / 'task/t.yaml', {'serviceAccount': {'automount': False}})
    assert helm_inspection.project(rec, result, p, root, directory) == result
    assert rec['helm_view'] == 'ORIGINAL_LOG'


def test_public_annotation_location_without_names_or_values(tmp_path):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    p[post.OPTION] = INPUT_POLICY
    set_inputs(p, root, {}, {'deployment': {'annotations': {'untrusted-key': 'untrusted-value'}}})
    view = helm_inspection.project(rec, result, p, root, directory)['output']
    first, second = view.split('\ntrigger (')
    assert 'deployment.annotations=' not in first and 'deployment.annotations=set' in second
    assert 'metadata.annotations=absent' in second and 'untrusted-' not in view


@pytest.mark.parametrize('option,create,name,observed,other,expected', [
    ('automount', True, 'unlikely_name', True, {}, 2),
    ('automountServiceAccountToken', True, 'unlikely_name', True, {}, 2),
    ('automount', True, 'different', True, {}, 0),
    ('automount', False, 'unlikely_name', True, {}, 0),
    ('automount', True, 'unlikely_name', False, {}, 0),
    ('automount', True, 'unlikely_name', 'true', {}, 0),
    ('automount', True, 'unlikely_name', True, {'automountServiceAccountToken': True}, 0),
    ('automount', True, 'unlikely_name', True, {'automount': 'false'}, 0),
])
def test_token_difference_is_a_typed_same_name_comparison(tmp_path, option, create, name, observed, other, expected):
    from contractedge.graph_repair.harness import helm_inspection
    account = {'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': 'unlikely_name'},
               'automountServiceAccountToken': observed}
    rendered = json.dumps(account) + '\n---\n' + json.dumps(render('pod', observed, []))
    _, rec, result, p, root, directory = example(tmp_path, trigger_log=rendered)
    p[post.OPTION] = INPUT_POLICY
    set_inputs(p, root, {}, {'serviceAccount': {'create': create, 'name': name, option: False, **other}})
    view = helm_inspection.project(rec, result, p, root, directory)['output']
    assert view.count('token_flag_differs') == expected
    assert 'unlikely_name' not in view and 'FAIL' not in view and 'PASS' not in view


@pytest.mark.parametrize('mount', ['same', 'wrong', 'absent', 'symlink'])
def test_show_only_available_inputs_with_verified_bytes(tmp_path, mount):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    p[post.OPTION] = INPUT_POLICY
    set_inputs(p, root, {}, {'logging': {'component': 'never-project-me'}})
    mounted = tmp_path / 'mounted'
    mounted.mkdir()
    dst = mounted / 'trigger-values.yaml'
    if mount == 'symlink':
        dst.symlink_to(root / 'task/t.yaml')
    elif mount == 'wrong':
        dst.write_bytes(b'{}')
    elif mount == 'same':
        dst.write_bytes((root / 'task/t.yaml').read_bytes())
    view = helm_inspection.project(rec, result, p, root, directory, inputs=mounted)['output']
    assert ('/inputs/trigger-values.yaml' in view) == (mount == 'same')
    assert '/inputs/control-values.yaml' not in view
    assert 'never-project-me' not in view and str(tmp_path) not in view


def test_standard_scheduling_render_is_byte_stable(tmp_path):
    from contractedge.graph_repair.harness import helm_inspection
    _, rec, result, p, root, directory = example(tmp_path)
    set_inputs(p, root, {'nodeSelector': {}}, {'nodeSelector': {'zone': 'hidden'}})
    prior = deepcopy(rec)
    original = helm_inspection.project(prior, result, p, root, directory)
    assert prior['helm_view'] == 'TWO_RENDERS'
    p[post.OPTION] = INPUT_POLICY
    reply = helm_inspection.project(rec, result, p, root, directory)
    assert reply == original and rec == prior
    p[post.OPTION] = LOG_POLICY
    assert helm_inspection.project(rec, result, p, root, directory) == original and rec == prior


def _logs_example(folder, level, *, time_encoding='iso8601', arguments=None, requested=None,
                  name='release-worker', additional=0):
    from contractedge.graph_repair.harness import helm_inspection as hi
    desired = {'logging': {'worker': {'level': 'debug', 'format': 'json', 'timeEncoding': 'iso8601'},
                           'agents': {'sideCar': {'level': 4}}}} if requested is None else requested
    base = render('test', True, ['--v=10'])
    observed = render('test', True, [
        '--zap-log-level=' + level, '--zap-encoder=json', '--zap-time-encoding=' + time_encoding
    ] if arguments is None else arguments)
    for item in (base, observed):
        pod = item['spec']['template']['spec']
        pod['containers'][0]['name'] = name
        for index in range(additional):
            pod['containers'].append({'name': 'worker-' + str(index), 'args': ['--zap-log-level=info'] * 12})
        pod['containers'].append({'name': 'private-side-car', 'args': ['--v=4']})
    control = '# ' + 'x' * 5600 + '\n' + json.dumps(base)
    _, rec, result, p, root, directory = example(folder, control_log=control, trigger_log=json.dumps(observed))
    set_inputs(p, root, {}, desired)
    versions = []
    for v in [INPUT_POLICY, LOG_POLICY]:
        r = deepcopy(rec)
        reply = hi.project(r, result, {**p, post.OPTION: v}, root, directory)
        assert reply['public_execution_receipt'] == result['public_execution_receipt']
        assert r['public_log_page'] == rec['public_log_page'] and r['helm_view'] == 'TWO_RENDERS'
        assert investigation.wire_bytes(reply['output']) <= investigation.PUBLIC_WIRE_BYTES
        versions.append(reply['output'].replace(r['public_log_page']['key'], 'PAGE_KEY'))
    return versions


def test_distinguish_same_count_and_length_without_exposing_names(tmp_path):
    old_a, a = _logs_example(tmp_path/'a', 'debug')
    old_b, b = _logs_example(tmp_path/'b', 'error')
    assert old_a == old_b and 'debug' not in old_a
    assert a != b and '--zap-log-level=debug' in a and '--zap-log-level=error' in b
    for view in [a, b]:
        for token in ('--zap-* count=3', 'L1 level=debug format=json timeEncoding=iso8601', 'L2 level=4',
                      'container[0] name-suffix=L1', 'container[1] name-suffix=L2', '--v=10', '--v=4',
                      'ce-page PAGE_KEY', '--zap-time-encoding=iso8601', 'No behavior verdict'):
            assert token in view
        assert all(word not in view for word in ('private', 'worker', 'agents', 'sideCar', 'PASS', 'MISMATCH'))


@pytest.mark.parametrize('entry', ['--zap-output=do-not-print', '--zap-log-level=debug;do-not-print',
                                   '--zap-encoder=json\ndo-not-print', '--zap-log-level=do-not-print'])
def test_input_and_argv_text_never_echo_arbitrary_fields(tmp_path, entry):
    requested = {'logging': {'private': {'level': 'do-not-print', 'format': 'debug\nfake', 'timeEncoding': False}}}
    prior, view = _logs_example(tmp_path, '', arguments=[entry, 'do-not-print'], requested=requested)
    assert 'do-not-print' not in view and 'private' not in view
    assert 'fake' not in view and 'debug' not in view and 'False' not in view
    assert '--zap-* count=1' in view
    assert 'L1 level=other format=other timeEncoding=other' in view
    assert 'name-suffix=L1' not in view


@pytest.mark.parametrize('requested', [
    {'logging': {'enabled': True}}, {'logging': {}}, {'logging': [{'level': 'debug'}]},
    {'logging': {str(i): {'level': 'debug'} for i in range(12)}},
    {'meta': {'logging': {'level': 'debug'}}},
])
def test_no_actionable_log_input_reuses_prior_feedback(tmp_path, requested):
    prior, current = _logs_example(tmp_path, 'debug', requested=requested)
    assert prior == current


def test_ambiguous_names_and_repeated_flags_remain_observations(tmp_path):
    requested = {'logging': {'worker': {'level': 'info'}, 'other': {'worker': {'level': 'error'}}}}
    _, text = _logs_example(tmp_path, '', arguments=['--zap-log-level=debug', '--zap-log-level=error'],
                            requested=requested)
    assert 'name-suffix=L' not in text
    assert '--zap-log-level=debug --zap-log-level=error' in text
    assert 'L1 level=info' in text and 'L2 level=error' in text
    assert 'PASS' not in text


def test_budget_discards_log_details_without_displacing_original_summary(tmp_path):
    previous, extra = _logs_example(tmp_path/'a', 'debug')
    assert len(extra) > len(previous)
    # Twelve flags in each of ten additional rows alone take over 2,500
    # bytes. Ordinary paged output and both previous sections still fit.
    old, current = _logs_example(tmp_path/'b', 'debug', additional=5)
    assert old == current and current.count('--zap-* count=12') == 10
    assert 'ce-page PAGE_KEY' in current and 'logging=set' in current


def test_omitted_and_unknown_inputs_are_distinct(tmp_path):
    _, view = _logs_example(tmp_path, 'debug', requested={'logging': {'worker': {'level': 0, 'format': ''}}})
    assert 'L1 level=0 format=other' in view
    assert view.count('logging=absent') == 1
    assert 'name-suffix=L1' in view


def test_unique_log_keys_and_container_boundaries(tmp_path):
    _, text = _logs_example(tmp_path, 'debug', name='release-notworker')
    assert 'name-suffix=L1' not in text and 'name-suffix=L2' in text


def explicit_render(tmp_path):
    import time
    from types import SimpleNamespace
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.graph_repair.harness.post_edit_public import PostEditPublic, START
    from contractedge.source.snapshot import compute_snapshot

    # A correct render exit can coexist with two incorrect token settings.
    account = {'apiVersion': 'v1', 'kind': 'ServiceAccount',
               'metadata': {'name': 'unlikely_name'}, 'automountServiceAccountToken': True}
    trigger = json.dumps(account) + '\n---\n' + json.dumps(render('demo', True, []))
    trigger += '\n# ' + 'x' * 500  # Put both fields outside the first page and tail.
    _, raw, _, p, root, directory = example(tmp_path, control='nontrigger-control', trigger_log=trigger)
    p[post.OPTION] = RECHECK_POLICY
    p['budget'] = {'calls': 24}
    set_inputs(p, root, {'serviceAccount': {'create': False}},
               {'serviceAccount': {'name': 'unlikely_name', 'create': True, 'automount': False}})
    src = tmp_path/'src'
    src.mkdir()
    (src/'x').write_text('revised')
    snap = compute_snapshot(src).snapshot_id
    current = source_tree_sha(src)
    model = SimpleNamespace(profile=p, n_calls=5)
    exp = PostEditPublic(SimpleNamespace(out=tmp_path, tool_count=2), model, p, None, None)
    put(directory / START, {'pid': 1})
    path = directory/'observation.json'
    put(path, {'schema_version': 'ce.public_observation.v1', 'case_id': CID,
               'status': 'EXECUTION_PASS', 'process_status': 'EXECUTION_PASS',
               'snapshot_id': snap, 'source_unchanged_by_public_build': True,
               'hidden_semantic_evaluation': 'NOT_RUN', 'launcher': {'returncode': 0, 'timed_out': False},
               'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'}})
    item = {'output': raw['automatic_public_output'], 'returncode': 0,
            'public_execution_receipt': {'snapshot_id': snap, 'execution_status': 'EXECUTION_PASS',
                                         'process_status': 'EXECUTION_PASS',
                                         'independent_semantic_evaluation': 'NOT_RUN'}}
    exp.record_explicit(directory, item, started=time.monotonic())
    record = {'command': 'ce-public', 'sequence': 2, 'public_observation': str(path), **deepcopy(item)}
    public_feedback.Feedback(p, {}, '', tmp_path, model).observe(record, item, current)
    win = investigation.Window(tmp_path/'journal', adaptive=True)
    result = win.public(record, current, item, automatic=False)
    return p, root, directory, src, current, record, result, win


def test_explicit_recheck_keeps_both_modes_and_the_original_bytes(tmp_path):
    from contractedge.graph_repair.harness import helm_inspection
    p, root, directory, src, current, record, result, win = explicit_render(tmp_path)
    raw, original = record['output'], deepcopy(result)
    assert 'automountServiceAccountToken' not in original['output']
    out = helm_inspection.project_recheck(record, result, p, root, directory, source=current, source_root=src)
    assert original == result and out == {**original, 'output': record['model_output']}
    assert record['output'] == raw and record['public_log_view'] == out['output']
    assert out['public_feedback_note']['status'] == 'EXECUTED_ONLY'
    assert out['output'].count('token_flag_differs_from_same_named_input') == 2
    assert 'serviceAccount.automount=false' in out['output'] and 'nontrigger-control' in out['output']
    assert 'unlikely_name' not in out['output']
    assert investigation.wire_bytes(out['output']) <= investigation.PUBLIC_WIRE_BYTES
    win.journal.write_text(json.dumps(record) + '\n')
    key = record['public_log_page']['key']
    assert win.read(f'ce-page {key} 0', current)['output'] == original['output']
    assert win.read(f'ce-page {key} 0', 'edited')['output'] == 'STALE_PAGE_REPEAT_ON_CURRENT_CANDIDATE'


@pytest.mark.parametrize('problem', [
    'missing-start', 'changed-binding', 'raw', 'stream', 'stderr', 'stale', 'wrong-source',
    'wrong-record', 'wrong-path', 'wrong-note', 'wrong-method', 'failed', 'wrong-page',
    'wrong-command', 'short', 'changed-task', 'old-policy', 'legacy-arm', 'observation',
])
def test_explicit_recheck_keeps_original_page_on_incomplete_evidence(tmp_path, problem):
    from contractedge.graph_repair.harness import helm_inspection
    from contractedge.graph_repair.harness.post_edit_public import START
    p, root, directory, src, current, record, result, _ = explicit_render(tmp_path)
    if problem == 'missing-start':
        (directory/START).unlink()
    elif problem == 'changed-binding':
        put(directory/'explicit-complete.json', {})
    elif problem == 'raw':
        record['output'] += 'extra'
    elif problem == 'stream':
        (directory/'raw/trigger.stdout').write_text('changed')
    elif problem == 'stderr':
        (directory/'raw/trigger.stderr').write_text('warning')
    elif problem == 'stale':
        (src/'x').write_text('changed')
    elif problem == 'wrong-source':
        current = 'other'
    elif problem == 'wrong-record':
        record['public_execution_receipt']['snapshot_id'] = 'f'*64
    elif problem == 'wrong-path':
        record['public_observation'] = 'different'
    elif problem == 'wrong-note':
        record['public_feedback']['note']['action'] = 1
    elif problem == 'wrong-method':
        p['budget']['calls'] += 1
    elif problem == 'failed':
        result['public_execution_receipt']['execution_status'] = 'EXECUTION_FAILED'
    elif problem == 'wrong-page':
        record['public_log_page']['sha256'] = 'f'*64
    elif problem == 'wrong-command':
        record['command'] += ' extra'
    elif problem == 'short':
        del record['public_log_page']
    elif problem == 'changed-task':
        (root/'task/t.yaml').write_text('{}')
    elif problem == 'old-policy':
        p[post.OPTION] = LOG_POLICY
    elif problem == 'legacy-arm':
        p['fusion_pair']['arm'] = 'BASELINE'
    elif problem == 'observation':
        put(directory/'observation.json', {})
    else:
        pytest.fail(problem)
    original = deepcopy((record, result))
    out = helm_inspection.project_recheck(record, result, p, root, directory, source=current, source_root=src)
    assert out is result and (record, result) == original
