"""Validate an opt-in Pulumi independent-scoring envelope."""
from hashlib import sha256
import json
from pathlib import Path
import re

CASE = 'R3-PULUMI-KUBERNETES-4426'
VERSION = 'contractedge.pulumi4426.score-time.v1'
MAX_SECONDS = 7200
ROLES = frozenset(('candidate', 'oracle'))
ASSETS = ('broken', 'native_adapter', 'runner', 'runner_binding', 'managed_cleanup', 'transport_shim', 'oracle')
DIGEST = re.compile(r'[0-9a-f]{64}')


def validate(route, case):
    policy = route.get('score_time_envelope', {})
    if (case != CASE or route.get('case_id') != case or not isinstance(policy, dict)
            or policy.get('schema_version') != VERSION):
        raise ValueError('An explicit Pulumi score time envelope is required')
    limits = policy.get('phase_seconds', {})
    if (not isinstance(limits, dict) or limits.keys() != {'assembly', 'candidate', 'oracle', 'closure'}
            or any(type(value) is not int or value < 1 for value in limits.values())
            or (limits['candidate'], limits['oracle']) != (5100, 60) or limits['closure'] < 75):
        raise ValueError('Invalid Pulumi scoring phase limits')
    inner = limits['assembly'] + limits['candidate'] + limits['oracle']
    outer = inner + limits['closure']
    if (route.get('timeout_seconds') != inner or policy.get('outer_seconds') != outer
            or outer > MAX_SECONDS or route.get('output_kind') != 'directory'
            or route.get('named_runtime_prefix') is not None):
        raise ValueError('Pulumi timeout does not cover its registered phases')
    for name in ASSETS:
        asset = route.get(name, {})
        if (not isinstance(asset, dict) or not isinstance(asset.get('path'), str)
                or not DIGEST.fullmatch(str(asset.get('sha256', '')))):
            raise ValueError(f'Scoring envelope has an unbound {name}')
    images = policy.get('runtime_images', {})
    if (not isinstance(images, dict) or images.keys() != ROLES
            or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9./:_-]*@sha256:[0-9a-f]{64}', str(ref))
                   for ref in images.values())):
        raise ValueError('Both Pulumi runtime image roles must be pinned')
    bindings = route.get('result', {}).get('bindings', {})
    if (not isinstance(bindings, dict)
            or not {'case', 'patch', 'adapter', 'broken'} <= set(bindings.values())):
        raise ValueError('Pulumi result must bind the case, patch, adapter and Broken')
    return outer


def validate_registration(case, timeout, adapter, adapter_sha, files, images):
    adapter = Path(adapter)
    if adapter.is_symlink() or files.get(str(adapter)) != adapter_sha:
        raise ValueError('Pulumi scoring route is outside its registered assets')
    wire = adapter.read_bytes()
    if sha256(wire).hexdigest() != adapter_sha:
        raise ValueError('Pulumi scoring route changed')
    route = json.loads(wire)
    outer = validate(route, case)
    helper_sha = sha256(Path(__file__).read_bytes()).hexdigest()
    if (timeout != outer or not set(route['score_time_envelope']['runtime_images'].values()) <= images.keys()
            or not any(Path(path).name == 'score_time_envelope.py' and value == helper_sha
                       for path, value in files.items())):
        raise ValueError('Pulumi timeout, images or helper differs from the registered route')
    root = adapter.parent.parent.resolve()
    for name in ASSETS:
        asset = route[name]
        relative = Path(asset['path'])
        path = root / relative
        if (relative.is_absolute() or '..' in relative.parts or path.is_symlink()
                or not path.resolve().is_relative_to(root) or files.get(str(path)) != asset['sha256']):
            raise ValueError(f'Pulumi scoring route has an unregistered {name}')


def require_closed_roles(records, policy, patch_sha):
    roles = {}
    for record in records:
        role = record.get('role')
        if (role not in ROLES or role in roles or record.get('status') != 'ALREADY_REMOVED'
                or record.get('patch_sha256') != patch_sha
                or record.get('image_ref') != policy['runtime_images'][role]
                or not DIGEST.fullmatch(str(record.get('container_id', '')))):
            raise ValueError('Pulumi runtime receipt has wrong ownership or closure')
        roles[role] = record['container_id']
    if roles.keys() != ROLES or len(set(roles.values())) != len(ROLES):
        raise ValueError('Both Pulumi runtime roles must be separately closed')
