"""Typed public render checks. Inputs are untrusted observations, never executable code."""
from base64 import b64decode
from hashlib import sha256
import json

import yaml

from contractedge.experiments import m4_yaml


PARENT = 'requiredDuringSchedulingIgnoredDuringExecution'
# Sorted (apiVersion, kind, namespace, name) tuples from the pinned public Tekton fixture.
RELEASE_INVENTORY = '076655a95b0e3a1fa0100f1059d8659890eb250bdb025510fd310cc847aab6cd'
VERSIONED = frozenset(name + '.tekton.dev' for name in
                      ('clustertasks', 'pipelines', 'pipelineruns', 'tasks', 'taskruns'))


class _RenderLoader(m4_yaml._UniqueKeysLoader):
    """Reject recursive, ambiguous or oversized generated documents before construction."""

    def __init__(self, stream):
        self.nodes = self.depth = 0
        super().__init__(stream)

    def compose_node(self, parent, index):
        self.nodes += 1
        self.depth += 1
        if self.nodes > 40000 or self.depth > 48 or self.check_event(yaml.AliasEvent):
            raise ValueError('Unsafe or oversized rendered object')
        try:
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1


def _documents(text):
    if not isinstance(text, str) or len(text.encode()) > 1024 * 1024:
        raise ValueError('Invalid rendered stream')
    docs = []
    try:
        for obj in yaml.load_all(text, Loader=_RenderLoader):
            if obj is None:
                continue
            if type(obj) is not dict or len(docs) >= 128:
                raise ValueError('Expected bounded YAML objects')
            docs.append(obj)
    except (yaml.YAMLError, OverflowError) as exc:
        raise ValueError('Unusable rendered YAML') from exc
    return docs


def _identity(obj):
    meta = obj.get('metadata', {})
    values = (obj.get('apiVersion'), obj.get('kind'), meta.get('namespace',''), meta.get('name'))
    if not all(isinstance(v, str) for v in values):
        raise ValueError('Incomplete object identity')
    return values


def _release(docs):
    identities = sorted(_identity(doc) for doc in docs)
    encoded = json.dumps(identities, separators=(',', ':')).encode()
    if sha256(encoded).hexdigest() != RELEASE_INVENTORY:
        return ['resource_inventory']
    for doc in docs:
        if doc['kind'] != 'CustomResourceDefinition':
            continue
        name = doc['metadata']['name']
        if name not in VERSIONED:
            continue
        versions = doc['spec']['versions']
        if not isinstance(versions, list):
            raise ValueError('Invalid CRD versions')
        beta = [v for v in versions if v.get('name') == 'v1beta1']
        if len(beta) != 1 or beta[0].get('storage') is not True:
            return ['CRD.spec.versions.v1beta1.storage']
    return []


MARKED_KEY = 'resource.identity_key_with_BOM'


def _marked_identity(doc):
    """A complete resource with one misplaced mark. Do not repair or strip the YAML."""
    meta = doc.get('metadata')
    if (not isinstance(meta, dict) or not isinstance(meta.get('name'), str)
            or not meta['name'] or not isinstance(meta.get('namespace', ''), str)):
        return False
    for required, other in (('apiVersion', 'kind'), ('kind', 'apiVersion')):
        marked = doc.get('\ufeff' + required)
        if (required not in doc and isinstance(marked, str) and marked
                and isinstance(doc.get(other), str) and doc[other]):
            return True
    return False


def yaml_issues(operation, mode, text, *, report_marked_keys=False):
    docs = _documents(text)
    if operation == 'release':
        if mode == 'trigger':
            return _release(docs)
        expected = {('v1', 'Namespace', '', 'contractedge-control'),
                    ('v1', 'ConfigMap', 'contractedge-control', 'contractedge-control')}
        if len(docs) != 2 or set(map(_identity, docs)) != expected:
            return ['control_inventory']
        config = next(d for d in docs if d['kind'] == 'ConfigMap')
        return [] if config.get('data', {}).get('marker') == 'plain-yaml-survives' else ['ConfigMap.data.marker']
    if len(docs) != 1:
        return ['rendered_object_count']
    doc = docs[0]
    if report_marked_keys and operation in ('bom', 'annotation') and _marked_identity(doc):
        return [MARKED_KEY]
    if operation == 'bom':
        if _identity(doc) != ('v1', 'ConfigMap', 'benchmark', 'ce-ytt-utf8-bom'):
            return ['ConfigMap.identity']
        return [] if doc.get('data') == {'rendered':'declarative'} else ['ConfigMap.data']
    if operation != 'annotation':
        raise ValueError('Unknown rendered object check')
    key, expected = ('feature-enabled', 'on') if mode == 'trigger' else ('owner', 'platform-team')
    label = 'trigger' if mode == 'trigger' else 'control'
    if _identity(doc) != ('v1', 'ConfigMap', '', 'contractedge-cdk8s-' + label):
        return ['ConfigMap.identity']
    value = doc['metadata'].get('annotations', {}).get('contractedge.example/' + key)
    return [] if value == expected else ['ConfigMap.metadata.annotations.string_value']


def _affinity(mode, row):
    if not isinstance(row['error'], str):
        raise ValueError('Malformed patch result')
    if row['error']:
        return ['patch_generation']
    patch = row['patch']
    if not isinstance(patch, dict):
        raise ValueError('Missing patch')
    failures = []
    label = m4_yaml.field(patch, ['metadata','labels','contractedge'])
    if label.value != 'affinity':
        failures.append('metadata.labels')
    parent = m4_yaml.field(patch, ['spec','template','spec','affinity','nodeAffinity',PARENT])
    if mode == 'omitted-terms':
        if parent.status != 'MISSING':
            failures.append('unexpected_required_node_affinity')
    else:
        terms = [{'matchExpressions':[{'key':'kubernetes.io/arch','operator':'Exists'}]}]
        if not isinstance(parent.value, dict) or parent.value.get('nodeSelectorTerms') != terms:
            failures.append('nodeSelectorTerms')
    return failures


def issues(operation, mode, row, *, report_marked_keys=False):
    if operation == 'affinity':
        return _affinity(mode, row)
    code = row['exit_code']
    if type(code) is not int or code < 0:
        raise ValueError('No normal render exit')
    if code:
        return ['render_failed']
    if operation == 'annotation':
        if not isinstance(row['files'], list):
            raise ValueError('Missing generated artifacts')
        if len(row['files']) != 1:
            return ['rendered_file_count']
        data = row['files'][0]['yaml_b64']
        text = b64decode(data, validate=True).decode('utf-8')
    else:
        text = row['stdout']
    return yaml_issues(operation, mode, text, report_marked_keys=report_marked_keys)


def observations(operation, case, matrix):
    if operation in ('affinity', 'annotation'):
        # The pinned bridge emits only the named rows. Case and snapshot come
        # from the enclosing controller receipt and the frozen manifest.
        if set(matrix) != {'observations'} or not isinstance(matrix['observations'], list):
            raise ValueError('Unexpected bridge envelope')
        rows = matrix['observations']
        indexed = {r['name']: r for r in rows}
        if len(rows) != len(indexed):
            raise ValueError('Duplicate scenario')
        return indexed
    process = operation in ('bom', 'release')
    schema = 'contractedge.production_process_observation.v1' if process else 'contractedge.production_observation.v1'
    if matrix['case_id'] != case or matrix['schema'] != schema:
        raise ValueError('Unexpected public case or schema')
    return matrix['observations']
