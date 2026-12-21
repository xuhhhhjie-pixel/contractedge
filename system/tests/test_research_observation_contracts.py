"""Tests use only synthetic observations and the declared public inputs."""
from base64 import b64encode
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import public_feedback as fb


def test_v3_only_expands_public_contracts():
    assert len(fb.rules(fb.VERSION)) == 3
    assert len(fb.rules(fb.EXTENDED)) == 7
    assert len(fb.rules(fb.FOCUSED)) == 19
    assert len({r.operation for r in fb.rules(fb.FOCUSED).values()}) == 19


def test_same_command_exit_different_observation(tmp_path):
    case = 'RW-PROMETHEUS-17807'
    matrix = {'observations': [
        {'name': 'keep-drop', 'error': '', 'stored': [{'labels': {'__name__': 'debug_metric_total'}, 'value': 234}]},
        {'name': 'nonmatching-drop', 'error': '', 'stored': [{'labels': {'__name__': 'control_metric'}, 'value': 1}]},
    ]}
    path = public(tmp_path, case, matrix)
    issues = fb.evaluate(case, tmp_path, 'current')
    assert issues == {'keep-drop': ['stored_samples'], 'nonmatching-drop': []}
    matrix['observations'][0]['stored'] = [{'labels': {'__name__': 'request_total'}, 'value': 123}]
    path.write_text(json.dumps(matrix))
    assert not any(fb.evaluate(case, tmp_path, 'current').values())
    assert fb.evaluate(case, tmp_path, 'stale') is None
    for broken in [matrix['observations'][:1], matrix['observations']*2, [], None]:
        path.write_text(json.dumps({'observations': broken}))
        assert fb.evaluate(case, tmp_path, 'current') is None
    for number in ['1e500', 'NaN', 'Infinity']:
        path.write_text(json.dumps(matrix)[:-1] + ', "probe":' + number + '}')
        assert fb.evaluate(case, tmp_path, 'current') is None


def public(root, case, matrix):
    directory = root/'raw'
    directory.mkdir(parents=True, exist_ok=True)
    meta = dict(case_id=case, status='EXECUTION_PASS', hidden_semantic_evaluation='NOT_RUN')
    obs = dict(meta, schema_version='ce.public_observation.v1', snapshot_id='current',
               process_status='EXECUTION_PASS', source_unchanged_by_public_build=True,
               launcher=dict(returncode=0, timed_out=False), runtime_cleanup=dict(status='OWNED_CONTAINERS_CLOSED'))
    (root/'observation.json').write_text(json.dumps(obs))
    name = fb.rules(fb.FOCUSED)[case].scenario
    scenario = dict(scenario=name, exit_code=0, timed_out=False, output_limited=False)
    (directory/'public_execution.json').write_text(json.dumps(
        dict(meta, private_materials_loaded=False, scenarios=[scenario])))
    path = directory/(name + '.stdout')
    path.write_text(json.dumps(matrix))
    return path


def encoded(text):
    return b64encode(text.encode()).decode()


def obj(kind, name, **kwargs):
    return {'apiVersion': 'v1', 'kind': kind, 'metadata': {'name': name}, **kwargs}


