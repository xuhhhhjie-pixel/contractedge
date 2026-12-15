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
