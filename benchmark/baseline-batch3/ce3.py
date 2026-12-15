#!/usr/bin/env python3
"""Fetch batch 3 (positions 101-150), prepare clean workspaces and collect patches."""
from __future__ import annotations

import argparse
import collections
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
TOOLS = HERE / 'tools'
RELEASE = 'baseline-batch3-public-20261215'
REPO = 'xuhhhhjie-pixel/contractedge'
URL = f'https://github.com/{REPO}/releases/download/{RELEASE}/'
LOCK_SHA256 = '0063d9df101b1def96027c8fcac06611392a79f3f870cb423e8d57b008f4eb6a'
TOOL_SHA256 = '1cec809cddb9c620f4c3637a69411fa5a12aeec85665c5626bf97e6499b3711c'
TREE_SHA256 = '819bb1e13a6a7ee0ed838d1bdc3158d67dc93bf9dbe52c4bd1081bfd331cae6a'
METHODS = ('swe-agent', 'openhands-codeact')
CHUNK = 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def wire(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')) + '\n'


def report(**fields):
    print(wire(fields), end='', flush=True)


def read(p):
    return json.loads(p.read_bytes())


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(CHUNK), b''):
            h.update(block)
    return h.hexdigest()


def check_file(path, pin, size=None):
    require(path.is_file() and not path.is_symlink(), f'Missing or linked file: {path}')
    if size is not None:
        require(path.stat().st_size == size, f'Size mismatch: {path}')
    require(sha(path) == pin, f'SHA-256 mismatch: {path}')


def clean_path(text):
    p = PurePosixPath(text)
    require(bool(p.parts) and not p.is_absolute() and text == p.as_posix()
            and '..' not in p.parts and '\\' not in text and '\0' not in text,
            f'Invalid relative path: {text!r}')
    return p


def local(parent, text):
    p = parent
    for part in clean_path(text).parts:
        p = p / part
        require(not p.is_symlink(), f'Unexpected link: {p}')
    return p


def write_new(path, body):
    with path.open('x', encoding='utf-8', newline='\n') as f:
        f.write(body)


def catalog():
    check_file(HERE / 'release.json', LOCK_SHA256)
    lock = read(HERE / 'release.json')
    require(lock['public_inputs_only'] is True and lock['tag'] == RELEASE, 'Release mismatch')
    check_file(HERE / 'index-differences.json', lock['differences_sha256'])
    check_file(HERE / 'public-tools.json', TOOL_SHA256)
    check_file(HERE / 'source-trees.json', TREE_SHA256)
    trees = read(HERE / 'source-trees.json')
    for rel, pin in read(HERE / 'public-tools.json')['files'].items():
        check_file(local(HERE, rel), pin)
    records = []
    for batch in lock['batches']:
        p = local(HERE, batch['path'])
        check_file(p, batch['sha256'])
        items = [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines()]
        require(len(items) == batch['count'] == 50, 'Expected 50 cases per batch')
        for i, row in enumerate(items, 1):
            require(row['batch'] == batch['batch'] and row['batch_position'] == i, 'Order mismatch')
            records.append(row)
    require(len(records) == len({r['case_id'] for r in records}) == 50, 'Missing or duplicate case')
    require(collections.Counter(r['primary_class'] for r in records)
            == {'R4': 20, 'R5': 30}, 'Track mismatch')
    require([c for a in lock['archives'] for c in a['case_ids']] == [r['case_id'] for r in records],
            'Archive order mismatch')
    require(set(trees) == {r['case_id'] for r in records}, 'Incomplete public source tree index')
    checksums = ''
    assets = {}
    for obj in lock['archives'] + lock['images']:
        n = obj['name']
        require(n == clean_path(n).name and n not in assets, 'Duplicate or invalid asset')
        assets[n] = obj
        checksums += f"{obj['sha256']}  {n}\n"
    require((HERE / 'SHA256SUMS').read_bytes() == checksums.encode(), 'Asset checksum list mismatch')
    require([x['batch'] for x in lock['batches']] == [3], 'Expected only batch 3')
    for pos, row in enumerate(records, 101):
        cid = row['case_id']
        require(re.fullmatch(r'[A-Za-z0-9_.-]+', cid), f'Unsafe case ID: {cid}')
        require(row['position'] == pos and row['unit'] == (pos + 1) // 2
                and row['seed'] == 2026121200 + row['unit'], f'Seed/order mismatch: {cid}')
        require(row['task_path'] == f"{row['primary_class']}/tasks/{cid}", 'Task root mismatch')
        arch = assets[row['asset']]
        require(row['batch'] == arch['batch'] and cid in arch['case_ids'], 'Wrong archive')
        require(any(row['runtime_image'] in x['references'] and row['image_id'] == x['image_id']
                    and row['batch'] in x['batches'] for x in lock['images']), f'Missing image: {cid}')
        runner_kind(row)
        row.update(trees[cid])
        require(re.fullmatch(r'[a-f0-9]{40}', row['git_tree'])
                and re.fullmatch(r'[a-f0-9]{64}', row['normalized_tree_sha256']), 'Invalid source tree')
        require(row['allowed_paths'] and row['requirement'].strip(), f'Incomplete public input: {cid}')
        for name in row['files']:
            clean_path(name)
    return lock, records