def _observation(op, mode):
    # The second value contradicts one public requirement in an otherwise
    # successful execution. Every mode must detect its own regression.
    good = {'name': mode, 'error': ''}
    if op == 'merge':
        values = {'existing': 'retained', **({'shared': 'new'} if mode == 'override' else {'generated': 'live'})}
        if mode == 'control_configmap':
            doc = obj('ConfigMap', 'settings', data=values)
        else:
            doc = obj('Secret', 'credentials', data={k: encoded(v) for k, v in values.items()})
        good['manifest'] = json.dumps(doc)
        doc['data'].pop('existing')
        return good, {**good, 'manifest': json.dumps(doc)}
    if op == 'empty_fields':
        crd = obj('CustomResourceDefinition', 'certificates.example.io',
                  apiVersion='apiextensions.k8s.io/v1',
                  spec={'versions': [{'name': 'v1', 'subresources': {'status': {}}}]})
        pod = obj('Pod', 'app', spec={'containers': [{'name': 'app', 'args': []}],
                                      'volumes': [{'name': 'work', 'emptyDir': {}}]})
        control = obj('ConfigMap', 'control', data={'key': 'value'})
        good['resources'] = [crd, pod] if mode == 'trigger' else [control]
        bad = deepcopy(good)
        if mode == 'trigger':
            del bad['resources'][1]['spec']['volumes'][0]['emptyDir']
        else:
            bad['resources'][0]['metadata']['creationTimestamp'] = None
        return good, bad
    if op == 'null_override':
        config = obj('ConfigMap', 'contractedge-null-values', data={'beta': 'beta-default'})
        config['metadata']['namespace'] = 'default'
        if mode == 'nontrigger':
            config['data']['alpha'] = 'alpha-default'
        def row(doc):
            return dict(good, objects={'x': deepcopy(doc)}, rendered={'x': json.dumps(doc)})
        valid = row(config)
        config['data']['alpha'] = None
        return valid, row(config)
    if op == 'dialect':
        def config(value):
            data = {'flink-conf.yaml': 'pipeline.jars: '+value}
            return dict(name=mode, configmap=obj('ConfigMap', 'env', data=data))
        return config('local:///opt/flink/job.jar'), config('[local:///opt/flink/job.jar]')
    if op == 'patch':
        deployment = obj('Deployment', 'skaffold-kustomize', apiVersion='apps/v1')
        deployment['metadata']['labels'] = {'app': 'skaffold-kustomize' if mode == 'inline-no-set' else '111a'}
        if mode != 'no-patch-set':
            deployment['metadata']['annotations'] = {'example.com': 'dummy'}
        good = dict(name=mode, exit_code=0, stdout_b64=encoded(json.dumps(deployment)))
        del deployment['metadata']['labels']
        return good, dict(good, stdout_b64=encoded(json.dumps(deployment)))
    if op == 'post_render':
        value = ('registry.test/edge:local' if mode == 'no-build-control'
                 else 'registry.test/edge@sha256:' + '0123456789abcdef'*4)
        def rendered(image):
            docs = [obj('ConfigMap', 'edge-render-proof', data={'message': 'contract-edge'}),
                    obj('Deployment', 'edge', apiVersion='apps/v1',
                        spec={'template': {'spec': {'containers': [{'name': 'edge', 'image': image}]}}})]
            return dict(name=mode, exit_code=0, rendered_b64=encoded('\n---\n'.join(map(json.dumps, docs))))
        return rendered(value), rendered('wrong')
    if op == 'samples':
        name, val = ('request_total', 123) if mode == 'keep-drop' else ('control_metric', 1)
        good['stored'] = [{'labels': {'__name__': name}, 'value': val}]
        return good, dict(good, stored=[])
    if op == 'reload':
        metric = {'__name__': 'contractedge_reload_value'}
        expected = '2' if mode == 'absolute-rule-update' else '1'
        def query(v):
            data = dict(resultType='vector', result=[dict(metric=metric, value=[0, v])])
            return dict(good, ready_status=200, query_status=200, query=dict(status='success', data=data))
        return query(expected), query('9')
    if op == 'headers':
        fields = {} if mode == 'empty-allowlist' else {
            'Authorization': ['Bearer example'], 'X-Plugin-Id': ['grafana-assistant']}
        good.update(downstream_calls=1, request_method='GET', request_path='/api/traces',
                    query='id=example', headers=fields)
        return good, dict(good, headers={**fields, 'X-Drop-Me': ['bad']})
    if op == 'projection':
        good.update(projection_rotated=True, limits_content_changed=mode == 'trigger', limits_symlink_unchanged=True,
                    initial=[True, False, False], final=[True, mode == 'trigger', False])
        return good, dict(good, final=[True, mode != 'trigger', False])
    if op == 'capability':
        supported = mode == 'supported-extension'
        target = 'contractedge-network-id'
        create = dict(method='CreateNetwork')
        call = dict(method='ReplaceAllAttributesTags', resource_id=target, options={'tags': ['cluster-tag']})
        good.update(extension_supported=supported, requested_tags=None if mode == 'no-tags' else ['cluster-tag'],
                    network_status={'id': target}, calls=[create, call] if supported else [create])
        return good, dict(good, calls=[create] if supported else [create, call])
    assert op == 'definition'
    value = {'values': {'app': {'token': {'fn::secret': 'new-token'}}}}
    if mode == 'definition':
        value.update(imports=['base-env'])
        value['values']['app']['url'] = 'https://app.example.com'
        value['values'].update(
            pulumiConfig={'aws:region': 'us-west-2'}, environmentVariables={'AWS_REGION': '$'+'{aws.region}'},
            files={'KUBECONFIG': '$'+'{kubeconfig}'},
            aws={'login': {'fn::open::aws-login': {'oidc': {'roleArn': 'arn:aws:iam::123456789012:role/esc'}}}},
            db={'password': {'fn::secret': {'ciphertext': 'ZXNjeAAAAAE='}}})
    def update(doc):
        return dict(good, requests=[dict(method='PATCH', path='/environments/foo/default/bar', body=json.dumps(doc))])
    valid = update(value)
    value['values']['app']['unrelated'] = 'added'
    return valid, update(value)


