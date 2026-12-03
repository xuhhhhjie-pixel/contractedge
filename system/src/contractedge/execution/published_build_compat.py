"""Normalize the registered AWS LBC public compile entry to the shared runner."""
import hashlib
from pathlib import Path, PurePosixPath


CASE = 'R4-AWS-LBC-4876'
ENVIRONMENT_SHA256 = 'ced8227f7824381c813702792a08d5c5f5e7098cce7d05d8cd362a562dbb3999'
BUILD_SHA256 = 'b25c0edd2556eba7529785e8a1bdedcbe6bf352a93b927d8c6119a7c01eb1d5b'
SCENARIO = 'build-published-gateway-model'
ASSET_MOUNT = '/work/.contractedge-deps/published-build'
SCRATCH_MOUNTS = {'/work/.contractedge-deps/runtime', '/work/.contractedge-deps/runtime-cache'}
HELM_ENVIRONMENT_SHA256 = '829044e97fa8f1afb62bc34bde9f9c95cb55bca51868e2be7922321c2c0f6b3d'


def build_environment(case_id, environment):
    if case_id != 'R3-HELM-9175':
        return []
    if hashlib.sha256(Path(environment).read_bytes()).hexdigest() != HELM_ENVIRONMENT_SHA256:
        raise ValueError('The registered Helm build environment differs')
    return ['--env=GOFLAGS=-o=/tmp/contractedge-helm']


def valid_published_mounts(mounts, pinned_files, *, allow_scratch=True):
    targets = set()
    for mount in mounts:
        target = mount['target']
        normalized = PurePosixPath(target)
        if (target in targets or pinned_files.get(mount['archive']) != mount['sha256']
                or normalized.as_posix() != target or '..' in normalized.parts
                or not target.startswith('/work/.contractedge-deps/')
                or mount.get('writable') and (not allow_scratch or target not in SCRATCH_MOUNTS)):
            return False
        targets.add(target)
    return True


def legacy_build(case_id, original, environment):
    if case_id != CASE or 'scenarios' in original:
        return original
    if hashlib.sha256(Path(environment).read_bytes()).hexdigest() != ENVIRONMENT_SHA256:
        raise ValueError('Legacy AWS LBC public build environment differs')
    limits = original['execution_limits']
    return {**original, 'scenarios': [{
        'name': SCENARIO,
        'argv': ['sh', f'{ASSET_MOUNT}/build.sh', '/work'],
    }], 'timeout_seconds': limits['timeout_seconds'], 'resources': {
        'cpus': limits['cpus'], 'memory_bytes': limits['memory_bytes'], 'pids': 512,
    }}