def download(asset, cache, offline=False):
    """Resume into a private .part, then verify before making bytes visible."""
    dest = local(cache, asset['name'])
    part = local(cache, dest.name + '.part')
    total, pin = asset['bytes'], asset['sha256']
    if dest.exists():
        check_file(dest, pin, total)
        return dest
    require(not offline, f'Missing from offline cache: {dest}')
    print(f"Retrieving {dest.name} ({total:,} bytes)", file=sys.stderr, flush=True)
    for attempt in range(6):
        start = part.stat().st_size if part.exists() else 0
        require(start <= total, f'Oversized partial file: {part}')
        try:
            if start < total:
                headers = {'User-Agent': 'ContractEdge-public-benchmark/1', 'Accept-Encoding': 'identity'}
                if start:
                    headers['Range'] = f'bytes={start}-'
                req = urllib.request.Request(URL + dest.name, headers=headers)
                with urllib.request.urlopen(req, timeout=120) as resp:
                    require(resp.geturl().startswith('https://'), 'Unexpected redirect')
                    if resp.status == 200:
                        start = 0
                    else:
                        require(resp.status == 206 and resp.headers.get('Content-Range')
                                == f'bytes {start}-{total-1}/{total}', 'Unexpected byte range')
                    with part.open('ab' if start else 'wb') as out:
                        while block := resp.read(CHUNK):
                            start += len(block)
                            require(start <= total, 'Download exceeds pinned size')
                            out.write(block)
                if start != total:
                    raise OSError(f'Short response ({start}/{total})')
            require(sha(part) == pin, f'Unexpected download SHA-256. Inspect and remove only {part} before retrying.')
            part.rename(dest)
            return dest
        except (OSError, http.client.HTTPException, urllib.error.URLError) as exc:
            if attempt == 5:
                raise RuntimeError(f'Cannot download {dest.name}. Rerun to resume. {exc}') from exc
            time.sleep(2 ** attempt)


