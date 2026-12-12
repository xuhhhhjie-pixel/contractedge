"""Select only the adapter/tooling bound by a post-seal score freeze."""
from pathlib import Path
from types import SimpleNamespace
import json
import re
import sys
import tarfile

NATIVE_CONTRACT = 'contractedge.case_score.v2'
RELEASE_ROUTE_SCHEMAS = frozenset({
    'contractedge.native_release_score_route.v1',
    'contractedge.category_release_score_route.v1',
})
_NATIVE_KEYS = {'case_id', 'patchable_paths', 'forbidden_paths', 'runtime_image', 'resources',
                'timeouts_seconds', 'broken_archive', 'broken_sha256', 'source_mount_mode'}


def native_adapter(path, data=None):
    """Permission-probe view of a native (non artifact-adapter) case adapter.

    Only what the probe needs: the candidate container image/limits, path rules, Broken archive
    digest and mount mode. It runs nothing from the adapter and has no public dependency mounts.
    """
    if data is None:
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
        source_mount_mode=data['source_mount_mode'], public_mounts=tuple(data.get('public_mounts', ())),
        adapter_path=path.resolve())


def locked_category_modes(root, adapter_record, files):
    binding_path = (root/adapter_record['binding']['path']).resolve(strict=True)
    if not binding_path.is_relative_to(root) or files.get(str(binding_path)) != adapter_record['binding']['sha256']:
        raise ValueError('Category mode source is outside the frozen binding')
    binding = json.loads(binding_path.read_bytes())
    source = (binding_path.parent/binding['public']['name']).resolve(strict=True)
    if source.parent != binding_path.parent or files.get(str(source)) != binding['public']['sha256']:
        raise ValueError('Category mode source archive is not frozen')
    from contractedge.dataset.benchmark import file_sha
    if file_sha(binding_path) != adapter_record['binding']['sha256'] or file_sha(source) != binding['public']['sha256']:
        raise ValueError('Category mode source differs from its frozen assets')
    with tarfile.open(source, 'r:gz') as archive:
        member = archive.getmember(binding['manifest']['name'])
        if not member.isfile() or member.size > 1024**2:
            raise ValueError('Invalid category mode manifest')
        raw = archive.extractfile(member).read()
    from hashlib import sha256
    if sha256(raw).hexdigest() != binding['manifest']['sha256']:
        raise ValueError('Category mode manifest digest differs')
    metadata = json.loads(raw)
    if metadata['case_id'] != adapter_record['case_id'] or metadata['version'] != adapter_record['version']:
        raise ValueError('Category mode manifest belongs to another route')
    return metadata.get('source_file_mode_overrides', {})


def tools():
    plan=json.loads(Path(sys.argv[1]).read_bytes())
    entry=Path(plan['argv'][1]).resolve(strict=True)
    adapter_path=Path(plan['adapter_path']).resolve(strict=True)
    sys.path.insert(0,str(entry.parent))
    from scorer import executor, isolation, patches, model
    for module in (executor, isolation, patches, model):
        if not Path(module.__file__).resolve().is_relative_to(entry.parent/'scorer'):
            raise ValueError('The permission tool does not resolve to its bound scorer root')
    adapter_record = json.loads(adapter_path.read_bytes())
    if adapter_record.get('schema_version') in RELEASE_ROUTE_SCHEMAS:
        permissions = {**adapter_record['permission'], 'case_id': adapter_record['case_id']}
        if (permissions['case_id'] != plan['case_id']
                or permissions['broken_sha256'] != plan['broken']['sha256']
                or permissions['source_mount_mode'] != plan['source_mount_mode']
                or permissions['resources'] != plan['resources']):
            raise ValueError('The score route permission view differs from the frozen binding')
        mount_index = adapter_path
        if permissions.get('public_mounts'):
            # Mount names are relative to the upstream adapter's bound asset
            # directory. Require every archive to appear in the frozen files.
            from native_release_score import checked_asset
            root = Path(plan['argv'][3]).resolve(strict=True)
            mount_index = checked_asset(root, adapter_record['native_adapter'])
            for mount in permissions['public_mounts']:
                archive = checked_asset(mount_index.parent, {'path': mount['archive'], 'sha256': mount['sha256']})
                if (mount.get('writable') is not False
                        or plan['files'].get(str(archive)) != mount['sha256']):
                    raise ValueError('Native permission probe mount is not a bound read-only archive')
        view = native_adapter(mount_index, permissions)
        view.image = view.image.split('@', 1)[0]
        if adapter_record['schema_version'] == 'contractedge.category_release_score_route.v1':
            view.source_file_mode_overrides = locked_category_modes(Path(plan['argv'][3]).resolve(strict=True),
                                                                    adapter_record, plan['files'])
        return view, executor, isolation, patches, model
    if plan.get('result_contract') is None:
        from scorer import artifact_adapter
        if not Path(artifact_adapter.__file__).resolve().is_relative_to(entry.parent/'scorer'):
            raise ValueError('The artifact adapter does not resolve to its bound scorer root')
        return artifact_adapter.load_artifact_adapter(adapter_path), executor, isolation, patches, model
    if plan['result_contract'] != NATIVE_CONTRACT:
        raise ValueError('Unsupported score result contract')
    return native_adapter(adapter_path, {**adapter_record, 'public_mounts': ()}), executor, isolation, patches, model
