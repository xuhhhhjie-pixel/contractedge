"""Validate the case-bound entry for a published, non-generic public runner."""
import json
from pathlib import PurePosixPath
import re

from contractedge.dataset.benchmark import checked_public_file, confined, file_sha

CONTRACTS = {'contractedge.public_special_execution_contract.v1',
             'contractedge.public_haproxy_native_execution.v1'}


def native_runner_path(task):
    runner = task.get('public_self_check_runner', '')
    path = PurePosixPath(runner)
    if (len(path.parts) != 4 or path.parts[:2] != ('tools', 'public_runners')
            or path.as_posix() != runner or not re.fullmatch(r'[A-Za-z0-9_.-]+', path.parts[2])
            or path.parts[2] in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9_-]+\.py', path.name)):
        raise ValueError('Public native runner path is not canonical')
    return path


def checked_contract(directory, manifest, task):
    path = checked_public_file(directory, manifest, 'execution_contract.json')
    runtime = json.loads(path.read_bytes())
    if runtime.get('schema_version') not in CONTRACTS:
        raise ValueError('Unsupported published native execution contract')
    runner = native_runner_path(task)
    if runtime.get('runner', runner.as_posix()) != runner.as_posix():
        raise ValueError('Published native contract disagrees with task runner')
    if runtime.get('case_id', manifest['case_id']) != manifest['case_id']:
        raise ValueError('Published native contract disagrees with task identity')
    source = runtime.get('source_archive_sha256', runtime.get('source_sha256', manifest['source_sha256']))
    if source != manifest['source_sha256']:
        raise ValueError('Published native contract disagrees with Broken archive')
    if runtime.get('private_materials_loaded', False) is not False:
        raise ValueError('Native runner cannot load private materials in the public route')
    security = runtime.get('docker', {})
    resources = runtime.get('resources', {})
    if (runtime.get('network', security.get('network', resources.get('network', 'none'))) != 'none'
            or security.get('pull', 'never') != 'never'
            or not re.fullmatch(r'.+@sha256:[a-f0-9]{64}', runtime.get('runtime_image', ''))
            or any(type(resources.get(k)) is not int or resources[k] <= 0 for k in ('cpus', 'memory_bytes'))):
        raise ValueError('Published native runtime identity or resource boundary differs')
    return path, runtime


def verify_tools(tools, task, case_id, expected):
    rel = native_runner_path(task)
    entry = confined(tools, '/'.join(rel.parts[1:]))
    manifest = confined(entry.parent, 'manifest.json')
    if file_sha(manifest) != expected:
        raise ValueError('Published native runner manifest differs')
    parsed = json.loads(manifest.read_bytes())
    if parsed['case_id'] != case_id or parsed['entry'] != entry.name or entry.name not in parsed['files_sha256']:
        raise ValueError('Published native entry belongs to a different case')
    for root, files in ((entry.parent, parsed['files_sha256']), (tools, parsed.get('shared_tools_sha256', {}))):
        for name, digest in files.items():
            if file_sha(confined(root, name)) != digest:
                raise ValueError('Published native tool bytes differ')
    return rel
