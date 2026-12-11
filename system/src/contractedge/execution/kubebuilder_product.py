"""Registered public artifact observation for Kubebuilder 5708."""
import base64
import binascii
import json

from contractedge.dataset.benchmark import file_sha
from contractedge.experiments import m1, m4_yaml

CASE = 'R3-KUBEBUILDER-5708'
VERSION = 'kubebuilder-helm-product-v1'
OPTION = 'public_product_check'
SCENARIO = 'public-chart-scaffolder-production-package-build'
MANIFEST = '9e0d4e8c109410ebba1131528c75df37a57d8ac8036d18010d7d37ba73713948'
SOURCE = 'a3ccef62432705eb9fb86980b0b120c26fb9da00d9f0f08bc1ffe2ef645ed225'
ASSETS = {
    'requirement.md': '5e7f13ad1c21969fe7bb63b57cd8961f77a60f7c2035da5d967c3ce6b319fcf0',
    'environment.json': 'ec0092b4d2041d707e545ac9dde8d2087cffd059dc2317a2af1dbb5ff4b6afa2',
    'inputs/install.yaml': '45a79c91e0a65ae349139d8aaae8625015d397ca64d8dcec10e090a2eec77239',
    'setup.tar.gz': '515e8acaf1cd01a549747561b75012560751e083f6a68312cf0c58623d2b42f5',
    'gomod.tar.gz': '3b786071164aecf1c484157e6b7552bd064430e2e3ca3e88c062e821292b0e3b',
    'helm-toolchain.tar.gz': 'a863f960d9fa2dd1a828d0f579f921fb5701782db9d83db8d371594537d17a2a',
}
CITATIONS = ('networkPolicy.enable=false', 'networkPolicy.enable=true')
NAMESPACE = 'project-v4-with-plugins-system'
RELEASE = 'ce-probe'
DEPLOYMENT = RELEASE + '-project-v4-with-plugins-controller-manager'
STAGES = ('compile', 'driver', 'scaffold', 'false', 'true')
STATE = {
    'compile': 'CANDIDATE_COMPILE_FAILED', 'driver': 'DRIVER_BUILD_FAILED',
    'scaffold': 'SCAFFOLD_FAILED', 'false': 'RENDER_FAILED', 'true': 'RENDER_FAILED',
}


def verify_assets(case, source, directory, *, manifest=None):
    if (case != CASE or source != SOURCE or (manifest is not None and manifest != MANIFEST)
            or any(file_sha(directory / name) != digest for name, digest in ASSETS.items())):
        raise ValueError('Kubebuilder product registration or public asset differs')


def select(handoff, requirement):
    """Use only task quotes accepted by the existing mechanical M1 projection."""
    documents = {'task': {'text': requirement, 'first_line': 1}}
    quotes = [cite['quote'] for row in handoff['clear_requirements'] if row['type'] == 'change'
              for cite in row['sources'] if cite['document'] == 'task' and m1._quoted(cite, documents)]
    return all(any(setting in quote for quote in quotes) for setting in CITATIONS)


def objects(text):
    status, parsed = m4_yaml.artifact_yaml(text.encode())
    if status != 'PARSED':
        raise ValueError('Invalid manifest')
    records = [item for item in parsed if item is not None]
    if not records or any(
        not isinstance(item, dict) or not isinstance(item.get('apiVersion'), str)
        or not isinstance(item.get('kind'), str) or item['kind'].endswith('List')
        or not isinstance(item.get('metadata'), dict)
        or not isinstance(item['metadata'].get('name'), str) for item in records
    ):
        raise ValueError('Incomplete manifest inventory')
    return records


