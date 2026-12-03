"""Project a pinned rebuilt release member into the common public workspace format."""
import json
from pathlib import PurePosixPath
import re
import shutil

from contractedge.dataset.benchmark import file_sha

ORIGINAL = 'original-public-manifest.json'
SCENARIO = 'published-rebuilt-observation'
DEPENDENCY_ROOT = '/work/.contractedge-deps'
MEASUREMENT = f'{DEPENDENCY_ROOT}/measurement'
BRIDGE = f'{DEPENDENCY_ROOT}/bridge'


def asset_path(name):
    rel = PurePosixPath(name)
    if rel.is_absolute() or rel.as_posix() != name or any(p in ('.', '..') for p in rel.parts):
        raise ValueError('Invalid rebuilt public asset path')
    return name


def project(manifest, pin):
    original_sha = file_sha(manifest)
    if original_sha != pin['task_manifest_sha256']:
        raise ValueError('Rebuilt original manifest identity differs')
    original = json.loads(manifest.read_bytes())
    files = {asset_path(name): v['sha256'] if isinstance(v, dict) else v
             for name, v in original['files'].items()}
    if (files.get('source.tar.gz') != pin['source_sha256']
            or original['case_id'] != pin['case_id'] or original['network'] != 'none'
            or not re.fullmatch(r'.+@sha256:[a-f0-9]{64}', original['runtime_image'])):
        raise ValueError('Rebuilt source or execution identity differs')
    entry = original['entrypoint']
    if len(entry) < 2 or entry[0] != 'sh' or entry[1] not in (f'{MEASUREMENT}/entry.sh', f'{BRIDGE}/run.sh'):
        raise ValueError('Unsupported rebuilt public entrypoint')
    if set(files) & {ORIGINAL, 'task.yaml', 'environment.json'} or 'requirement.md' not in files:
        raise ValueError('Rebuilt manifest conflicts with the public workspace format')
    files[ORIGINAL] = original_sha
    mounts = []
    for dep in original['dependencies']:
        if 'sha256' not in dep:
            continue  # The release packages module supplements separately.
        name = asset_path(dep.get('asset', dep.get('archive')))
        target = dep.get('target', dep.get('mount', f'{DEPENDENCY_ROOT}/gomod'))
        if not re.fullmatch(r'/work/\.contractedge-deps/[A-Za-z0-9_-]+', target):
            raise ValueError('Unsupported rebuilt dependency target')
        path = f'dependencies/{name}'
        files[path] = dep['sha256']
        mounts.append({'archive': path, 'sha256': dep['sha256'], 'target': target})
    supplement = pin.get('supplement_sha256')
    if supplement:
        path = 'dependencies/locked-supplement.tar.gz'
        files[path] = supplement
    if entry[1] == f'{BRIDGE}/run.sh':
        path = 'observer-bridge.tar.gz'
        mounts.append({'archive': path, 'sha256': files[path], 'target': BRIDGE})
    if len({m['target'] for m in mounts}) != len(mounts):
        raise ValueError('Duplicate rebuilt mount target')
    return {'files': files, 'task': {
        'schema_version': 'contractedge.method_task.v1', 'requirement_file': 'requirement.md',
        'source_archive': 'source.tar.gz', 'execution_config': 'environment.json',
        'observation_limit': 'Public raw observations. Independent behavior scoring is not run.',
    }, 'runtime': {
        'schema_version': 'contractedge.public_execution.v1', 'case_id': pin['case_id'],
        'network': 'none', 'platform': 'linux/amd64', 'runtime_image': original['runtime_image'],
        'editable_paths': original['editable_paths'], 'resources': pin['resources'],
        'timeout_seconds': pin['timeout_seconds'], 'public_mounts': mounts,
        'scenarios': [{'name': SCENARIO, 'argv': entry}],
        'source_file_mode_overrides': original.get('source_file_mode_overrides', {}),
        'source_tree_sha256': original['source_tree_sha256'], 'rebuilt_public_projection': 'v1',
        'supplement_sha256': supplement,
    }}


def merge_locked_module_tree(supplement, module_cache):
    for source in sorted(supplement.rglob('*')):
        target = module_cache / source.relative_to(supplement)
        if source.is_symlink() or target.is_symlink():
            raise ValueError('Rebuilt module overlay contains a symlink')
        if source.is_dir():
            target.mkdir(exist_ok=True)
        elif target.exists():
            if not target.is_file() or file_sha(source) != file_sha(target):
                raise ValueError('Rebuilt module supplement would replace a published dependency')
        else:
            shutil.copy2(source, target)
