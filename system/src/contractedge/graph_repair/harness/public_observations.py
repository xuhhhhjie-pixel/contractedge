"""Interpret bounded public bridge output without importing a workload or evaluator.

Rules describe only facts exposed in pinned public tasks and fixture inputs.
Missing evidence raises ValueError for abstention. A valid observation that
contradicts a public requirement yields only controller-owned field names.
"""
from base64 import b64decode
from hashlib import sha256
import json
import math

from contractedge.graph_repair.harness.rendered_checks import _documents, _identity


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError('Ambiguous observation')
    return row


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Nonfinite public observation')
    return number


def load_json(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)


def _decode(text):
    if not isinstance(text, str):
        raise ValueError('Expected a base64 string')
    return b64decode(text, validate=True).decode('utf-8')


def _require(condition):
    if not condition:
        raise ValueError('Unrecognized public observation')


def observations(operation, case, matrix):
    _require(type(matrix) is dict)
    if operation == 'merge':
        _require(matrix['case_id'] == case and matrix['schema'] == 'contractedge.production_generation_observation.v1')
        return matrix['observations']
    if operation == 'dialect':
        _require(type(matrix['exit_code']) is int and matrix['exit_code'] == 0)
        matrix = load_json(_decode(matrix['artifacts_b64']))
    if operation == 'capability':
        _require(matrix['schema'] == 'contractedge.neutron.optional-tag.raw.v1')
        matrix = {k: v for k, v in matrix.items() if k != 'schema'}
    _require(type(matrix) is dict and set(matrix) == {'observations'})
    rows = matrix['observations']
    _require(type(rows) is list and all(type(r) is dict and type(r.get('name')) is str for r in rows))
    indexed = {r['name']: r for r in rows}
    _require(len(indexed) == len(rows))
    return indexed


def _named(items, name):
    _require(type(items) is list)
    matches = [v for v in items if v['name'] == name]
    _require(len(matches) == 1)
    return matches[0]


def _inventory(items):
    _require(type(items) is list)
    result = {}
    for doc in items:
        version, kind, namespace, name = _identity(doc)
        key = (version, kind, namespace, name)
        _require(key not in result)
        result[key] = doc
    return result


def _merge(mode, row):
    config = mode == 'control_configmap'
    docs = _documents(row['manifest'])
    target = ('ConfigMap', 'settings') if config else ('Secret', 'credentials')
    if len(docs) != 1 or _identity(docs[0]) != ('v1', target[0], '', target[1]):
        return ['resource_identity']
    resource = docs[0]
    values = resource.get('data', {})
    _require(isinstance(values, dict))
    if not config:
        strings = resource.get('stringData', {})
        _require(isinstance(strings, dict))
        values = {**{k: _decode(v) for k, v in values.items()}, **strings}
    failures = [] if values.get('existing') == 'retained' else ['existing_key']
    key, expected = ('shared', 'new') if mode == 'override' else ('generated', 'live')
    if values.get(key) != expected:
        failures.append('generated_override' if mode == 'override' else 'generated_key')
    return failures


def _empty_fields(mode, row):
    objects = _inventory(row['resources'])
    failures = []
    if any('creationTimestamp' in r['metadata'] for r in objects.values()):
        failures.append('null_metadata')
    if mode == 'nontrigger':
        config = objects.get(('v1', 'ConfigMap', '', 'control'), {})
        return failures if len(objects) == 1 and config.get('data') == {'key': 'value'} else failures + ['control_data']
    crd = objects.get(('apiextensions.k8s.io/v1', 'CustomResourceDefinition', '', 'certificates.example.io'))
    pod = objects.get(('v1', 'Pod', '', 'app'))
    if len(objects) != 2 or not crd or not pod:
        return ['resource_inventory']
    version = _named(crd['spec']['versions'], 'v1')
    if version.get('subresources', {}).get('status') != {}:
        failures.append('CRD.subresources.status')
    if _named(pod['spec']['volumes'], 'work').get('emptyDir') != {}:
        failures.append('Pod.volumes.emptyDir')
    if _named(pod['spec']['containers'], 'app').get('args') != []:
        failures.append('Pod.containers.args')
    return failures


