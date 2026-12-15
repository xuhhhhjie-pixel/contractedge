"""Content-addressed, anonymous installation of the public dependencies of CE90."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

BASE = 'https://github.com/xuhhhhjie-pixel/contractedge/releases/download/'
TAGS = {'baseline100-public-20261214', 'baseline-batch3-public-20261215'}
BLOCK = 2**20


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for data in iter(lambda: src.read(BLOCK), b''):
            h.update(data)
    return h.hexdigest()


def checked(path, digest, size):
    require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size == size
        and sha(path) == digest,
        f'File missing or changed (expected SHA-256 {digest}): {path}',
    )
    return path


def local(root, name):
    p = root / name
    require(
        isinstance(name, str)
        and name
        and '\\' not in name
        and not name.startswith('/')
        and not {'..', '.', ''}.intersection(name.split('/'))
        and p.resolve() == p,
        f'Unexpected path or symlink below {root}: {name}',
    )
    return p


def download(asset, cache, offline):
    name, tag = asset['name'], asset['tag']
    require(tag in TAGS and re.fullmatch(r'[A-Za-z0-9-]+\.tar', name), 'Unknown asset')
    final = local(cache, name)
    part = local(cache, name + '.part')
    size, digest = asset['bytes'], asset['sha256']
    if final.exists():
        return checked(final, digest, size)
    require(not offline, f'Offline asset missing: {name}')
    cache.mkdir(parents=True, exist_ok=True)
    print(f'GET {tag}/{name} ({size:,} bytes)', flush=True, file=sys.stderr)
    for attempt in range(6):
        start = part.stat().st_size if part.exists() else 0
        require(start <= size, f'Partial file larger than expected: {part}')
        try:
            if start < size:
                headers = {
                    'Accept-Encoding': 'identity',
                    'User-Agent': 'ContractEdge-standalone-score/1',
                }
                if start:
                    headers['Range'] = f'bytes={start}-'
                req = urllib.request.Request(BASE + tag + '/' + name, headers=headers)
                with urllib.request.urlopen(req, timeout=120) as stream:
                    require(stream.geturl().startswith('https://'), 'Unexpected non-HTTPS redirect')
                    if stream.status == 200:
                        start = 0
                    else:
                        require(
                            stream.status == 206
                            and stream.headers.get('Content-Range')
                            == f'bytes {start}-{size-1}/{size}',
                            'Unexpected byte range',
                        )
                    with part.open('ab' if start else 'wb') as out:
                        while data := stream.read(BLOCK):
                            start += len(data)
                            require(start <= size, f'Oversized download: {name}')
                            out.write(data)
                if start != size:
                    raise OSError('Short transfer')
            checked(part, digest, size)
            part.rename(final)
            return final
        except (OSError, http.client.HTTPException) as error:
            if attempt == 5:
                raise OSError(
                    f'Cannot retrieve {name}. Keep the cache and repeat install. '
                    f'Last error: {type(error).__name__}'
                ) from None
            time.sleep(2 + attempt * 4)
    raise RuntimeError('Unreachable')


def unpack_members(archive, members, store):
    """Copy just the manifest-selected regular streams, never tar paths or attributes."""
    remaining = set(members)
    with tarfile.open(archive, 'r:') as bundle:
        for m in bundle:
            if m.name not in members:
                continue
            digest, size = members[m.name]
            require(
                m.name in remaining and m.isreg() and m.size == size,
                f'Duplicate, linked or wrong-size member: {m.name}',
            )
            remaining.remove(m.name)
            with bundle.extractfile(m) as stream:
                put_stream(stream, store, digest, size)
    require(not remaining, f'Missing pinned members in {archive}: {sorted(remaining)[:2]}')


def put_stream(stream, store, digest, size):
    require(re.fullmatch('[0-9a-f]{64}', digest) is not None, 'Invalid object digest')
    dst = local(store, digest)
    if dst.exists():
        return checked(dst, digest, size)
    with tempfile.TemporaryDirectory(dir=store) as stage:
        tmp = Path(stage) / 'pending'
        with tmp.open('xb') as out:
            shutil.copyfileobj(stream, out, BLOCK)
        checked(tmp, digest, size)
        tmp.chmod(0o444)
        tmp.rename(dst)
    return dst


def get_public(objects, sources, roots, cache, store, offline):
    missing = {}
    for digest, obj in objects.items():
        path = local(store, digest)
        if path.exists():
            checked(path, digest, obj['bytes'])
            continue
        match = False
        for choice in obj['sources']:
            for root in roots:
                src = local(root, f"batch-{choice['batch']}/public/{choice['member']}")
                if src.exists():
                    with src.open('rb') as f:
                        put_stream(f, store, digest, obj['bytes'])
                    match = True
                    break
            if match:
                break
        if not match:
            source = obj['sources'][0]
            missing.setdefault(source['archive'], {})[source['member']] = (digest, obj['bytes'])
    for archive, members in sorted(missing.items()):
        src = sources[archive]
        legacy = next((p for root in roots if (p := local(root, 'cache/' + archive)).exists()), None)
        packed = (
            checked(legacy, src['sha256'], src['bytes']) if legacy else download(src, cache, offline)
        )
        unpack_members(packed, members, store)


def runtime():
    require(
        platform.system() == 'Linux'
        and platform.machine() in ('amd64', 'x86_64')
        and os.getuid() != 0,
        'Use a non-root local Linux/amd64 account.',
    )
    host = os.environ.get('DOCKER_HOST') or f'unix:///run/user/{os.getuid()}/docker.sock'
    require(
        host.startswith('unix:///') and Path(host[7:]).is_socket() and not os.getenv('DOCKER_CONTEXT'),
        'Select a local rootless socket with DOCKER_HOST=unix:///... and unset DOCKER_CONTEXT.',
    )
    os.environ['DOCKER_HOST'] = host
    info = json.loads(
        subprocess.check_output(['docker', 'info', '--format', '{{json .}}'], text=True, timeout=30)
    )
    require(any('rootless' in x for x in info['SecurityOptions']), 'Rootless Docker required.')
    require(
        ['driver-type', 'io.containerd.snapshotter.v1'] in (info.get('DriverStatus') or []),
        'Select the Docker containerd image store to preserve OCI manifest digests.',
    )
    return info


def image_id(ref):
    p = subprocess.run(
        ['docker', 'image', 'inspect', '--format', '{{.Id}}', ref],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if p.returncode:
        require(
            'no such image' in p.stderr.lower() or 'no such object' in p.stderr.lower(),
            'Docker failed to inspect ' + ref,
        )
        return None
    return p.stdout.strip()


def get_images(images, refs, roots, cache, offline, bundled, *, load, download_only=False):
    if not download_only:
        runtime()
    for digest in sorted(set(refs.values())):
        spec = images[digest]
        if download_only or (load and image_id(digest) is None):
            name = spec['name']
            existing = next((p for r in roots if (p := local(r, 'cache/' + name)).exists()), None)
            if spec['tag'] not in TAGS:
                existing = local(bundled, name)
            path = (
                checked(existing, spec['sha256'], spec['bytes'])
                if existing
                else download(spec, cache, offline)
            )
            with tarfile.open(path, 'r:') as f:
                require(
                    {'index.json', 'oci-layout', 'blobs/sha256/' + digest[7:]} <= set(f.getnames()),
                    f'OCI manifest not found: {name}',
                )
                index = json.loads(f.extractfile('index.json').read())
                manifests = json.loads(f.extractfile('manifest.json').read())
                require(
                    not any(t.get('RepoTags') for t in manifests)
                    and not any(
                        {'io.containerd.image.name', 'org.opencontainers.image.ref.name'}
                        & r.get('annotations', {}).keys()
                        for r in index['manifests']
                    ),
                    'Image archive must not replace existing named tags',
                )
            if download_only:
                continue
            subprocess.run(['docker', 'image', 'load', '--input', str(path)], check=True)
        require(image_id(digest) == digest, 'Missing image: ' + digest)
        for ref, pin in refs.items():
            if pin != digest or ref == digest:
                continue
            if load and image_id(ref) is None:
                repo = ref.split('@')[0].split(':')[0]
                alias = repo + ':ce90-' + pin[7:23]
                old = image_id(alias)
                require(old in (None, pin), f'Alias in use: {alias}')
                if old is None:
                    subprocess.run(['docker', 'image', 'tag', digest, alias], check=True)
            require(image_id(ref) == pin, 'Image alias missing or changed: ' + ref)