def expand(archive, target, selected):
    """Only extract named regular members; reject links, duplicates, extras and omissions."""
    expected = {r['task_path'] + '/' + n: f for r in selected for n, f in r['files'].items()}
    seen = set()
    with tarfile.open(archive, 'r:') as tf:
        for member in tf:
            name = member.name
            require(member.isfile() and not member.issparse() and name in expected and name not in seen,
                    f'Unexpected archive member: {name}')
            seen.add(name)
            data = expected[name]
            require(member.size == data['bytes'] and member.mode == data['mode'], f'Bad entry: {name}')
            path = local(target, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            for parent in path.parents:
                if parent == target:
                    break
                parent.chmod(0o755)
            with tf.extractfile(member) as src, path.open('xb') as f:
                shutil.copyfileobj(src, f, CHUNK)
            path.chmod(data['mode'])
    require(seen == set(expected), f'Missing members: {sorted(set(expected)-seen)}')


def public_row(r):
    return {k: r[k] for k in ('case_id', 'primary_class', 'task_path', 'source_sha256',
                               'task_manifest_sha256', 'case_version')}


def job(r):
    record = {k: r[k] for k in ('case_id', 'position', 'batch', 'batch_position', 'unit', 'seed',
              'primary_class', 'case_version', 'requirement', 'allowed_paths', 'forbidden_paths',
              'source_sha256', 'task_manifest_sha256', 'git_tree', 'normalized_tree_sha256',
              'runtime_image', 'public_route', 'public_scenario')}
    record.update(instance_id=r['case_id'], problem_statement=r['requirement'],
                  public_task='public/' + r['task_path'], dataset_tag=RELEASE)
    return record


def generated(records):
    return {'public/manifest.jsonl': ''.join(wire(public_row(r)) for r in records),
            'jobs.jsonl': ''.join(wire(job(r)) for r in records)}


def check_one(public, r):
    cid = r['case_id']
    index = local(public, 'manifest.jsonl')
    matches = [v for v in map(json.loads, index.read_bytes().splitlines()) if v.get('case_id') == cid]
    require(matches == [public_row(r)], f'Installed manifest row differs: {cid}')
    d = local(public, r['task_path'])
    for rel, meta in r['files'].items():
        p = local(d, rel)
        check_file(p, meta['sha256'], meta['bytes'])
        require(stat.S_IMODE(p.stat().st_mode) == meta['mode'], f'File mode mismatch: {p}')
    manifest = read(d / 'manifest.json')
    require(r['files']['manifest.json']['sha256'] == r['task_manifest_sha256']
            and manifest['case_id'] == cid and manifest['source_sha256'] == r['source_sha256']
            and manifest['source_sha256'] == manifest['file_sha256']['source.tar.gz'],
            f'Broken/manifest mismatch: {cid}')
    require(sorted(manifest['files']) == sorted(manifest['file_sha256'])
            and manifest['file_sha256'] == {k: v['sha256'] for k, v in r['files'].items()
                                            if k != 'manifest.json'}, f'Public allowlist mismatch: {cid}')
    config = read(local(d, r['runtime_config']))
    require(config['runtime_image'] == r['runtime_image'], f'Wrong runtime image: {cid}')
    for mount in config.get('public_mounts', []):
        require(manifest['file_sha256'][mount['archive']] == mount['sha256'], f'Bad mount: {cid}')
    for dep in config.get('dependency_archives', []):
        require(dep['archive'] in manifest['files'], f'Missing dependency: {cid}')
    runner = r['dedicated_runner']
    if runner:
        entry = local(HERE, runner)
        data = read(entry.parent / 'manifest.json')
        require(data['case_id'] == cid and data['entry'] == entry.name
                and data['private_materials_included'] is False, f'Wrong dedicated runner: {cid}')
        for rel, digest in data['files_sha256'].items():
            check_file(local(entry.parent, rel), digest)
    return d


def check_batch(folder, rows):
    require(folder.is_dir() and not folder.is_symlink(), f'Missing batch: {folder}')
    index = generated(rows)
    for path, text in index.items():
        require(local(folder, path).read_bytes() == text.encode(), 'Invalid plan: ' + path)
    allowed = set(index)
    for r in rows:
        check_one(folder / 'public', r)
        allowed.update('public/' + r['task_path'] + '/' + n for n in r['files'])
    for p in folder.rglob('*'):
        require(not p.is_symlink() and (p.is_dir() or (p.is_file()
                and p.relative_to(folder).as_posix() in allowed)), f'Unexpected file: {p}')


def selected_images(lock, rows):
    ids = {r['image_id'] for r in rows}
    return [img for img in lock['images'] if img['image_id'] in ids]


def check_image_archive(p, image):
    check_file(p, image['sha256'], image['bytes'])
    digest = image['image_id'].split(':')[1]
    with tarfile.open(p, 'r:') as tf:
        names = set(tf.getnames())
        require({'index.json', 'oci-layout', 'blobs/sha256/' + digest} <= names,
                f'OCI identity absent: {p}')


@contextlib.contextmanager
def mutex(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with local(directory, '.ce3.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def install(root, cache, selected, lock, fetch, offline, images):
    for b in sorted({row['batch'] for row in selected}):
        rows = [row for row in selected if row['batch'] == b]
        folder = local(root, f'batch-{b}')
        if fetch and not folder.exists():
            with tempfile.TemporaryDirectory(dir=root, prefix=f'.prepare-{b}-') as scratch:
                staging = Path(scratch) / folder.name
                staging.mkdir()
                for obj in lock['archives']:
                    if obj['batch'] != b:
                        continue
                    records = [row for row in rows if row['asset'] == obj['name']]
                    packed = download(obj, cache, offline)
                    expand(packed, staging / 'public', records)
                for name, data in generated(rows).items():
                    write_new(staging / name, data)
                check_batch(staging, rows)
                staging.rename(folder)
        else:
            check_batch(folder, rows)
        report(status='PUBLIC_INPUTS_VERIFIED', batch=b, cases=len(rows),
               files=sum(len(x['files']) for x in rows), jobs=str(folder / 'jobs.jsonl'))
    if images:
        needed = selected_images(lock, selected)
        for img in needed:
            p = download(img, cache, offline) if fetch else local(cache, img['name'])
            check_image_archive(p, img)
        report(status='IMAGE_ARCHIVES_VERIFIED', images=len(needed), loaded=False)


def git_env():
    # Do not inherit alternates, hooks, user filters, credentials or signing options.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0',
               GIT_ATTR_NOSYSTEM='1', GIT_DEFAULT_HASH='sha1', GIT_CONFIG_COUNT='4', GIT_CONFIG_KEY_0='core.hooksPath', GIT_CONFIG_VALUE_0=os.devnull,
               GIT_CONFIG_KEY_1='init.defaultBranch', GIT_CONFIG_VALUE_1='broken',
               GIT_CONFIG_KEY_2='core.autocrlf', GIT_CONFIG_VALUE_2='false',
               GIT_CONFIG_KEY_3='core.excludesFile', GIT_CONFIG_VALUE_3=os.devnull,
               GIT_AUTHOR_DATE='2026-12-14T00:00:00Z', GIT_COMMITTER_DATE='2026-12-14T00:00:00Z',
               PYTHONDONTWRITEBYTECODE='1')
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    return env


def git(folder, *args):
    return subprocess.check_output(['git', '-C', str(folder), *args], env=git_env())


def public_root(root, r):
    return local(root, f"batch-{r['batch']}/public")


def method_folder(root, method, r):
    return local(root, f"work/{method}/{r['case_id']}")


def problem(r):
    text = r['requirement'].rstrip() + '\n\n'
    for title, key in [('Allowed paths', 'allowed_paths'), ('Forbidden paths', 'forbidden_paths')]:
        text += title + '\n' + ''.join(f'- {x}\n' for x in r[key]) + '\n'
    return text


def checked_workspace(root, method, r):
    folder = method_folder(root, method, r)
    state = read(local(folder, 'workspace.json'))
    require(state['case_id'] == r['case_id'] and state['source_sha256'] == r['source_sha256']
            and state['git_initialized'] is True and state['private_materials_loaded'] is False,
            'Workspace identity mismatch')
    repo = Path(state['source_root'])
    require(repo.resolve(strict=True) == repo and repo.is_relative_to(folder / 'source')
            and repo.is_dir() and Path(state['inputs_root']) == folder / 'inputs',
            'Workspace no longer belongs to the selected case')
    agent = read(local(folder, 'agent.json'))
    require(agent == driver_spec(r, state, folder, method), 'Agent input metadata changed')
    require(local(folder, 'problem.md').read_text(encoding='utf-8') == problem(r),
            'Problem statement changed')
    return folder, state, repo


def driver_spec(r, state, folder, method):
    return dict(job(r), method=method, repo=state['source_root'], base_commit=state['baseline_commit'],
                inputs=state['inputs_root'], problem_file=str(folder / 'problem.md'),
                public_task=str(Path(state['inputs_root'])), output_patch=str(folder / 'output.patch'),
                benchmark_lock=LOCK_SHA256)


def init_case(public, r, folder, method):
    require(not folder.exists() and not folder.is_symlink(), f'Refusing to overwrite {folder}')
    folder.parent.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, '-B', str(TOOLS / 'prepare_case.py'), '--git',
            '--source-tree-sha256', r['normalized_tree_sha256'],
            '--public-root', str(public), '--case-id', r['case_id'], '--workspace', str(folder)]
    run = subprocess.run(args, env=git_env(), umask=0o022, capture_output=True, text=True)
    require(run.returncode == 0, f"{r['case_id']} prepare failed: {run.stderr or run.stdout}")
    state = read(folder / 'workspace.json')
    repo = Path(state['source_root'])
    require(repo.is_relative_to(folder / 'source') and repo.resolve() == repo, 'Invalid source root')
    require(not git(repo, 'status', '--porcelain') and not git(repo, 'remote')
            and git(repo, 'rev-list', '--count', 'HEAD').strip() == b'1', 'Broken must be a clean snapshot')
    require(git(repo, 'rev-parse', 'HEAD^{tree}').decode().strip() == r['git_tree'],
            f"Initial Git tree mismatch: {r['case_id']}")
    write_new(folder / 'problem.md', problem(r))
    spec = driver_spec(r, state, folder, method)
    write_new(folder / 'agent.json', wire(spec))
    return spec


def prepare(root, r, method):
    public = public_root(root, r)
    check_one(public, r)
    folder = method_folder(root, method, r)
    spec = init_case(public, r, folder, method)
    report(status='READY_FOR_METHOD', method=method, case_id=r['case_id'], agent=str(folder/'agent.json'),
           repo=spec['repo'], problem=spec['problem_file'], public_inputs=spec['inputs'])
    return folder


@contextlib.contextmanager
def pristine(public, row, scratch):
    """Use a separate Git index so a method cannot rewrite its own comparison base."""
    with tempfile.TemporaryDirectory(prefix='.replay-', dir=scratch) as tmp:
        base = Path(tmp) / 'broken'
        spec = init_case(public, row, base, 'replay')
        yield base, Path(spec['repo']), spec['base_commit']


def candidate_diff(repo, original):
    # Bind Git to the trusted comparison repo. Never execute Git from the agent's .git.
    args = ['--work-tree', str(repo), '--git-dir', str(original / '.git')]
    git(original, *args, 'read-tree', 'HEAD')
    git(original, *args, 'add', '--all', '--', '.')
    return git(original, *args, 'diff', '--cached', '--no-renames', '--no-ext-diff',
               '--no-textconv', '--binary', '--full-index', 'HEAD', '--')


def checked_patch(raw, row, clean_repo):
    from scorer.model import Adapter
    from scorer.patches import validate_submission, apply_patch
    adapter = Adapter(case_id=row['case_id'], patchable_paths=tuple(row['allowed_paths']),
                      forbidden_paths=tuple(row['forbidden_paths']))
    patch = validate_submission(raw, adapter)
    git(clean_repo, 'read-tree', 'HEAD')
    old_mask = os.umask(0o022)
    try:
        apply_patch(clean_repo, patch)
    finally:
        os.umask(old_mask)
    # Git's view of actual touched paths must also agree with the diff parser.
    git(clean_repo, 'add', '--all', '--', '.')
    paths = git(clean_repo, 'diff', '--cached', '--no-renames', '--name-only', '-z',
                'HEAD', '--').decode('utf-8').split('\0')
    require(sorted(p for p in paths if p) == sorted(patch.changed_paths), 'Patch path replay differs')
    return patch


def replay_diff(raw, row, repo):
    expected = git(repo, 'write-tree')
    patch = checked_patch(raw, row, repo)
    require(git(repo, 'write-tree') == expected, 'Replay tree differs from candidate Git tree')
    return patch


def collect(root, row, method, supplied=None):
    public = public_root(root, row)
    check_one(public, row)
    out = local(root, f"handoff/{method}/{row['case_id']}")
    require(not out.exists(), f'Delivery already exists: {out}')
    with pristine(public, row, root) as (_, original, commit):
        if supplied is None:
            folder, state, candidate = checked_workspace(root, method, row)
            require(state['baseline_commit'] == commit, 'Clean snapshot differs from the starting point')
            raw = candidate_diff(candidate, original)
        else:
            require(supplied.is_file() and not supplied.is_symlink()
                    and supplied.stat().st_size <= 4 * 1024**2, 'Expected a regular patch up to 4 MiB')
            raw = supplied.read_bytes()
        patch = (replay_diff if supplied is None else checked_patch)(raw, row, original)
        meta = delivery_meta(row, method, commit, patch)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as temp:
            stage = Path(temp) / 'delivery'
            stage.mkdir()
            (stage / 'candidate.patch').write_bytes(raw)
            write_new(stage / 'submission.json', wire(meta))
            stage.rename(out)
    report(status='REPLAY_VERIFIED', case_id=row['case_id'], patch=str(out / 'candidate.patch'),
           patch_sha256=patch.sha256, patch_bytes=len(raw), independent_behavior='NOT_SCORED')


def delivery_meta(row, method, commit, patch):
    return dict(method=method, dataset_tag=RELEASE, dataset_sha256=LOCK_SHA256,
                position=row['position'], case_id=row['case_id'], batch=row['batch'], seed=row['seed'],
                source_sha256=row['source_sha256'], task_manifest_sha256=row['task_manifest_sha256'],
                patch_sha256=patch.sha256, patch_bytes=len(patch.raw), changed_paths=list(patch.changed_paths),
                base_commit=commit, git_tree=row['git_tree'], delivery='EMPTY' if not patch.raw else 'PATCH',
                independent_behavior='NOT_SCORED')


def audit_one(root, row, method):
    cid = row['case_id']
    out = local(root, f'handoff/{method}/{cid}')
    if not out.exists():
        return 'MISSING'
    require(out.is_dir() and {p.name for p in out.iterdir()} == {'candidate.patch', 'submission.json'},
            f'Unexpected delivery content: {out}')
    public = public_root(root, row)
    check_one(public, row)
    meta = read(local(out, 'submission.json'))
    p = local(out, 'candidate.patch')
    require(p.is_file() and p.stat().st_size <= 4 * 1024**2, 'Invalid patch file')
    with pristine(public, row, root) as (_, repo, commit):
        patch = checked_patch(p.read_bytes(), row, repo)
        require(meta == delivery_meta(row, method, commit, patch), f'Wrong case, method or patch: {cid}')
    return meta['delivery']


def audit(root, rows, method):
    counts = collections.Counter()
    for row in rows:
        outcome = audit_one(root, row, method)
        counts[outcome] += 1
        report(position=row['position'], case_id=row['case_id'], method=method, delivery=outcome)
    report(planned=len(rows), with_patch=counts['PATCH'], empty=counts['EMPTY'],
           missing=counts['MISSING'], method=method, independent_behavior='NOT_SCORED')
    require(not counts['MISSING'], 'Incomplete handoff. Missing cases remain in the denominator.')


def run_batch(root, rows, method, driver):
    """Call an existing external method once per fresh case. Never retry an in-flight workspace."""
    require(driver.is_file() and os.access(driver, os.X_OK), f'Expected executable method adapter: {driver}')
    driver = driver.resolve(strict=True)
    driver_pin = sha(driver)
    require(not driver.is_relative_to(root), 'Place the method adapter outside the data directory')
    batch = rows[0]['batch']
    require(len(rows) == 50 and all(r['batch'] == batch for r in rows), 'Select one complete batch')
    check_batch(local(root, f'batch-{batch}'), rows)
    with mutex(local(root, 'series')):
        plan = local(root, f'series/{method}-batch-{batch}.json')
        settings = dict(batch=batch, method=method, driver_sha256=driver_pin,
                        release_sha256=LOCK_SHA256, cases=[r['case_id'] for r in rows])
        if plan.exists():
            require(read(plan) == settings, 'The method adapter or plan changed. Use a separate data root.')
        else:
            require(not any(local(root, f"handoff/{method}/{r['case_id']}").exists() or
                            method_folder(root, method, r).exists() for r in rows),
                    'A case was already started outside this series. Use individual commands instead.')
            write_new(plan, wire(settings))
        for row in rows:
            cid = row['case_id']
            slot = local(root, f'locks/{method}/{cid}')
            with mutex(slot):
                if audit_one(root, row, method) != 'MISSING':
                    report(status='EXISTING_DELIVERY_VERIFIED', method=method, case_id=cid)
                    continue
                require(sha(driver) == driver_pin, 'Method adapter changed during run')
                folder = prepare(root, row, method)
            # A driver may request a public check, which takes the per-case lock.
            subprocess.run([str(driver), str(folder / 'agent.json')], check=True)
            with mutex(slot):
                checked_workspace(root, method, row)
                result = local(folder, 'output.patch')
                collect(root, row, method, result if result.exists() else None)
    report(status='HANDOFFS_PREPARED', batch=batch, cases=len(rows), method=method,
           independent_behavior='NOT_SCORED')


def check_runtime():
    require(platform.system() == 'Linux' and platform.machine() in ('amd64', 'x86_64')
            and os.getuid() != 0, 'Use a non-root Linux/amd64 host for the public runtime')
    host = os.environ.get('DOCKER_HOST', '')
    require(host.startswith('unix:///') and Path(host[7:]).is_socket() and not os.getenv('DOCKER_CONTEXT'),
            'Select the local rootless Unix socket via DOCKER_HOST and unset DOCKER_CONTEXT')
    info = json.loads(subprocess.check_output(['docker', 'info', '--format', '{{json .}}'],
                                             text=True, timeout=25))
    require(any('rootless' in o for o in info['SecurityOptions']), 'Rootless Docker required')
    require(['driver-type', 'io.containerd.snapshotter.v1'] in (info.get('DriverStatus') or []),
            'Docker must use the containerd image store to preserve OCI manifest digests')


def image_id(ref):
    run = subprocess.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', ref],
                         capture_output=True, text=True, timeout=25)
    if run.returncode:
        require('no such image' in run.stderr.lower() or 'no such object' in run.stderr.lower(),
                run.stderr.strip() or 'Cannot inspect local Docker image')
        return None
    return run.stdout.strip()


