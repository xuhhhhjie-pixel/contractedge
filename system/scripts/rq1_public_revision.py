"""Project a pinned set of public requirements for an independent RQ1 review.

The input roots and the installed release remain read-only. This command has
no scoring, registration, approval or model entry point.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil

import yaml


SCHEMA = 'contractedge.rq1.public-revision.v1'
SYSTEM = Path(__file__).resolve().parents[1]


def parse(data: bytes) -> dict:
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError('Duplicate JSON field')
            out[key] = value
        return out

    value = json.loads(data, object_pairs_hook=unique)
    if type(value) is not dict:
        raise ValueError('Expected JSON object')
    return value


def read_inputs() -> tuple[dict, dict]:
    return (parse((SYSTEM / 'release/main140_cases.json').read_bytes()),
            parse((SYSTEM / 'configs/rq1-public-revision-v1.json').read_bytes()))


def encode(data: dict) -> bytes:
    return (json.dumps(data, sort_keys=True, separators=(',', ':')) + '\n').encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parts(name: str) -> tuple[str, ...]:
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name or '..' in path.parts
            or '\\' in name or ':' in name or '\0' in name):
        raise ValueError(f'Unsafe member name {name!r}')
    return path.parts


def member(root: Path, name: str) -> Path:
    source = root
    for step in parts(name):
        source = source / step
        if source.is_symlink():
            raise ValueError(f'Symlink in public input {name}')
    if not source.is_file():
        raise ValueError(f'Missing regular file {name}')
    return source


def write(target: Path, data: bytes) -> None:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(data)


def copy_checked(source: Path, destination: Path, expected: str) -> None:
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    actual = hashlib.sha256()
    with source.open('rb') as src, destination.open('xb') as dst:
        for block in iter(lambda: src.read(1 << 20), b''):
            actual.update(block)
            dst.write(block)
    if actual.hexdigest() != expected:
        raise ValueError(f'Public input changed at {source.name}')


def extend(task: dict, name: str, content: bytes, extra: str) -> bytes:
    if task.get('source_archive') != 'source.tar.gz' or not extra.strip():
        raise ValueError('Unexpected source archive or empty addendum')
    if name == 'requirement.md' and task.get('requirement_file') == name and 'requirement' not in task:
        return (content.decode('utf-8').rstrip() + '\n\n' + extra + '\n').encode()
    if name != 'task.yaml' or 'requirement_file' in task or type(task.get('requirement')) is not str:
        raise ValueError('Unsupported requirement location')
    # Preserve every unrelated byte and verify the structure after re-parsing.
    updated = task['requirement'] + '\n\n' + extra
    text = content.decode('utf-8')
    match = re.search(r'^requirement: [^\n]*(?:\n +[^\n]*)*\n(?=source_archive: )', text, re.M)
    if not match:
        raise ValueError('Unrecognized inline task layout')
    result = (text[:match.start()] + 'requirement: ' + json.dumps(updated) + '\n' + text[match.end():]).encode()
    if yaml.safe_load(result) != {**task, 'requirement': updated}:
        raise ValueError('Non-requirement task data changed')
    return result


def project(public: Path, output: Path, case: str, entry: dict, spec: dict) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', case):
        raise ValueError('Bad case identifier')
    for key in ('task_manifest_sha256', 'source_sha256'):
        if entry[key] != spec[key]:
            raise ValueError(f'{case} is outside the target revision')
    root = 'benchmarks/' + case + '/'
    row = {'case_id': case, 'primary_class': entry['track'], 'task_path': 'task',
           'source_sha256': entry['source_sha256'], 'task_manifest_sha256': entry['task_manifest_sha256']}
    if member(public, root + 'manifest.jsonl').read_bytes() != encode(row):
        raise ValueError(f'{case} member identity mismatch')
    data = member(public, root + 'task/manifest.json').read_bytes()
    if digest(data) != entry['task_manifest_sha256']:
        raise ValueError(f'{case} task identity mismatch')
    manifest = parse(data)
    files = manifest['files']
    hashes = manifest['file_sha256']
    field = spec['file']
    if (manifest['case_id'] != case or manifest['source_sha256'] != entry['source_sha256']
            or manifest['schema_version'] != 'contractedge.method_task_manifest.v1'
            or type(files) is not list or type(hashes) is not dict
            or sorted(files) != sorted(hashes) or 'manifest.json' in files
            or hashes.get('source.tar.gz') != entry['source_sha256']
            or field not in ('task.yaml', 'requirement.md') or field not in files or 'task.yaml' not in files):
        raise ValueError('Unexpected task layout or source identity')
    overlay = entry.get('overlay_files', {})
    if any(key not in {field, 'manifest.json'} or val != (
            digest(data) if key == 'manifest.json' else hashes[field]) for key, val in overlay.items()):
        raise ValueError('Prior overlay identity mismatch')
    content = {}
    for name in files:
        parts(name)
        source = member(public, root + 'task/' + name)
        if name in {'task.yaml', field}:
            content[name] = source.read_bytes()
            if digest(content[name]) != hashes[name]:
                raise ValueError(f'{case} task text mismatch')
        else:
            copy_checked(source, output / root / 'task' / name, hashes[name])
    task = yaml.safe_load(content['task.yaml'])
    revised = extend(task, field, content[field], spec['addendum'])
    old = hashes[field]
    hashes[field] = digest(revised)
    content[field] = revised
    for name, payload in content.items():
        write(output / root / 'task' / name, payload)
    updated = encode(manifest)
    pin = digest(updated)
    if old == hashes[field] or pin != spec['revised_manifest_sha256']:
        raise ValueError(f'Unexpected output bytes for {case}')
    for key in overlay:
        overlay[key] = pin if key == 'manifest.json' else hashes[field]
    entry['task_manifest_sha256'] = row['task_manifest_sha256'] = pin
    write(output / root / 'task/manifest.json', updated)
    write(output / root / 'manifest.jsonl', encode(row))
    return {'case_id': case, 'source_sha256': entry['source_sha256'], 'file': field,
            'before': digest(data), 'after': pin, 'old_file': old, 'new_file': hashes[field],
            'member_sha256': digest(encode(row)), 'file_count': len(files)}


def build(public: Path, output: Path, index: dict, spec: dict) -> dict:
    public = public.resolve(strict=True)
    if (spec['schema'] != SCHEMA or spec['dataset_commit'] != index['dataset_commit']
            or not spec['changes'] or not set(spec['changes']) <= set(index['cases'])):
        raise ValueError('Unexpected dataset or revision')
    if output.is_symlink() or output.resolve().is_relative_to(public):
        raise ValueError('Use an independent output root')
    # mkdir is exclusive. Only the directory successfully created here is ours.
    output.mkdir(mode=0o700)
    try:
        projected = copy.deepcopy(index)
        changes = [project(public, output, key, projected['cases'][key], spec['changes'][key])
                   for key in sorted(spec['changes'])]
        data = encode(projected)
        write(output / 'main140_cases.json', data)
        result = {'schema': SCHEMA, 'dataset_commit': index['dataset_commit'],
                  'formal_ready': False, 'scope': 'review-only-public-delta',
                  'base_index_canonical_sha256': digest(encode(index)),
                  'spec_canonical_sha256': digest(encode(spec)), 'projected_index_sha256': digest(data),
                  'changes': changes}
        write(output / 'revision.json', encode(result))
        return result
    except BaseException:
        shutil.rmtree(output)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-root', type=Path, required=True, help='Parent of benchmarks/')
    parser.add_argument('--output', type=Path, required=True, help='New private directory outside the input tree')
    args = parser.parse_args()
    receipt = build(args.public_root, args.output, *read_inputs())
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
