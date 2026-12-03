"""Install one public-only case from an already available frozen release member."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

from contractedge.dataset.benchmark import checked_public_file, confined, file_sha
from contractedge.execution import rebuilt_public

from assets import PARSER, prepare_parser, read
from benchmark_index import REBUILT, case_index, member_wire, projected_json, projected_manifest
from live import private


def stage(root, case_id, directory, overlay=None, rebuilt_dependencies=None):
    if rebuilt_dependencies is not None:
        return stage_rebuilt(root, case_id, directory, rebuilt_dependencies)
    entry = case_index()[case_id]
    replacements = entry.get('overlay_files', {})
    if overlay is not None and not replacements:
        raise ValueError('No published overlay is registered for this case')
    for name, digest in replacements.items() if overlay is not None else ():
        if file_sha(confined(overlay, name)) != digest:
            raise ValueError(f'Published overlay file differs: {name}')
    manifest_path = confined(overlay if overlay is not None else directory, 'manifest.json')
    if file_sha(manifest_path) != entry['task_manifest_sha256']:
        raise ValueError('Input task manifest differs from GitHub main')
    manifest = read(manifest_path)
    if manifest['case_id'] != case_id or manifest['source_sha256'] != entry['source_sha256']:
        raise ValueError('Input archive identity differs from GitHub main')
    if len(manifest['files']) != len(set(manifest['files'])) or set(manifest['files']) != set(manifest['file_sha256']):
        raise ValueError('Invalid public manifest file membership')
    if manifest['file_sha256'].get('source.tar.gz') != entry['source_sha256']:
        raise ValueError('Broken is not bound to the task manifest')
    files = {name: checked_public_file(overlay if overlay is not None and name in replacements else directory,
                                      manifest, name) for name in manifest['files']}
    target = private(root) / 'benchmarks' / case_id
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    size = sum(path.stat().st_size for path in files.values())
    usage = os.statvfs(target.parent)
    if usage.f_bavail * usage.f_frsize < size + 2 * 1024**3:
        raise ValueError('Insufficient staging headroom')
    with tempfile.TemporaryDirectory(prefix='public-stage-', dir=target.parent) as scratch:
        bundle = Path(scratch) / 'bundle'
        task = bundle / 'task'
        task.mkdir(parents=True, mode=0o700)
        for name, source in files.items():
            path = task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)
            if file_sha(path) != manifest['file_sha256'][name]:
                raise ValueError(f'Public file changed while staging: {name}')
        shutil.copy2(manifest_path, task / 'manifest.json')
        if file_sha(task/'manifest.json') != entry['task_manifest_sha256']:
            raise ValueError('Public manifest changed while staging')
        (bundle / 'manifest.jsonl').write_bytes(member_wire(case_id, entry))
        target.mkdir(mode=0o700)
        bundle.rename(target)
    return target


def stage_rebuilt(root, case_id, directory, dependencies):
    pin = read(REBUILT)[case_id]
    original = confined(directory, 'manifest.json')
    projection = rebuilt_public.project(original, pin)
    target = private(root) / 'benchmarks' / case_id
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    files = dict(projection['files'])
    with tempfile.TemporaryDirectory(prefix='public-stage-', dir=target.parent) as scratch:
        bundle = Path(scratch)/'bundle'
        task = bundle/'task'
        task.mkdir(mode=0o700, parents=True)
        for name, digest in projection['files'].items():
            plain = Path(name)
            source = (original if name == rebuilt_public.ORIGINAL
                      else confined(dependencies, plain.name) if plain.parts[0] == 'dependencies'
                      else confined(directory, name))
            if file_sha(source) != digest:
                raise ValueError(f'Published rebuilt file differs: {name}')
            path = task/name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)
            if file_sha(path) != digest:
                raise ValueError(f'Published rebuilt file changed while staging: {name}')
        for name, data in [('task.yaml', projection['task']), ('environment.json', projection['runtime'])]:
            body = projected_json(data)
            (task/name).write_bytes(body)
            files[name] = hashlib.sha256(body).hexdigest()
        manifest = projected_json(projected_manifest(case_id, pin, files))
        (task/'manifest.json').write_bytes(manifest)
        registration = {**case_index()[case_id], 'task_manifest_sha256': hashlib.sha256(manifest).hexdigest()}
        (bundle/'manifest.jsonl').write_bytes(member_wire(case_id, registration))
        target.mkdir(mode=0o700)
        bundle.rename(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--case', choices=case_index(), required=True)
    parser.add_argument('--task-dir', type=Path, required=True)
    parser.add_argument('--overlay-dir', type=Path)
    parser.add_argument('--rebuilt-dependencies', type=Path)
    parser.add_argument('--parser-source', type=Path, help='Existing verified offline M2 parser binary')
    args = parser.parse_args()
    if args.overlay_dir and args.rebuilt_dependencies:
        parser.error('Use only the published layout for the selected case')
    if args.parser_source is not None:
        source = args.parser_source.resolve(strict=True)
        if source.name != PARSER or not source.is_file():
            parser.error('Use the registered offline Go parser binary')
        prepare_parser(private(args.root), download=False, cache=source.parent)
    print(stage(args.root, args.case, args.task_dir, args.overlay_dir, args.rebuilt_dependencies))


if __name__ == '__main__':
    main()