def local_ref(reference):
    # The local Fluent Bit builder is distributed by its verified OCI identity.
    if reference.startswith('contractedge/flb10720-builder@'):
        return reference.split('@')[-1]
    return reference


def images_action(lock, rows, cache, load):
    check_runtime()
    images = selected_images(lock, rows)
    for image in images:
        digest = image['image_id']
        if load:
            p = local(cache, image['name'])
            check_image_archive(p, image)
            if image_id(digest) is None:
                subprocess.run(['docker', 'image', 'load', '--input', str(p)], check=True)
            require(image_id(digest) == digest, f'Missing image digest: {digest}')
            for name in image['references']:
                # Install non-conflicting aliases only. Never replace existing named tags.
                repo = name.split('@')[0].split(':')[0]
                alias = repo + ':ce3-' + digest[7:19]
                found = image_id(alias)
                if found is None:
                    subprocess.run(['docker', 'image', 'tag', digest, alias], check=True)
                else:
                    require(found == digest, f'Existing image tag differs: {alias}')
        for name in image['references']:
            require(image_id(local_ref(name)) == digest, f'Image missing or mismatched: {name}')
    report(status='DOCKER_IMAGES_VERIFIED', count=len(images), loaded_if_missing=load)


def runner_kind(row):
    """Dedicated public tools have four different command-line contracts."""
    runner = row['dedicated_runner']
    if not runner:
        require(row['public_route'] != 'published-dedicated', 'Missing dedicated runner')
        return 'shared'
    require(row['public_route'] == 'published-dedicated', 'Unexpected dedicated runner')
    names = {'run_contract_public.py': 'contract', 'run_otel2171_public.py': 'otel',
             'run_haproxy_public.py': 'haproxy', 'run_openclaw_public.py': 'openclaw'}
    name = clean_path(runner).name
    require(name in names, f'Unknown runner protocol: {name}')
    return names[name]