def _envelope(op, cid, rows):
    envelope = {'observations': list(rows.values())}
    if op == 'merge':
        return dict(case_id=cid, schema='contractedge.production_generation_observation.v1', observations=rows)
    if op == 'dialect':
        return dict(exit_code=0, artifacts_b64=encoded(json.dumps(envelope)))
    if op == 'capability':
        envelope['schema'] = 'contractedge.neutron.optional-tag.raw.v1'
    return envelope


@pytest.mark.parametrize('cid', sorted(set(fb.rules(fb.FOCUSED)) - set(fb.rules(fb.EXTENDED))))
def test_public_matrix_traces_failures_to_exact_modes_without_value_leakage(tmp_path, cid):
    rule = fb.rules(fb.FOCUSED)[cid]
    text = rule.anchors[0]
    cite = dict(document='task', start_line=1, end_line=1, quote=text)
    profile = {fb.FIELD: fb.FOCUSED, 'case': dict(id=cid, task_manifest_sha256=rule.manifest),
               'shared_public': dict(kind='published-bridge', scenario=rule.scenario),
               'tools': dict(public_seconds=rule.seconds), 'public_execution_feedback': 'public-execution-receipt-v1',
               'round_unit': {'number': 1}, 'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': {'kind': 'literal'},
               'budget': {'calls': 24}}
    model = SimpleNamespace(n_calls=7, profile=profile)
    handoff = dict(clear_requirements=[dict(type='change', sources=[cite])])
    assert fb.Feedback(profile, {}, text, tmp_path, model).block_auto
    selected = fb.Feedback(profile, handoff, text, tmp_path, model)
    assert selected.selected
    p = deepcopy(profile)
    p['case']['task_manifest_sha256'] = 'f'*64
    with pytest.raises(ValueError):
        fb.validate(p)
    samples = {mode: _observation(rule.operation, mode) for mode in rule.modes}
    rows = {mode: pair[0] for mode, pair in samples.items()}
    root = tmp_path/'public-checks'/'1'
    raw = public(root, cid, _envelope(rule.operation, cid, rows))
    assert fb.evaluate(cid, root, 'current') == {mode: [] for mode in samples}
    for mode, pair in samples.items():
        raw.write_text(json.dumps(_envelope(rule.operation, cid, {**rows, mode: pair[1]})))
        evidence = fb.evaluate(cid, root, 'current')
        assert [name for name, errors in evidence.items() if errors] == [mode]
    record = dict(sequence=1)
    result = {'public_execution_receipt': {'snapshot_id': 'current', 'execution_status': 'EXECUTION_PASS'}}
    selected.observe(record, result, 'a'*64)
    assert result['public_feedback_note']['status'] == 'MISMATCH'
    raw.write_text(json.dumps(_envelope(rule.operation, cid, {})))
    assert fb.evaluate(cid, root, 'current') is None


def test_ambiguous_and_hostile_output_never_proves_a_match():
    from contractedge.graph_repair.harness import public_observations as obs
    for text in ['{"x":1,"x":2}', '{"number":1e500}', '{"n":NaN}']:
        with pytest.raises(ValueError):
            obs.load_json(text)
    with pytest.raises(ValueError):
        obs.observations('dialect', 'x', {'exit_code': False, 'artifacts_b64': encoded('{}')})
    with pytest.raises(ValueError):
        obs.observations('dialect', 'x', dict(exit_code=0, artifacts_b64='%%'))
    with pytest.raises(ValueError):
        obs.issues('merge', 'trigger', {'error': '', 'manifest': 'a: &a [*a]'})
    good, _ = _observation('headers', 'trigger')
    good['headers']['authorization'] = ['shadow']
    with pytest.raises(ValueError):
        obs.issues('headers', 'trigger', good)
    good, _ = _observation('projection', 'trigger')
    good['initial'][0] = 1
    with pytest.raises(ValueError):
        obs.issues('projection', 'trigger', good)
    good, _ = _observation('merge', 'override')
    doc = json.loads(good['manifest'])
    doc['stringData'] = {'shared': 'prior'}
    assert obs.issues('merge', 'override', dict(good, manifest=json.dumps(doc))) == ['generated_override']
    good['error'] = 'untrusted data'
    assert obs.issues('merge', 'override', good) == ['public_observer_error']