def _null_override(mode, row):
    objects, rendered = row['objects'], row['rendered']
    _require(type(objects) is dict and type(rendered) is dict and set(objects) == set(rendered))
    if len(objects) != 1:
        return ['rendered_object_count']
    path, doc = next(iter(objects.items()))
    _require(_documents(rendered[path]) == [doc])
    if _identity(doc) != ('v1', 'ConfigMap', 'default', 'contractedge-null-values'):
        return ['ConfigMap.identity']
    wanted = {'beta': 'beta-default'}
    if mode == 'nontrigger':
        wanted['alpha'] = 'alpha-default'
    return [] if doc.get('data') == wanted else ['ConfigMap.data']


def _dialect(mode, row):
    config = row['configmap']
    if _identity(config)[:2] != ('v1', 'ConfigMap'):
        return ['ConfigMap.identity']
    text = config['data'].get('flink-conf.yaml')
    if not text:
        return ['target_config_file']
    settings, = _documents(text)
    failures = [] if settings.get('pipeline.jars') == 'local:///opt/flink/job.jar' else ['pipeline.jars_scalar']
    if 'kubernetes.operator.internal-test-key' in settings:
        failures.append('operator_only_key')
    return failures


def _patch(mode, row):
    docs = _documents(_decode(row['stdout_b64']))
    if len(docs) != 1 or _identity(docs[0]) != ('apps/v1', 'Deployment', '', 'skaffold-kustomize'):
        return ['Deployment.identity']
    meta = docs[0]['metadata']
    app = 'skaffold-kustomize' if mode == 'inline-no-set' else '111a'
    failures = [] if meta.get('labels', {}).get('app') == app else ['Deployment.labels.app']
    annotations = meta.get('annotations', {})
    if ('example.com' in annotations if mode == 'no-patch-set' else annotations.get('example.com') != 'dummy'):
        failures.append('Deployment.annotations')
    return failures


def _post_render(mode, row):
    objects = _inventory(_documents(_decode(row['rendered_b64'])))
    config = objects.get(('v1', 'ConfigMap', '', 'edge-render-proof'), {})
    deployment = objects.get(('apps/v1', 'Deployment', '', 'edge'), {})
    if len(objects) != 2 or not config or not deployment:
        return ['resource_inventory']
    failures = [] if config.get('data', {}).get('message') == 'contract-edge' else ['ConfigMap.data.message']
    container = _named(deployment['spec']['template']['spec']['containers'], 'edge')
    wanted = 'registry.test/edge:local' if mode == 'no-build-control' else 'registry.test/edge@sha256:' + '0123456789abcdef'*4
    if container.get('image') != wanted:
        failures.append('Deployment.container.image')
    return failures


def _samples(mode, row):
    samples = row['stored']
    _require(type(samples) is list)
    wanted = ('request_total', 123) if mode == 'keep-drop' else ('control_metric', 1)
    for record in samples:
        _require(type(record['value']) in (int, float) and type(record['labels']) is dict)
    seen = [(s['labels'].get('__name__'), s['value']) for s in samples]
    return [] if seen == [wanted] else ['stored_samples']


def _reload(mode, row):
    _require(all(type(row[k]) is int and row[k] == 200 for k in ('ready_status', 'query_status')))
    query = row['query']
    _require(query['status'] == 'success' and query['data']['resultType'] == 'vector')
    series = query['data']['result']
    _require(type(series) is list)
    if len(series) != 1 or series[0]['metric'].get('__name__') != 'contractedge_reload_value':
        return ['recording_rule_series']
    pair = series[0]['value']
    _require(type(pair) is list and len(pair) == 2 and type(pair[0]) in (int, float) and type(pair[1]) is str)
    expected = '2' if mode == 'absolute-rule-update' else '1'
    return [] if pair[1] == expected else ['recording_rule_value']