def observation_args(public, folder, row, output, *, execute=False, lock_root=None):
    """Plans never run a producer. For tools without plan mode, check only --help."""
    kind = runner_kind(row)
    entry = local(HERE, row['dedicated_runner']) if kind != 'shared' else TOOLS/'run_public_case.py'
    cmd = [sys.executable, '-B', str(entry)]
    if not execute and kind in ('haproxy', 'openclaw'):
        return cmd + ['--help']
    cmd.extend(['--workspace', str(folder), '--output', str(output)])
    if kind in ('contract', 'otel'):
        cmd.extend(['--public-root', str(public), '--tools-root', str(TOOLS)])
        if execute:
            cmd.append('--execute')
    if execute and kind in ('contract', 'haproxy'):
        require(lock_root is not None, 'Missing public execution lock directory')
        cmd.extend(['--lock-root', str(lock_root)])
    return cmd


def observe(root, row, method, output):
    public = public_root(root, row)
    check_one(public, row)
    folder, state, candidate = checked_workspace(root, method, row)
    if row['public_route'] == 'unavailable':
        report(status='PUBLIC_NOT_ENABLED_IN_ORIGINAL_PROFILE', case_id=row['case_id'])
        return
    check_runtime()
    require(image_id(local_ref(row['runtime_image'])) == row['image_id'], 'Load the verified image first')
    if runner_kind(row) == 'haproxy':
        builder = 'sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d'
        require(image_id(builder) == builder, 'HAProxy also needs the pinned Go builder. Run load-images.')
    require(not output.exists() and not output.is_relative_to(folder), 'Use a fresh output outside the workspace')
    output.parent.mkdir(parents=True, exist_ok=True)
    with mutex(local(root, 'checks')), pristine(public, row, root) as (clean, source, commit):
        require(state['baseline_commit'] == commit, 'Clean checkout drift')
        raw = candidate_diff(candidate, source)
        replay_diff(raw, row, source)
        # Do not expose method history or its .git contents inside the observation container.
        shutil.rmtree(source / '.git')
        cmd = observation_args(public, clean, row, output, execute=True, lock_root=root / 'checks')
        env = git_env()
        env['TMPDIR'] = str(root)
        run = subprocess.run(cmd, env=env, umask=0o022)
        require(run.returncode == 0, f"Public execution failed. Check {output}; independent grade not run.")
        report(case_id=row['case_id'], public_output=str(output), independent_behavior='NOT_SCORED')