def test_observer_errors_are_inconclusive_and_cannot_inject_a_diagnosis(tmp_path):
    case = 'RW-PROMETHEUS-17807'
    rule = fb.rules(fb.FOCUSED)[case]
    rows = {m: _observation(rule.operation, m)[0] for m in rule.modes}
    rows[rule.modes[0]]['error'] = 'untrusted text from the observation command'
    public(tmp_path, case, _envelope(rule.operation, case, rows))
    assert fb.evaluate(case, tmp_path, 'current') is None


def test_wrong_resource_identity_cannot_prove_correct_public_behavior():
    from contractedge.graph_repair.harness import public_observations as obs
    from base64 import b64decode
    row, _ = _observation('empty_fields', 'trigger')
    row['resources'][1]['apiVersion'] = 'bad/v1'
    assert obs.issues('empty_fields', 'trigger', row)
    rendered, _ = _observation('post_render', 'no-build-control')
    value = b64decode(rendered['rendered_b64']).decode()
    rendered['rendered_b64'] = encoded(value.replace('apps/v1', 'fake/v1'))
    assert obs.issues('post_render', 'no-build-control', rendered)
    row, _ = _observation('dialect', 'matching-legacy')
    row['configmap']['apiVersion'] = 'wrong/v2'
    assert obs.issues('dialect', 'matching-legacy', row)


# An automatic bridge can exit 0 and still report a failing mode. These tests
# distinguish the receipt, the public verdict and untrusted diagnostic bytes.
MATRIX = 'post-edit-public-matrix-v2'
SKAFFOLD = 'R3-SKAFFOLD-9892'
PLUGIN_ERROR = ('Failed to render release: Error: invalid argument "/tmp/hidden" for '
                '"--post-renderer" flag: plugin: {Name:/tmp/hidden Type:postrenderer/v1} not found')


def _matrix_test_options(cid=SKAFFOLD):
    from contractedge.graph_repair.harness import investigation as inv, post_edit_public_pair as post
    return {'mode': 'research', inv.FIELD: inv.EVIDENCE, fb.FIELD: fb.FOCUSED,
            'research_case_options': {cid: {post.OPTION: MATRIX}},
            'units': [{'planning_unit': 1, 'planning_seed_only': 0, 'case_order': [cid],
                       'arm_order': [{'case': cid, 'arm': 'RESEARCH'}]}]}


def _matrix_selection():
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
    try:
        import research_selection
        return research_selection
    finally:
        sys.path.pop(0)


def _matrix_profile(cid=SKAFFOLD, policy=MATRIX):
    from contractedge.graph_repair.harness import investigation as inv, post_edit_public_pair as post
    rule = fb.rules(fb.FOCUSED)[cid]
    return {post.MARKER: post.RESEARCH_OPT_IN, post.OPTION: policy, inv.FIELD: inv.EVIDENCE, fb.FIELD: fb.FOCUSED,
            'case': dict(id=cid, task_manifest_sha256=rule.manifest),
            'shared_public': dict(kind='published-bridge', scenario=rule.scenario),
            'tools': dict(public_seconds=rule.seconds), 'public_execution_feedback': 'public-execution-receipt-v1',
            'round_unit': {'number': 1}, 'fusion_pair': {'arm': 'RESEARCH'}, 'research_fusion': {'kind': 'literal'},
            'research': {'m4': {'kind': 'unregistered'}}, 'budget': {'calls': 250}}