def check_render(text, enabled):
    try:
        docs = objects(text)
    except (ValueError, TypeError, RecursionError):
        return {'status': 'INVALID_RENDER_OUTPUT'}
    # The pinned install input has zero NetworkPolicies and exactly one
    # controller Deployment. Any networking.k8s.io policy in the chart's
    # release namespace is the introduced policy; its name is not specified.
    policies = [row['metadata']['name'] for row in docs if row['kind'] == 'NetworkPolicy'
                and row['apiVersion'].startswith('networking.k8s.io/')
                and row['metadata'].get('namespace', NAMESPACE) == NAMESPACE]
    managers = [row for row in docs if row['kind'] == 'Deployment' and row['apiVersion'] == 'apps/v1'
                and row['metadata']['name'] == DEPLOYMENT
                and row['metadata'].get('namespace', NAMESPACE) == NAMESPACE]
    satisfied = bool(policies) == enabled and (not enabled or bool(managers))
    return {'status': 'PUBLIC_CONDITIONS_MET' if satisfied else 'PUBLIC_CONTENT_MISMATCH',
            'policies': policies, 'controller_deployment_present': bool(managers)}


def evaluate(stream, evidence):
    """Decode the bounded stage protocol and retain public stage streams."""
    stages = {name: {'status': 'NOT_RUN'} for name in STAGES}
    order = []
    for line in stream.splitlines():
        try:
            name, rc, out, err = line.split('\t')
            if name not in stages or name in order:
                raise ValueError('Unexpected stage or duplicate')
            rc = int(rc)
            if not 0 <= rc <= 255:
                raise ValueError('Invalid exit')
            stdout, stderr = (base64.b64decode(value, validate=True) for value in (out, err))
        except (ValueError, binascii.Error) as exc:
            raise ValueError('Invalid product observation stage stream') from exc
        order.append(name)
        (evidence / f'{name}.output').write_bytes(stdout)
        (evidence / f'{name}.error').write_bytes(stderr)
        def environment_error():
            return rc >= 124 or any(message in stderr for message in (
                b'no space left on device', b'cannot allocate memory', b'signal: killed',
                b'read-only file system', b'permission denied'))
        stage_status = (('TOOL_OR_ENVIRONMENT_FAILURE' if environment_error() else STATE[name])
                        if rc else 'COMPLETED')
        # Failure to build the diagnostic wrapper can mean a candidate removed
        # the production API or an operator introduced a bad public wrapper.
        row = {'status': stage_status, 'exit_code': rc}
        if rc and stderr:
            row.update(diagnostic=stderr[:2048].decode(errors='replace'),
                       diagnostic_source=f'product/{name}.error')
        if rc == 0 and name in ('false', 'true'):
            row.update(check_render(stdout.decode(errors='replace'), name == 'true'))
        stages[name] = row
    if order not in [list(STAGES[:count]) for count in (1, 2, 3, 5)]:
        raise ValueError('Incomplete product observation')
    prerequisites = [stages[name]['exit_code'] for name in order[:3]]
    if any(prerequisites[:-1]) or (len(order) == 5) != (len(prerequisites) == 3 and not any(prerequisites)):
        raise ValueError('Inconsistent product stage closure')
    if len(order) < 5 and prerequisites[-1] == 0:
        raise ValueError('Missing required product stage')
    states = {row['status'] for row in stages.values()}
    if states & {'TOOL_OR_ENVIRONMENT_FAILURE', 'DRIVER_BUILD_FAILED'}:
        status = 'INFRA_ERROR'
    elif all(stages[name]['status'] == 'PUBLIC_CONDITIONS_MET' for name in ('false', 'true')):
        status = 'EXECUTION_PASS'
    else:
        status = 'EXECUTION_FAILED'
    return {'check_id': VERSION, 'status': status, 'stages': stages,
            'independent_semantic_evaluation': 'NOT_RUN'}


def project(output, result):
    """Expose only the result already validated for the current closed snapshot."""
    raw = output / 'raw/public_execution.json'
    if not raw.is_file() or result['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED':
        raise ValueError('Product observation is missing its terminal receipt')
    receipt = json.loads(raw.read_bytes())
    product = receipt.get('product_check', {})
    if (receipt.get('case_id') != CASE or receipt.get('private_materials_loaded') is not False
            or product.get('check_id') != VERSION or product.get('status') != result['status']
            or product.get('independent_semantic_evaluation') != 'NOT_RUN'
            or set(product.get('stages', {})) != set(STAGES)):
        raise ValueError('Product observation does not match the public receipt')
    return {**product, 'snapshot_id': result['snapshot_id']}
