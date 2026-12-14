"""Round-trip a public R5 score lock through its digest-pinned, private NATIVE.json.

These two functions handle only the 'evaluation' map. The administrator has
the original route, delegate manifest and files in a private directory.
No file is created here, and no code from the deployment is imported.
"""
from hashlib import sha256
import json
from pathlib import Path
import re


def require(ok):
    if not ok:
        raise ValueError('Inconsistent R5 evaluation manifest or release binding')


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def checked(root, key, expected, *, read=False):
    require(isinstance(key, str) and key and '\\' not in key and '\x00' not in key)
    name = Path(key)
    require(not name.is_absolute() and key == name.as_posix() and name.parts
            and '..' not in name.parts)
    path = root/name
    require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected))
    require(path.resolve(strict=True) == path and path.is_file())
    if read:
        wire = path.read_bytes()
        require(sha256(wire).hexdigest() == expected)
        result = json.loads(wire, object_pairs_hook=unique)
        require(isinstance(result, dict))
        return result
    digest = sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024*1024), b''):
            digest.update(block)
    require(digest.hexdigest() == expected)


def indexes(root, case, supplied):
    root = Path(root).absolute()
    require(root.resolve(strict=True) == root and root.is_dir()
            and re.fullmatch('[A-Za-z0-9_-]+', case) and isinstance(supplied, dict))
    route_key = f'native-release-routes/{case}.json'
    route = checked(root, route_key, supplied.get(route_key), read=True)
    require(route.get('schema_version') == 'contractedge.native_release_score_route.v1'
            and route.get('case_id') == case)
    prefix = f'R5/{case}/native/'
    manifest = prefix+'NATIVE.json'
    require(route.get('runner_binding') == dict(path=manifest, sha256=supplied.get(manifest)))
    private = checked(root, manifest, supplied.get(manifest), read=True)
    if private.get('schema_version') == 'contractedge.dapr_score_release_candidate.v1':
        require('files' not in private and private.get('case_id', case) == case)
        members = private.get('files_sha256')
    else:
        require(private.get('schema_version') == 'contractedge.r5_immutable_delegate.v1'
                and private.get('case_id') == case and 'files_sha256' not in private)
        members = private.get('files')
    require(isinstance(members, dict) and members and 'NATIVE.json' not in members)
    full = {route_key: supplied[route_key], manifest: supplied[manifest]}
    direct = set(full)
    for key, expected in members.items():
        require(isinstance(key, str) and key and not key.startswith('/'))
        checked(root, prefix+key, expected)
        full[prefix+key] = expected
        if '/' not in key and key.endswith('.py'):
            direct.add(prefix+key)
    for name in ('runner', 'broken', 'native_adapter', 'managed_cleanup'):
        item = route.get(name)
        require(isinstance(item, dict) and set(item) == {'path', 'sha256'})
        path = item['path']
        require(isinstance(path, str) and path.startswith(prefix) and path != manifest
                and path in full and full[path] == item['sha256'])
        direct.add(path)
    require(route['runner'] == route['managed_cleanup']
            and Path(route['runner']['path']).parent == Path(prefix))
    return {k: full[k] for k in sorted(direct)}, full


def published(root, case, full):
    """Publish only direct artifacts, the route and the immutable manifest digest."""
    direct, expanded = indexes(root, case, full)
    require(expanded == full)
    return direct


def expand(root, case, direct):
    """Rehash all private members before constructing the frozen administrator map."""
    public, expanded = indexes(root, case, direct)
    require(public == direct)
    return expanded