def test_matrix_selection_requires_explicit_research_slot():
    from contractedge.graph_repair.harness import investigation as inv, post_edit_public_pair as post
    selection = _matrix_selection()
    for case in fb.rules(fb.FOCUSED):
        data = _matrix_test_options(case)
        assert selection.validate(data)[case] == {post.OPTION: MATRIX}
        data['research_case_options'][case][post.LOCATOR_FIELD] = post.LOCATOR_VERSION
        assert selection.validate(data)[case][post.LOCATOR_FIELD] == post.LOCATOR_VERSION
        post.verify_profile(_matrix_profile(case), 'RESEARCH')
    for change in ({'mode': 'pairs'}, {fb.FIELD: fb.EXTENDED}, {inv.FIELD: inv.VERSION}):
        with pytest.raises(ValueError):
            selection.validate({**_matrix_test_options(), **change})
    for case in ('RW-CAND-114', 'R3-KUBEBUILDER-5708', 'unregistered'):
        with pytest.raises(ValueError):
            selection.validate(_matrix_test_options(case))
    for key in ('unknown', post.LOCATOR_FIELD, 'public_field_observation'):
        data = _matrix_test_options()
        data['research_case_options'][SKAFFOLD][key] = 'wrong'
        with pytest.raises(ValueError):
            selection.validate(data)


def test_matrix_identity_is_checked_again_on_loading():
    from contractedge.graph_repair.harness import investigation as inv, post_edit_public_pair as post
    for change in ({'fusion_pair': {'arm': 'ORDINARY'}}, {post.MARKER: post.POLICY}, {fb.FIELD: fb.EXTENDED},
                   {inv.FIELD: inv.EFFICIENT}, {fb.FIELD: None}, {'tools': {'public_seconds': 1199}},
                   {'shared_public': {'kind': 'published-bridge', 'scenario': 'unregistered'}},
                   {'case': {'id': SKAFFOLD, 'task_manifest_sha256': '0'*64}},
                   {'case': {'id': 'RW-CAND-114', 'task_manifest_sha256': '0'*64}}):
        with pytest.raises(ValueError):
            post.verify_profile({**_matrix_profile(), **change}, 'RESEARCH')
    p = _matrix_profile()
    del p[fb.FIELD]
    with pytest.raises(ValueError):
        post.verify_profile(p, 'RESEARCH')


def _matrix_run(root, *, cid=SKAFFOLD, policy=MATRIX, stderr=None, cited=True, explicit=False,
                bad=True, corrupt=False, exit_code=1, snapshot='current', preview=None):
    p = _matrix_profile(cid, policy)
    rule = fb.rules(fb.FOCUSED)[cid]
    op = rule.operation
    text = rule.anchors[0]
    cite = dict(document='task', start_line=1, end_line=1, quote=text)
    handoff = dict(clear_requirements=[dict(type='change', sources=[cite])]) if cited else {}
    controller = fb.Feedback(p, handoff, text, root, SimpleNamespace(n_calls=10, profile=p))
    if preview:
        controller.preview_bytes = preview
    observations = {m: _observation(op, m)[0] for m in rule.modes}
    if bad:
        if op == 'post_render':
            observations['trigger'].update(exit_code=exit_code, rendered_b64='',
                                           stderr_b64=encoded(PLUGIN_ERROR) if stderr is None else stderr)
        else:
            observations[rule.modes[0]] = _observation(op, rule.modes[0])[1]
    path = root/'public-checks'/'9'
    public(path, cid, _envelope(op, cid, observations))
    if corrupt:
        (path/'raw'/'public_execution.json').write_text('{}')
    record = dict(sequence=9)
    receipt = dict(snapshot_id=snapshot, execution_status='EXECUTION_PASS',
                   process_status='EXECUTION_PASS', independent_semantic_evaluation='NOT_RUN')
    result = dict(public_execution_receipt=receipt)
    if not explicit:
        record.update(literal=dict(edits_applied=True, candidate_snapshot='current', before_snapshot='base'))
        result = dict(automatic_public_feedback=result)
    controller.observe(record, result, 'b'*64)
    return record, result