def smoke(root, rows, methods):
    checked = 0
    for row in rows:
        public = public_root(root, row)
        check_one(public, row)
        commits = set()
        for method in methods:
            with tempfile.TemporaryDirectory(prefix='.smoke-', dir=root) as tmp:
                folder = Path(tmp) / 'example'
                spec = init_case(public, row, folder, method)
                original = Path(spec['repo'])
                require(not git(original, 'diff', 'HEAD'), 'Initial checkout has edits')
                commits.add(spec['base_commit'])
                cmd = observation_args(public, folder, row, Path(tmp) / 'plan')
                if row['dedicated_runner']:
                    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, env=git_env())
                elif cmd:
                    from published_build_compat import legacy_build
                    p = folder / 'inputs/environment.json'
                    contract = legacy_build(row['case_id'], read(p), p)
                    require(contract['scenarios'] and all(x['argv'] for x in contract['scenarios']),
                            f"Missing public command: {row['case_id']}")
                checked += 1
        require(len(commits) == 1, 'Initial Git snapshots differ by method')
        report(status='WORKSPACE_VERIFIED', case_id=row['case_id'], position=row['position'],
               methods=methods, clean_commit=commits.pop(), observation_executed=False)
    report(status='SMOKE_COMPLETE', cases=len(rows), workspaces=checked, model_calls=0, grades=0)


