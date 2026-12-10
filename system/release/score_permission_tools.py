"""Select only the adapter/tooling bound by a post-seal score freeze."""
from pathlib import Path
from types import SimpleNamespace
import json
import re
import sys

NATIVE_CONTRACT = 'contractedge.case_score.v2'
_NATIVE_KEYS = {'case_id', 'patchable_paths', 'forbidden_paths', 'runtime_image', 'resources',
                'timeouts_seconds', 'broken_archive', 'broken_sha256', 'source_mount_mode'}


def native_adapter(path):
    """Permission-probe view of a native (non artifact-adapter) case adapter.

    Only what the probe needs: the candidate container image/limits, path rules, Broken archive
    digest and mount mode. It runs nothing from the adapter and has no public dependency mounts.
    """
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or not _NATIVE_KEYS <= data.keys():
        raise ValueError('The native adapter lacks the fields the permission probe binds')
    image = data['runtime_image']
    if not isinstance(image, str) or not re.fullmatch(r'[^@\s]+@sha256:[0-9a-f]{64}', image):
        raise ValueError('The native adapter image must be digest pinned')
    if (data['source_mount_mode'] not in ('readonly', 'writable')
            or not re.fullmatch(r'[0-9a-f]{64}', str(data['broken_sha256']))):
        raise ValueError('The native adapter mount mode or Broken digest is malformed')
    return SimpleNamespace(
        case_id=data['case_id'], patchable_paths=tuple(data['patchable_paths']),
        forbidden_paths=tuple(data['forbidden_paths']), image=image, image_digest=image.split('@', 1)[1],
        timeout_seconds=int(data['timeouts_seconds']['build']), resources=dict(data['resources']),
        broken_archive=data['broken_archive'], broken_sha256=data['broken_sha256'],
        source_mount_mode=data['source_mount_mode'], public_mounts=(), adapter_path=path.resolve())


def tools():
    plan=json.loads(Path(sys.argv[1]).read_bytes())
    entry=Path(plan['argv'][1]).resolve(strict=True)
    adapter_path=Path(plan['adapter_path']).resolve(strict=True)
    sys.path.insert(0,str(entry.parent))
    from scorer import artifact_adapter, executor, isolation, patches, model
    for module in (artifact_adapter,executor,isolation,patches,model):
        assert Path(module.__file__).resolve().is_relative_to(entry.parent/'scorer')
    if plan.get('result_contract') is None:
        return artifact_adapter.load_artifact_adapter(adapter_path), executor, isolation, patches, model
    if plan['result_contract'] != NATIVE_CONTRACT:
        raise ValueError('Unsupported score result contract')
    return native_adapter(adapter_path), executor, isolation, patches, model