def test_matrix_footer_identifies_the_only_failed_mode_and_preserves_receipt(tmp_path):
    from contractedge.graph_repair.harness import post_edit_public_pair as post
    old, old_result = _matrix_run(tmp_path/'old', policy=post.POLICY)
    new, current = _matrix_run(tmp_path/'current')
    assert current['automatic_public_feedback'] == old_result['automatic_public_feedback']
    assert current['public_feedback_note'] == old_result['public_feedback_note']
    assert 'automatic_matrix_summary' not in old_result
    footer = current['automatic_matrix_summary']
    assert new['public_feedback']['automatic_matrix_summary'] == footer
    assert 'MISMATCH' in footer and footer.count('trigger') == 1 and 'render_failed' in footer
    assert 'postrenderer/v1' in footer and 'post-renderer' in footer and 'not found' in footer
    assert 'helm3-compat' not in footer and '/tmp/hidden' not in footer
    assert len(json.dumps(footer)) + len(json.dumps(json.dumps(current['public_feedback_note']))) + 100 <= 2048
    assert old['public_feedback']['execution'] == new['public_feedback']['execution'] == 'EXECUTION_PASS'


@pytest.mark.parametrize('invalid', [
    {}, 'not-base64!', '', encoded('unknown'), encoded('warning: '+PLUGIN_ERROR),
    encoded('x'*32769 + '\n' + PLUGIN_ERROR),
    encoded(PLUGIN_ERROR+'\n'+PLUGIN_ERROR), encoded(PLUGIN_ERROR.replace('Name:/tmp/hidden', 'Name:other')), b64encode(b'\xff').decode(),
    encoded(PLUGIN_ERROR.replace('postrenderer/v1', 'somethingelse')),
])
def test_matrix_does_not_copy_unverified_or_unrelated_log_bytes(tmp_path, invalid):
    _, result = _matrix_run(tmp_path, stderr=invalid)
    footer = result['automatic_matrix_summary']
    assert 'MISMATCH' in footer and 'render_failed' in footer
    assert 'postrenderer/v1' not in footer and 'hidden' not in footer
    assert 'unknown' not in footer and 'somethingelse' not in footer


@pytest.mark.parametrize('kwargs', [dict(bad=False), dict(cited=False), dict(explicit=True), dict(corrupt=True),
                                     dict(exit_code=True), dict(exit_code=-1), dict(exit_code=1.0)])
def test_matrix_no_new_failure_summary_without_eligible_observation(tmp_path, kwargs):
    record, result = _matrix_run(tmp_path, **kwargs)
    assert 'automatic_matrix_summary' not in result
    assert 'automatic_matrix_summary' not in record['public_feedback']


def test_matrix_rejects_a_different_snapshot(tmp_path):
    with pytest.raises(ValueError, match='snapshot'):
        _matrix_run(tmp_path, snapshot='other')


def test_matrix_summary_drops_before_altering_note_or_raising_the_admission_limit(tmp_path):
    _, result = _matrix_run(tmp_path/'base')
    cap = len(json.dumps(json.dumps(result['public_feedback_note']))) + 100
    assert 'automatic_matrix_summary' in result
    _, limited = _matrix_run(tmp_path/'constrained', preview=cap)
    assert limited['public_feedback_note'] == result['public_feedback_note']
    assert 'automatic_matrix_summary' not in limited


@pytest.mark.parametrize('cid', sorted(set(fb.rules(fb.FOCUSED)) - set(fb.rules(fb.EXTENDED)) - {SKAFFOLD}))
def test_matrix_renders_controller_owned_modes_across_observers(tmp_path, cid):
    _, result = _matrix_run(tmp_path, cid=cid)
    note = result['public_feedback_note']
    assert note['status'] == 'MISMATCH'
    footer = result['automatic_matrix_summary']
    assert 'MISMATCH' in footer and 'EXECUTION_PASS' in footer
    assert fb.rules(fb.FOCUSED)[cid].modes[0] in footer
    assert 'postrenderer/v1' not in footer

def test_multiple_mismatches_do_not_drop_the_second_mode_or_leak_values():
    rule = fb.rules(fb.FOCUSED)[SKAFFOLD]
    checks = {mode: [] for mode in rule.modes}
    checks['trigger'] = ['render_failed']
    checks['helm3-compat'] = ['resource_inventory']
    rows = {mode: {'stderr_b64': encoded(PLUGIN_ERROR)} for mode in rule.modes}
    footer = fb._matrix_summary(rule, checks, rows)
    assert 'helm3-compat' in footer and 'trigger' in footer and 'no-build-control' not in footer
    assert footer.count('postrenderer/v1') == 1 and '/tmp/hidden' not in footer
    rows['trigger'] = {}
    assert 'postrenderer/v1' not in fb._matrix_summary(rule, checks, rows)