def main():
    os.umask(0o077)
    for k in list(os.environ):
        if k.startswith('GIT_'):
            del os.environ[k]
    os.environ.update(git_env())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'fetch', 'verify', 'load-images', 'check-images',
                                             'prepare', 'public', 'collect', 'smoke', 'run-batch', 'audit'])
    parser.add_argument('--root', type=Path, default=Path('datasets')/RELEASE)
    parser.add_argument('--cache', type=Path, help='Default ROOT/cache. May reuse image files from the verified batches 1 and 2 cache.')
    parser.add_argument('--batch', choices=['3', 'all'], default='3')
    parser.add_argument('--case', help='Single case for prepare, public, collect, audit or smoke')
    parser.add_argument('--method', choices=METHODS)
    parser.add_argument('--offline', action='store_true', help='Use only verified cached files')
    parser.add_argument('--no-images', action='store_true', help='Only fetch/verify public task files')
    parser.add_argument('--output', type=Path, help='Fresh directory for the public observation')
    parser.add_argument('--patch', type=Path, help='Collect an external method patch instead of workspace edits')
    parser.add_argument('--driver', type=Path, help='External executable for run-batch. Receives agent.json.')
    args = parser.parse_args()
    lock, rows = catalog()
    sys.path.insert(0, str(TOOLS))
    selected = [r for r in rows if (args.batch == 'all' or r['batch'] == int(args.batch))
                and (not args.case or r['case_id'] == args.case)]
    require(selected, 'No such case in this release/batch')
    root = args.root.expanduser().resolve()
    cache = (args.cache or root/'cache').expanduser().resolve()
    cmd = args.command
    require(not args.case or cmd in ('prepare', 'public', 'collect', 'audit', 'smoke', 'plan'),
            'Choose a whole batch for this command')
    require(not args.patch or cmd == 'collect', '--patch requires collect')
    require(not args.offline or cmd in ('fetch', 'verify'), '--offline is for data installation only')
    require(not args.no_images or cmd in ('fetch', 'verify'), '--no-images is for data installation only')
    require(not args.driver or cmd == 'run-batch', '--driver requires run-batch')
    if cmd == 'run-batch':
        require(args.method and args.driver and args.batch == '3',
                'Specify --method, --driver and --batch 3')
        run_batch(root, selected, args.method, args.driver)
    elif cmd == 'audit':
        require(args.method, 'Specify --method')
        audit(root, selected, args.method)
    elif cmd == 'plan':
        images = selected_images(lock, selected)
        files = {row['asset'] for row in selected}
        report(tag=lock['tag'], release_sha256=LOCK_SHA256, cases=len(selected),
               by_track=dict(collections.Counter(r['primary_class'] for r in selected)),
               task_download_bytes=sum(a['bytes'] for a in lock['archives'] if a['name'] in files),
               image_download_bytes=sum(a['bytes'] for a in images), image_count=len(images),
               files=sum(len(r['files']) for r in selected), reference_profile=lock['original_reference_profile'])
    elif cmd in ('fetch', 'verify'):
        offline = args.offline or cmd == 'verify'
        if cmd == 'verify':
            install(root, cache, selected, lock, False, True, not args.no_images)
        else:
            require(cache != root / '.install', 'Please use a separate cache path')
            with mutex(cache), mutex(root / '.install'):
                install(root, cache, selected, lock, True, offline, not args.no_images)
    elif cmd in ('load-images', 'check-images'):
        images_action(lock, selected, cache, cmd == 'load-images')
    elif cmd == 'smoke':
        smoke(root, selected, [args.method] if args.method else list(METHODS))
    else:
        require(args.case and args.method, 'Specify --case and --method')
        row, = selected
        with mutex(local(root, f"locks/{args.method}/{row['case_id']}")):
            if cmd == 'prepare':
                prepare(root, row, args.method)
            elif cmd == 'collect':
                collect(root, row, args.method, args.patch)
            else:
                require(args.output, 'Specify a new --output directory')
                observe(root, row, args.method, args.output.resolve())


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        print(f'ce3: {exc}', file=sys.stderr)
        raise SystemExit(2)
