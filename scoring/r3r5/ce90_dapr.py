"""Recreate the exact public Dapr dependency tree. No Go toolchain or TLS keys needed."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile

from ce90_assets import BLOCK, checked, local, require, sha
from ce90_modules import verify_tree


def read_index(bundle, spec):
    path = checked(local(bundle, spec['name']), spec['sha256'], spec['bytes'])
    with tarfile.open(path, 'r:gz') as archive:
        head = archive.next()
        require(
            head and head.name == 'LAYOUT.json' and head.isreg() and head.size < 32 * 2**20,
            'Invalid Dapr index',
        )
        plan = json.loads(archive.extractfile(head).read())
    require(
        len(plan['zips']) == spec['upstream']
        and sum(r[1] for r in plan['zips'].values()) == spec['upstream_bytes'],
        'Incomplete Dapr module inventory',
    )
    return path, plan


def fetch_one(key, pin, cache, offline, proxy):
    mode, size, digest = pin
    path = local(cache, digest)
    if path.exists():
        return checked(path, digest, size)
    require(not offline, 'Missing cached Go module for Dapr: ' + key)
    require(
        re.fullmatch(r'cache/download/[a-z0-9.!_+/~-]+/@v/[a-zA-Z0-9.+!_~-]+\.zip', key)
        and '..' not in key.split('/'),
        'Invalid module name',
    )
    names = ('https://proxy.golang.org/', 'https://goproxy.cn/')
    if proxy == 'cn':
        names = names[::-1]
    for i in range(4):
        url = names[i % 2] + key.removeprefix('cache/download/')
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Go-http-client/2.0'})
            with urllib.request.urlopen(req, timeout=35 if i < 2 else 100) as response:
                require(response.geturl().startswith('https://'), 'Invalid Go module redirect')
                with tempfile.TemporaryDirectory(dir=cache) as tmp:
                    item = Path(tmp) / 'download'
                    with item.open('xb') as f:
                        while chunk := response.read(BLOCK):
                            require(f.tell() + len(chunk) <= size, 'Oversized Go module')
                            f.write(chunk)
                    checked(item, digest, size)
                    item.rename(path)
                    return path
        except (OSError, ValueError, http.client.HTTPException):
            if i == 3:
                raise OSError(
                    'Cannot install pinned Go module '
                    + key
                    + '. Verify network access or use a complete offline cache.'
                ) from None
            time.sleep(i + 1)
    raise RuntimeError('Module transfer did not finish')


def module_cache(plan, cache, offline, proxy):
    directory = local(cache, 'go')
    directory.mkdir(parents=True, exist_ok=True)
    print(f"Dapr: checking {len(plan['zips'])} locked Go archives", file=sys.stderr, flush=True)

    def obtain(key):
        fetch_one(key, plan['zips'][key], directory, offline, proxy)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in pool.map(obtain, sorted(plan['zips'])):
            pass
    return directory


def restore(spec, bundle, store, root, cache, offline, proxy, fetch_only=False):
    if root.exists() and not fetch_only:
        verify_tree(root, spec)
        return
    src, plan = read_index(bundle, spec)
    zips = module_cache(plan, cache, offline, proxy)
    if fetch_only:
        return
    public = local(store, spec['archive'])
    require(sha(public) == spec['archive'], 'Dapr public archive changed')
    print('Dapr: restoring verified offline module tree', file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.ce90-deps-') as tmp:
        pending = Path(tmp) / 'ready'
        pending.mkdir(mode=0o755)
        seen = set()
        total = 0

        def path_for(name):
            require(
                name
                and not name.startswith('/')
                and '\\' not in name
                and not {'..', '.', ''}.intersection(name.split('/'))
                and name not in seen,
                'Invalid duplicate or unsafe Dapr entry',
            )
            seen.add(name)
            require(len(seen) <= spec['members'], 'Too many Dapr entries')
            return pending / name

        dirs = []

        def write(name, mode, file, size):
            nonlocal total
            total += size
            require(
                total <= spec['expanded_bytes'] and mode & ~0o777 == 0,
                'Invalid dependency size or mode',
            )
            p = path_for(name)
            with file, p.open('xb') as f:
                shutil.copyfileobj(file, f, BLOCK)
            require(p.stat().st_size == size, 'Incomplete module member')
            p.chmod(mode)

        try:
            for name, mode in sorted(plan['dirs'].items()):
                require(mode & ~0o777 == 0, 'Invalid module directory mode')
                d = path_for(name)
                d.mkdir(mode=0o700)
                dirs.append((d, mode))
            for tar, entries, prefix in (
                (src, plan['raw'], ''),
                (public, plan['shared'], spec['prefix'] + '/'),
            ):
                with tarfile.open(tar, 'r:gz') as archive:
                    for m in archive:
                        if not m.isreg() or (tar == src and m.name == 'LAYOUT.json'):
                            continue
                        name = m.name.removeprefix(prefix)
                        require(
                            m.name.startswith(prefix) and name in entries, 'Invalid Go archive member'
                        )
                        write(name, entries[name], archive.extractfile(m), m.size)
            for key, (mode, size, digest) in plan['zips'].items():
                archive = checked(local(zips, digest), digest, size)
                write(key, mode, archive.open('rb'), size)
                with zipfile.ZipFile(archive) as f:
                    for name, member, perm in plan['members'][key]:
                        info = f.getinfo(member)
                        write(name, perm, f.open(info), info.file_size)
            for directory, mode in reversed(dirs):
                directory.chmod(mode)
            pending.chmod(0o755)
            verify_tree(pending, spec)
            pending.rename(root)
        finally:
            if pending.exists():
                for folder, _ in dirs:
                    folder.chmod(0o700)
