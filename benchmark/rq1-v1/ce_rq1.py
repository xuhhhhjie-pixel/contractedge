#!/usr/bin/env python3
"""Assemble and check the paper benchmark from the two pinned public releases.

No private evaluation data, answers, model client or scoring code is needed.
Use one batch per process so that its public tools have a separate import path.
"""

from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
TAG = 'contractedge-rq1-v1-20270101'
PIN = '625a3ecb9104f0e25ff2f6db52f54edf2c7238fd20fc7dfb0b6a3a3ad33384ad'
IDS = ('position', 'case_id', 'batch', 'batch_position', 'unit', 'seed', 'primary_class',
       'source_sha256', 'git_tree', 'normalized_tree_sha256')
BATCHES = (1, 2, 3)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, expected):
    require(path.is_file() and not path.is_symlink(), f'Missing or linked input {path}')
    data = path.read_bytes()
    require(digest(data) == expected, f'Unexpected SHA-256 for {path}')
    return data


def read_base(source):
    # Import a fresh instance after verifying its bytes. Its catalog still checks
    # the original lock, tool files, Git trees, release tag and asset checksums.
    path = HERE.parent / source['module']
    require(not path.parent.is_symlink(), 'Linked base release')
    code = pinned(path, source['module_sha256'])
    spec = importlib.util.spec_from_file_location('base_' + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    exec(compile(code, str(path), 'exec'), module.__dict__)
    require(module.LOCK_SHA256 == source['index_sha256'] and module.RELEASE == source['tag'],
            'Base release mismatch')
    lock, rows = module.catalog()
    require([b['batch'] for b in lock['batches']] == source['batches'], 'Batch mapping mismatch')
    return module, lock, rows


def replacements(row, change):
    """Return the two checked public files for one changed case."""
    cid, name = row['case_id'], change['file']
    require(name in ('requirement.md', 'task.yaml')
            and row['source_sha256'] == change['source_sha256']
            and row['task_manifest_sha256'] == change['task_manifest_sha256'],
            f'Wrong base for {cid}')
    folder = HERE / 'changes' / cid
    require(not folder.parent.is_symlink() and not folder.is_symlink(), 'Linked change set')
    statement = pinned(folder / name, change['field_sha256'])
    index = pinned(folder / 'manifest.json', change['revised_manifest_sha256'])
    files = {k: m['sha256'] for k, m in row['files'].items() if k != 'manifest.json'}
    require(name in files and files[name] != digest(statement), f'Invalid edit for {cid}')
    files[name] = digest(statement)
    manifest = json.loads(index)
    require(manifest['case_id'] == cid and manifest['file_sha256'] == files
            and sorted(manifest['files']) == sorted(files)
            and manifest['source_sha256'] == row['source_sha256'] == files['source.tar.gz'],
            f'Unexpected change outside the requirement for {cid}')
    return {name: statement, 'manifest.json': index}


def revise(row, change):
    updated = copy.deepcopy(row)
    delta = replacements(row, change)
    for name, content in delta.items():
        updated['files'][name].update(bytes=len(content), sha256=digest(content))
    updated['task_manifest_sha256'] = change['revised_manifest_sha256']
    original = row['requirement']
    extra = change['addendum']
    if change['file'] == 'requirement.md':
        text = original.rstrip() + '\n\n' + extra + '\n'
        require(delta['requirement.md'] == text.encode(), 'Markdown requirement differs')
    else:
        text = original + '\n\n' + extra
        # Only the amended inline tasks use a JSON scalar on one YAML line.
        lines = [s for s in delta['task.yaml'].decode().splitlines() if s.startswith('requirement: ')]
        require(len(lines) == 1 and json.loads(lines[0].split(': ', 1)[1]) == text,
                'Inline requirement differs')
    updated['requirement'] = text
    return updated


def catalog():
    meta = json.loads(pinned(HERE / 'release.json', PIN))
    require(meta['schema'] == 'contractedge.public.rq1.v1' and meta['tag'] == TAG
            and meta['case_count'] == 150, 'Wrong public release')
    rows = [json.loads(s) for s in pinned(HERE / 'cases.jsonl', meta['cases_sha256']).splitlines()]
    require(len(rows) == len({r['case_id'] for r in rows}) == 150, 'Bad roster')
    batches, seen = {}, []
    for source in meta['sources']:
        tool, base, old = read_base(source)
        require(base['dataset_commit'] == meta['lineage']
                and base['roster_sha256'] == meta['original_roster_sha256'], 'Wrong starting roster')
        current = []
        for r in old:
            cid = r['case_id']
            v = revise(r, meta['changes'][cid]) if cid in meta['changes'] else r
            identity = {k: v[k] for k in IDS}
            identity.update(base_task_sha256=r['task_manifest_sha256'],
                            task_manifest_sha256=v['task_manifest_sha256'],
                            requirement_sha256=digest(v['requirement'].encode()))
            require(r['position'] == len(seen) + 1 and identity == rows[len(seen)],
                    f'Wrong task identity, order or seed for {cid}')
            current.append(v)
            seen.append(cid)
        for pos, batch in enumerate(source['batches']):
            # Batches 1 and 2 share a legacy module. Keep the label switch
            # local to one batch, including in multi-batch Python callers.
            per_batch = read_base(source)[0] if pos else tool
            require(batch not in batches, 'Overlapping base releases')
            batches[batch] = (per_batch, base, [r for r in old if r['batch'] == batch],
                              [r for r in current if r['batch'] == batch])
    changed = [r['position'] for r in rows if r['base_task_sha256'] != r['task_manifest_sha256']]
    require(tuple(batches) == BATCHES and len(seen) == 150 and set(meta['changes']) <= set(seen)
            and len(meta['changes']) == 5 and changed == [48, 58, 81, 103, 127]
            and all(len(b[3]) == 50 for b in batches.values()), 'Wrong release coverage')
    return meta, batches


def for_release(tool):
    # These two constants label jobs, workspace metadata and handoffs. The
    # download URL still points at the original assets, already pinned above.
    tool.RELEASE, tool.LOCK_SHA256 = TAG, PIN


def write_plan(tool, folder, rows):
    for rel, text in tool.generated(rows).items():
        tool.write_new(tool.local(folder, rel), text)


def overlay(tool, stage, original, changes):
    for row in original:
        cid = row['case_id']
        if cid not in changes:
            continue
        directory = tool.local(stage / 'public', row['task_path'])
        for name, content in replacements(row, changes[cid]).items():
            target = tool.local(directory, name)
            before = row['files'][name]
            tool.check_file(target, before['sha256'], before['bytes'])
            # Only touch private, newly created staging files.
            target.unlink()
            with target.open('xb') as stream:
                stream.write(content)
            target.chmod(before['mode'])


def install(tool, lock, old, rows, changes, root, cache, base_root, offline):
    batch = rows[0]['batch']
    target = tool.local(root, f'batch-{batch}')
    require(not target.exists(), 'Use a new destination or run verify on an existing installation')
    require(base_root is None or (not root.is_relative_to(base_root)
            and not base_root.is_relative_to(root)), 'Use disjoint source and destination roots')
    with tempfile.TemporaryDirectory(dir=root, prefix='.install-rq1-') as tmp:
        stage = Path(tmp) / target.name
        stage.mkdir()
        if base_root is None:
            for obj in lock['archives']:
                if obj['batch'] == batch:
                    archive = tool.download(obj, cache, offline)
                    tool.expand(archive, stage / 'public', [r for r in old if r['asset'] == obj['name']])
        else:
            src = tool.local(base_root, target.name)
            tool.check_batch(src, old)
            for r in old:
                for name, info in r['files'].items():
                    rel = 'public/' + r['task_path'] + '/' + name
                    output = tool.local(stage, rel)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(tool.local(src, rel), output)
                    output.chmod(info['mode'])
        write_plan(tool, stage, old)
        tool.check_batch(stage, old)
        overlay(tool, stage, old, changes)
        for rel in tool.generated(old):
            tool.local(stage, rel).unlink()
        for_release(tool)
        write_plan(tool, stage, rows)
        tool.check_batch(stage, rows)
        require(not target.exists() and not target.is_symlink(), 'Destination changed')
        stage.rename(target)


def cache_location(root, cache):
    # A cache lock must never alias the installation lock. Refuse to put
    # mutable archives into an installed task, output or tool directory.
    if cache.is_relative_to(root):
        require(cache.is_relative_to(root / 'cache'), 'Use ROOT/cache or a separate cache')
    require(not root.is_relative_to(cache), 'Keep the destination out of the cache')
    for name in ('.ce100.lock', '.ce3.lock'):
        entry = cache / name
        if entry.exists() or entry.is_symlink():
            require(entry.is_file() and not entry.is_symlink() and entry.stat().st_nlink == 1,
                    'Unsafe cache lock')


def get_images(tool, lock, rows, cache, offline):
    for image in tool.selected_images(lock, rows):
        tool.check_image_archive(tool.download(image, cache, offline), image)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'fetch', 'apply', 'verify', 'smoke', 'prepare',
                                            'collect', 'audit', 'public', 'fetch-images',
                                            'check-images', 'load-images'])
    parser.add_argument('--batch', type=int, choices=BATCHES)
    parser.add_argument('--root', type=Path, default=Path('datasets') / TAG)
    parser.add_argument('--base', type=Path, help='Existing unmodified legacy installation for apply')
    parser.add_argument('--cache', type=Path, help='Reuse a legacy cache of tar files')
    parser.add_argument('--offline', action='store_true', help='Do not download missing archives')
    parser.add_argument('--images', action='store_true', help='Also fetch or verify original OCI archives')
    parser.add_argument('--case')
    parser.add_argument('--method', choices=['swe-agent', 'openhands-codeact'])
    parser.add_argument('--patch', type=Path, help='External method patch for collect')
    parser.add_argument('--output', type=Path, help='Fresh directory for public observations')
    args = parser.parse_args()
    cmd = args.command
    require(cmd == 'plan' or args.batch, 'Specify --batch 1, 2 or 3')
    require((cmd == 'apply') == bool(args.base), 'Provide --base only for apply')
    require(not args.images or cmd in ('fetch', 'verify'), '--images is only for fetch and verify')
    require(not args.offline or cmd in ('fetch', 'fetch-images'), 'Unexpected --offline')
    require(not args.cache or cmd in ('fetch', 'fetch-images', 'load-images')
            or (cmd == 'verify' and args.images), 'Unexpected --cache')
    require(not args.patch or cmd == 'collect', '--patch is only for collect')
    require((cmd == 'public') == bool(args.output), 'Provide --output only for public')
    require(not args.case or cmd in ('smoke', 'prepare', 'public', 'collect', 'audit'), 'Whole batch required')
    require(not args.method or cmd in ('smoke', 'prepare', 'public', 'collect', 'audit'), 'Unexpected method')
    meta, batches = catalog()
    if cmd == 'plan':
        for batch, (tool, lock, _, rows) in batches.items():
            if args.batch and batch != args.batch:
                continue
            tool.report(tag=TAG, release_sha256=PIN, batch=batch, cases=len(rows),
                        by_track=dict(collections.Counter(r['primary_class'] for r in rows)),
                        files=sum(len(r['files']) for r in rows),
                        amended=[r['position'] for r in rows if r['case_id'] in meta['changes']],
                        archives_bytes=sum(a['bytes'] for a in lock['archives'] if a['batch'] == batch))
        return
    tool, lock, original, rows = batches[args.batch]
    root = args.root.expanduser().resolve()
    cache = (args.cache or root / 'cache').expanduser().resolve()
    base = args.base.expanduser().resolve(strict=True) if args.base else None
    if cmd in ('fetch', 'fetch-images', 'load-images') or (cmd == 'verify' and args.images):
        cache_location(root, cache)
    if cmd == 'fetch-images':
        with tool.mutex(cache):
            get_images(tool, lock, rows, cache, args.offline)
        tool.report(status='IMAGES_VERIFIED', tag=TAG, batch=args.batch,
                    count=len(tool.selected_images(lock, rows)))
        return
    if cmd in ('fetch', 'apply'):
        require(base is None or (not root.is_relative_to(base) and not base.is_relative_to(root)),
                'Use disjoint source and destination roots')
        root.mkdir(parents=True, exist_ok=True)
        with tool.mutex(tool.local(root, '.install')):
            require(not tool.local(root, f'batch-{args.batch}').exists(),
                    'Use a new destination or run verify on an existing installation')
            if cmd == 'fetch':
                with tool.mutex(cache):
                    if args.images:
                        get_images(tool, lock, rows, cache, args.offline)
                    install(tool, lock, original, rows, meta['changes'], root, cache, None, args.offline)
            else:
                install(tool, lock, original, rows, meta['changes'], root, cache, base, True)
        tool.report(status='INSTALLED', tag=TAG, batch=args.batch, cases=len(rows))
        return
    for_release(tool)
    if cmd in ('load-images', 'check-images'):
        tool.images_action(lock, rows, cache, cmd == 'load-images')
        return
    if cmd == 'verify':
        tool.check_batch(tool.local(root, f'batch-{args.batch}'), rows)
        if args.images:
            for image in tool.selected_images(lock, rows):
                tool.check_image_archive(tool.local(cache, image['name']), image)
        tool.report(status='VERIFIED', tag=TAG, release_sha256=PIN, batch=args.batch,
                    cases=len(rows), images_checked=args.images)
        return
    for key in list(os.environ):
        if key.startswith('GIT_'):
            del os.environ[key]
    os.environ.update(tool.git_env())
    sys.path.insert(0, str(tool.TOOLS))
    chosen = [r for r in rows if not args.case or r['case_id'] == args.case]
    require(chosen, 'Unknown case in this batch')
    if cmd == 'smoke':
        tool.smoke(root, chosen, [args.method] if args.method else list(tool.METHODS))
        return
    require(args.method, 'Specify --method')
    if cmd == 'audit':
        tool.audit(root, chosen, args.method)
        return
    require(args.case, 'Specify --case')
    row, = chosen
    with tool.mutex(tool.local(root, f"locks/{args.method}/{row['case_id']}")):
        if cmd == 'prepare':
            tool.prepare(root, row, args.method)
        elif cmd == 'collect':
            tool.collect(root, row, args.method, args.patch)
        else:
            tool.observe(root, row, args.method, args.output.resolve())


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, tarfile.TarError) as exc:
        sys.exit(f'ce_rq1: {exc}')