def _headers(mode, row):
    _require(type(row['downstream_calls']) is int and type(row['headers']) is dict)
    if (row['downstream_calls'], row['request_method'], row['request_path'], row['query']) != (
            1, 'GET', '/api/traces', 'id=example'):
        return ['downstream_request']
    values = _unique([(k.lower(), v) for k, v in row['headers'].items()])
    wanted = {} if mode == 'empty-allowlist' else {
        'x-plugin-id': ['grafana-assistant'], 'authorization': ['Bearer example']}
    return [] if values == wanted else ['downstream_headers']


def _projection(mode, row):
    _require(row['projection_rotated'] is True and row['limits_symlink_unchanged'] is True
             and row['limits_content_changed'] is (mode == 'trigger'))
    before, after = row['initial'], row['final']
    for vector in (before, after):
        _require(type(vector) is list and len(vector) == 3 and all(type(v) is bool for v in vector))
    # 10, 50 and 101 byte requests. Use the middle probe, independent of
    # whether the implementation counts the exact boundary as admissible.
    if before[1] or before[2] or after[2]:
        return ['limiter_bounds']
    if mode == 'control':
        return [] if before == after else ['unchanged_projection']
    return [] if after[0] and after[1] else ['updated_limit']


def _capability(mode, row):
    supported = mode == 'supported-extension'
    requested = mode != 'no-tags'
    _require(row['extension_supported'] is supported
             and row['requested_tags'] == (['cluster-tag'] if requested else None)
             and type(row['calls']) is list)
    created = [c for c in row['calls'] if c['method'] == 'CreateNetwork']
    calls = [c for c in row['calls'] if c['method'] == 'ReplaceAllAttributesTags']
    status = row['network_status']
    if len(created) != 1 or not status or status.get('id', status.get('ID')) != 'contractedge-network-id':
        return ['network_creation']
    if not supported:
        return [] if not calls else ['unexpected_tag_update']
    if len(calls) != 1 or calls[0]['resource_id'] != 'contractedge-network-id':
        return ['tag_update_target']
    options = calls[0]['options']
    return [] if options.get('tags', options.get('Tags')) == ['cluster-tag'] else ['requested_tags']


# Hash the unrelated public environment definition after replacing the selected
# key with JSON null. Never include observed values or arbitrary keys in notes.
DEFINITIONS = {
    'definition': 'be681fe7420b79f70ed8e95970e41a9407e822afb9f90231f595cbe52c18f3f5',
    'empty': 'bc27588d210e382cb0abdfc48800a7f09891ff7665a07610cd843b8259441823',
}


def _definition(mode, row):
    _require(type(row['requests']) is list)
    writes = [r for r in row['requests'] if r['method'] == 'PATCH']
    if len(writes) != 1 or writes[0]['path'] != '/environments/foo/default/bar':
        return ['definition_update_request']
    value, = _documents(writes[0]['body'])
    selected = value.get('values', {}).get('app', {})
    if selected.get('token') not in ('new-token', {'fn::secret': 'new-token'}):
        return ['selected_key']
    selected['token'] = None
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return [] if sha256(encoded).hexdigest() == DEFINITIONS[mode] else ['unrelated_definition_fields']


_CHECKS = {
    'merge': _merge, 'empty_fields': _empty_fields, 'null_override': _null_override,
    'dialect': _dialect, 'patch': _patch, 'post_render': _post_render, 'samples': _samples,
    'reload': _reload, 'headers': _headers, 'projection': _projection,
    'capability': _capability, 'definition': _definition,
}


def issues(operation, mode, row):
    _require(type(row) is dict)
    if operation in ('patch', 'post_render'):
        _require(type(row['exit_code']) is int and row['exit_code'] >= 0)
        if row['exit_code']:
            return ['render_failed']
    elif operation != 'dialect':
        _require(type(row['error']) is str)
        if row['error']:
            return ['public_observer_error']
    return _CHECKS[operation](mode, row)
