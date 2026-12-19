#!/usr/bin/env python3
"""Restore the original Live evaluator inputs for 32 cases. Never run a scorer."""
import argparse
import csv
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
MANIFEST_SHA256 = '2f746473f9e35b59e2249f82e6efee5b6096af586028d3ed8aec56537378d099'
BASE_URL = 'https://github.com/xuhhhhjie-pixel/contractedge/releases/download'
DAPR = 'RW-DAPR-10220'
DAPR_BINDING = 'evaluation/R5/RW-DAPR-10220/native/BINDING.json'
# The published Dapr binding pinned absolute paths of the publisher host. The kit verifies the
# published originals, then installs the portable package recorded here: inputs relative to the
# native directory and the Go module tree at <case>/dapr-gomod next to the evaluation root.
PORTABLE = HERE / 'dapr-portable'
PORTABLE_SHA256 = '6ffc6a5346f7ec5709838f1f6d46c410ad21c1a0401917c1acd0bcf2b79b3df9'
DAPR_MODULES = 'dapr-gomod'
BLOCK = 1024 * 1024


def require(condition, why):
    if not condition:
        raise ValueError(why)


def relative(name):
    path = PurePosixPath(name)
    require(path.parts and not path.is_absolute() and '..' not in path.parts
            and str(path) == name and '\\' not in name and '\0' not in name,
            f'Unsafe member path {name!r}')
    return Path(*path.parts)


def record(stream, size, out=None):
    digest = hashlib.sha256()
    count = 0
    while True:
        chunk = stream.read(BLOCK)
        if not chunk:
            break
        count += len(chunk)
        require(count <= size, 'Input exceeds the published size')
        digest.update(chunk)
        if out is not None:
            out.write(chunk)
    require(count == size, f'Expected {size} bytes, got {count}')
    return digest.hexdigest()


def check(path, spec):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_size == spec['bytes'],
            f'File type or size differs: {path}')
    with path.open('rb') as src:
        require(record(src, spec['bytes']) == spec['sha256'], f'SHA-256 mismatch: {path}')


def put(src, dest, spec):
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with dest.open('xb') as dst:
        require(record(src, spec['bytes'], dst) == spec['sha256'], f'SHA-256 mismatch: {dest}')


def read(path):
    return json.loads(path.read_bytes())


def locked(case):
    return {p: r['sha256'] for p, r in case['files'].items() if r['lock']}


def supplement(doc):
    return {'cases/' + c + '/' + p: r for c, case in doc['cases'].items()
            for p, r in case['files'].items() if r['origin'] in ('requested', 'support')}


def manifest():
    raw = (HERE / 'MANIFEST.json').read_bytes()
    require(hashlib.sha256(raw).hexdigest() == MANIFEST_SHA256, 'Changed MANIFEST.json')
    doc = json.loads(raw)
    require(doc['schema'] == 'contractedge.live-score32.v1' and len(doc['cases']) == 32,
            'Invalid roster')
    want = supplement(doc)
    with (HERE / 'MISSING_119.csv').open(encoding='utf-8', newline='') as src:
        rows = list(csv.DictReader(src))
    require(len(rows) == 119 and len(want) == 158 and
            {r['member']: r['sha256'] for r in rows} ==
            {k: v['sha256'] for k, v in want.items() if v['origin'] == 'requested'},
            'Missing request entries')
    for r in rows:
        target = f"cases/{r['case_id']}/evaluation/{r['path']}"
        require(target == r['member'] and int(r['bytes']) == want[target]['bytes'],
                f'Wrong path or size: {target}')
    for c, case in doc['cases'].items():
        require(len(relative(c).parts) == 1, c)
        for p in case['files']:
            require(relative(p).parts[0] in ('evaluation', 'tools'), p)
        require(len(locked(case)) == case['locked'], f'Incorrect lock count for {c}')
    return doc


def portable():
    """The four Dapr files that differ from the publication, with both identities."""
    raw = (PORTABLE / 'PORTABLE.json').read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PORTABLE_SHA256, 'Changed dapr-portable/PORTABLE.json')
    data = json.loads(raw)
    require(data['schema'] == 'contractedge.live-score32.dapr-portable.v1' and data['case_id'] == DAPR
            and data['module_tree_directory'] == DAPR_MODULES and len(data['files']) == 4,
            'Invalid portable Dapr record')
    for p, row in data['files'].items():
        require(relative(p).parts[0] == 'evaluation', p)
        check(PORTABLE / relative(p), row['portable'])
    return data


def effective(doc):
    """The roster as installed: the Dapr case carries its portable files and route identity."""
    data = portable()
    out = dict(doc, cases=dict(doc['cases']))
    case = dict(out['cases'][DAPR], files=dict(out['cases'][DAPR]['files']))
    for p, row in data['files'].items():
        original = case['files'][p]
        require({k: original[k] for k in ('sha256', 'bytes')} == row['original'],
                f'Portable record does not start from the published file: {p}')
        case['files'][p] = dict(original, **row['portable'])
        if original['sha256'] == case['adapter']:
            case['adapter'] = row['portable']['sha256']
    out['cases'][DAPR] = case
    return out


def apply_portable(doc, cases):
    """Replace the verified published Dapr originals with the portable package."""
    for p, row in portable()['files'].items():
        target = cases / DAPR / relative(p)
        check(target, row['original'])
        target.unlink()
        with (PORTABLE / relative(p)).open('rb') as src:
            put(src, target, row['portable'])
    print('DAPR_PORTABLE_APPLIED files=4', flush=True)


def compare_locks(doc, system):
    doc = effective(doc)
    release = system / 'release'
    roster = read(release / 'main140_cases.json')['cases']
    source = read(release / 'main140_score_locks.json')
    source.update(read(release / 'cases.json'))
    for c, case in doc['cases'].items():
        require(c in source, 'System release lacks ' + c)
        require(roster[c]['source_sha256'] == case['source']
                and roster[c]['task_manifest_sha256'] == case['task']
                and roster[c]['track'] == case['track'], f'Public identity differs: {c}')
        cfg = source[c]
        lock = cfg['score_admin_lock']
        expected = {group + '/' + p: h for group in ('tools', 'evaluation')
                    for p, h in lock[group].items()}
        require(locked(case) == expected and lock['entry'] == case['entry']
                and cfg['score_published_release'] == case['version']
                and cfg['score_identity']['adapter_sha256'] == case['adapter']
                and cfg['score_public_identity']['broken-source.tar.gz'] == case['source'],
                f'Score lock or source differs: {c}')
    print('LOCKS_OK cases=32 entries=781')


def archive_path(cache, spec):
    path = cache / spec['name']
    check(path, spec)
    return path


def download(url, part, spec):
    """Resume a short transfer only at its exact offset, never trust a partial object."""
    length = spec['bytes']
    for attempt in range(6):
        if os.path.lexists(part):
            info = part.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and info.st_size <= length, f'Unsafe or oversized partial: {part}')
            offset = info.st_size
        else:
            offset = 0
        if offset == length:
            break
        headers = {'Accept-Encoding': 'identity', 'User-Agent': 'ContractEdge-live32/1'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=75) as src:
                require(src.geturl().startswith('https://'), 'Expected HTTPS download')
                if src.status == 200:
                    offset = 0
                else:
                    require(src.status == 206 and src.headers.get('Content-Range')
                            == f'bytes {offset}-{length - 1}/{length}', 'Wrong download range')
                with part.open('ab' if offset else 'wb') as dst:
                    for chunk in iter(lambda: src.read(BLOCK), b''):
                        offset += len(chunk)
                        require(offset <= length, 'Oversized transfer')
                        dst.write(chunk)
            if offset == length:
                break
            raise OSError('Short transfer')
        except (OSError, http.client.HTTPException) as exc:
            if attempt == 5:
                raise
            print(f'Retrying {part.name} ({type(exc).__name__})', file=sys.stderr, flush=True)
            time.sleep(min(2 ** attempt, 10))
    check(part, spec)


def fetch(cache, spec):
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = cache / spec['name']
    if not os.path.lexists(path):
        url = f"{BASE_URL}/{spec['tag']}/{spec['name']}"
        print(f'Fetching {url}', flush=True)
        partial = cache / (spec['name'] + '.part')
        download(url, partial, spec)
        os.link(partial, path)
        partial.unlink()
    check(path, spec)
    print(spec['sha256'], path, flush=True)


def new_tree(dest):
    require(not os.path.lexists(dest), f'Use a new destination: {dest}')
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=dest.parent, prefix='.live32-')


def publish(directory, dest):
    # Exclusive creation prevents replacing any prior assembly, including an empty one.
    dest.mkdir(mode=0o700)
    directory.rename(dest)


def unpack(doc, archive, root=None):
    spec = doc['archives']['supplement']
    check(archive, spec)
    want = supplement(doc)
    sums = ''.join(sorted(v['sha256'] + '  ' + k + '\n' for k, v in want.items())).encode()
    want['SHA256SUMS'] = {'bytes': len(sums), 'sha256': hashlib.sha256(sums).hexdigest()}
    with tarfile.open(archive, 'r|gz') as tf:
        for item in tf:
            path = relative(item.name)
            require(item.isreg() and item.name in want, f'Unexpected or repeated member: {path}')
            row = want.pop(item.name)
            require(item.size == row['bytes'], f'Incorrect size: {path}')
            with tf.extractfile(item) as src:
                if root is None:
                    require(record(src, item.size) == row['sha256'], f'Bad digest: {path}')
                else:
                    put(src, root / path, row)
    require(not want, f'Incomplete supplement ({len(want)} missing)')
    print('SUPPLEMENT_OK cases=32 requested=119 extra=39')


def stage_kit(doc, cache, root):
    archive = archive_path(cache, doc['archives']['kit'])
    pending = {}
    for c, case in doc['cases'].items():
        for p, row in case['files'].items():
            if row['origin'] == 'score':
                name = 'contractedge-r3r5-score/payload/' + row['sha256']
                pending.setdefault(name, []).append((root / c / relative(p), row))
    with tarfile.open(archive, 'r|gz') as tf:
        for item in tf:
            if item.name not in pending:
                continue
            require(item.isreg(), f'Wrong type: {item.name}')
            targets = pending.pop(item.name)
            first, spec = targets[0]
            with tf.extractfile(item) as src:
                put(src, first, spec)
            for path, row in targets[1:]:
                with first.open('rb') as src:
                    put(src, path, row)
    require(not pending, 'Missing score kit objects: ' + ', '.join(sorted(pending)))


def fetch_objects(doc, cache):
    """Get only required public inputs, one independently hashed source tar at a time."""
    store = cache / 'objects'
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    required = {}
    for item in doc['cases'].values():
        for row in item['files'].values():
            if row['origin'] == 'object':
                required.setdefault(row['sha256'], row)
    queued = {}
    for digest, row in required.items():
        if os.path.lexists(store / digest):
            check(store / digest, row)
            continue
        source = row['sources'][0]
        queued.setdefault(source['archive'], {})[source['member']] = row
    for name, members in sorted(queued.items()):
        spec = doc['public_archives'][name]
        with tempfile.TemporaryDirectory(dir=cache) as work:
            if os.path.lexists(cache / name):
                archive = archive_path(cache, spec)
            else:
                fetch(Path(work), spec)
                archive = Path(work) / name
            with tarfile.open(archive, 'r|') as tf:
                for item in tf:
                    if item.name not in members:
                        continue
                    row = members.pop(item.name)
                    require(item.isreg() and item.size == row['bytes'], item.name)
                    temp = Path(work) / row['sha256']
                    with tf.extractfile(item) as src:
                        put(src, temp, row)
                    os.link(temp, store / row['sha256'])
            require(not members, f'Public archive incomplete: {name}')
    for digest, spec in required.items():
        check(store / digest, spec)
    print(f'PUBLIC_OBJECTS_OK unique={len(required)}')


def public_sources(c, row, args):
    yield args.cache / "objects" / row["sha256"]
    if args.ce90_home:
        yield args.ce90_home / 'objects' / row['sha256']
    for s in row['sources']:
        member = relative(s['member'])
        for w in args.work:
            yield w / 'benchmarks' / c / 'task' / Path(*member.parts[3:])
            yield w / 'packages' / (c + '.public') / 'public' / member
        for base in args.data:
            yield base / f"batch-{s['batch']}" / 'public' / member
            yield base / 'public' / member


def stage_objects(doc, root, args):
    missing = []
    for c, case in doc['cases'].items():
        for p, row in case['files'].items():
            if row['origin'] != 'object':
                continue
            for path in public_sources(c, row, args):
                if path.is_file() and not path.is_symlink() and path.stat().st_size == row['bytes']:
                    try:
                        check(path, row)
                    except ValueError:
                        continue
                    with path.open('rb') as src:
                        put(src, root / c / relative(p), row)
                    break
            else:
                missing.append(f"{c}  {row['sources'][0]['member']}  {row['sha256']}")
    require(not missing, 'Missing or mismatched public inputs. Try --work or --ce90-home:\n'
            + '\n'.join(missing))


def routing_bytes(cid, case):
    """Reproduce the original single-case score_case.py registry from pinned metadata."""
    adapters = [p for p, digest in locked(case).items()
                if digest == case['adapter'] and p.startswith('evaluation/')]
    require(len(adapters) == 1, f'Ambiguous or missing evaluation adapter for {cid}')
    name = relative(adapters[0]).relative_to('evaluation').as_posix()
    require(relative(name).parts[:2] == (case['track'], cid), f'Wrong adapter namespace: {cid}')
    row = {'case_id': cid, 'primary_class': case['track'], 'adapter': name,
           'adapter_sha256': case['adapter']}
    return (json.dumps(row) + '\n').encode()


def check_routing(root, cid, case):
    path = root / 'evaluation' / 'manifest.jsonl'
    require(path.is_file() and path.resolve(strict=True) == path.absolute(),
            f'Missing or redirected evaluation/manifest.jsonl for {cid}. Reassemble in a new directory.')
    expected = routing_bytes(cid, case)
    require(path.stat().st_size == len(expected) and path.read_bytes() == expected,
            f'Wrong evaluation/manifest.jsonl for {cid}')


def stage_routing(doc, cases):
    added = 0
    for cid, case in doc['cases'].items():
        if case['entry'] != 'score_case.py':
            continue
        # One registry is itself an original locked member. Never rewrite it.
        if 'evaluation/manifest.jsonl' not in case['files']:
            path = cases / cid / 'evaluation' / 'manifest.jsonl'
            with path.open('xb') as stream:
                stream.write(routing_bytes(cid, case))
            added += 1
        check_routing(cases / cid, cid, case)
    return added


def check_previous_route(evaluation, cid, files, adapter_sha):
    """Verify the selected row even when a previous registration uses a shared registry."""
    path = evaluation / 'manifest.jsonl'
    require(path.is_file() and path.resolve(strict=True) == path.absolute(),
            f'Missing or redirected previous evaluation/manifest.jsonl for {cid}')
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    matches = [row for row in rows if row['case_id'] == cid]
    require(len(matches) == 1, f'Expected exactly one evaluation route for {cid}')
    row = matches[0]
    adapter = relative(row['adapter']).as_posix()
    require(row.get('adapter_sha256') == files.get(adapter) == adapter_sha,
            f'Previous evaluator route differs for {cid}')
    runners = {k: v for k, v in files.items()
               if Path(k).name.startswith(('runner-entry', 'runner_entry')) and k.endswith('.json')}
    if runners:
        require(len(runners) == 1 and row.get('runner_entry') in runners
                and row.get('runner_entry_sha256') == runners[row['runner_entry']],
                f'Wrong runner entry for {cid}')
    else:
        require('runner_entry' not in row and 'runner_entry_sha256' not in row,
                f'Unexpected runner entry for {cid}')
    return adapter


def checked_member(root, name, expected):
    """Only open physical files named by a pinned document."""
    path = root / relative(name)
    require(path.is_file() and path.resolve(strict=True) == path.absolute(),
            f'Missing or redirected scoring dependency: {path}')
    check(path, {'bytes': path.stat().st_size, 'sha256': expected})
    return path


def check_generic_inputs(root, adapter, files):
    """Some historical locks cover a digest-bearing adapter but omit its input archives."""
    data = read(checked_member(root, adapter, files[adapter]))
    required = [(row['archive'], row['sha256']) for row in data.get('public_mounts', [])]
    if 'evaluator_archive' in data:
        required.append((data['evaluator_archive'], data['evaluator_sha256']))
    for name, sha in required:
        key = (relative(adapter).parent / relative(name)).as_posix()
        if key in files:
            require(files[key] == sha, f'Conflicting direct and indirect locks: {key}')
        else:
            checked_member(root, key, sha)


def check_native_cache(path, expected):
    """Use the original Alloy/Istio driver digest. Released caches have no links."""
    require(path.is_dir() and path.resolve(strict=True) == path.absolute(),
            f'Missing or redirected offline tree: {path}')
    digest = hashlib.sha256()
    for item in sorted(path.rglob('*')):
        require(not item.is_symlink(), f'Unexpected cache link: {item}')
        if item.is_dir():
            continue
        require(item.is_file(), f'Unsupported cache item: {item}')
        rel = item.relative_to(path).as_posix().encode()
        with item.open('rb') as stream:
            value = bytes.fromhex(record(stream, item.stat().st_size))
        digest.update(rel + b'\0F\0' + value + b'\n')
    require(digest.hexdigest() == expected, f'Offline module contents differ: {path}')


def check_previous_native(root, cid, files, adapter_sha):
    """Check the prior native bindings used when combining 118 + 32."""
    name = f'native-release-routes/{cid}.json'
    require(files.get(name) == adapter_sha, f'Wrong native adapter lock: {cid}')
    route = read(checked_member(root, name, adapter_sha))
    require(route['case_id'] == cid, f'Wrong native case: {cid}')
    if 'runner_binding' not in route:
        return
    spec = route['runner_binding']
    require(files[spec['path']] == spec['sha256'], f'Wrong native binding lock: {cid}')
    index = checked_member(root, spec['path'], spec['sha256'])
    data = read(index)
    require(data['case_id'] == cid, f'Wrong native file index: {cid}')
    members = data['files']
    items = ([(v['path'], v['sha256']) for v in members] if isinstance(members, list)
             else members.items())
    for member, sha in items:
        key = (index.parent.relative_to(root) / relative(member)).as_posix()
        if key in files:
            require(files[key] == sha, f'Conflicting native locks: {key}')
        else:
            checked_member(root, key, sha)
    if 'cache' in data:
        check_native_cache(index.parent / relative(data['cache']), data['cache_sha256'])


def verify_case(root, case, group=None):
    for p, row in case['files'].items():
        if group and not p.startswith(group + '/'):
            continue
        path = root / relative(p)
        require(path.resolve(strict=True) == path.absolute(), f'Unexpected link: {path}')
        check(path, row)
    native = case.get('native')
    if case.get('entry') == 'score_case.py':
        adapter = next(k for k, v in case['files'].items() if v['sha256'] == case['adapter'])
        data = read(root / adapter)
        if 'evaluator_archive' in data:
            target = (Path(adapter).parent / relative(data['evaluator_archive'])).as_posix()
            require(case['files'][target]['sha256'] == data['evaluator_sha256'],
                    f'Incorrect evaluator: {target}')
    if native:
        index = read(root / native['index'])[native['field']]
        for name, h in index.items():
            key = native['base'] + '/' + relative(name).as_posix()
            require(case['files'][key]['sha256'] == h, f'Native input mismatch: {key}')


def verify_tree(doc, installation):
    doc = effective(doc)
    root = installation.resolve(strict=True) / 'cases'
    for c, case in doc['cases'].items():
        verify_case(root / c, case)
        if case['entry'] == 'score_case.py':
            check_routing(root / c, c, case)
    print('TREE_OK cases=32 files=890 locked=781 additional=109 generic_routes=19')


def assemble(doc, args):
    with new_tree(args.out) as tmp:
        root = Path(tmp) / 'tree'
        unpack(doc, args.cache / doc['archives']['supplement']['name'], root)
        stage_kit(doc, args.cache, root / 'cases')
        stage_objects(doc, root / 'cases', args)
        require(stage_routing(doc, root / 'cases') == 18, 'Unexpected routing inventory')
        apply_portable(doc, root / 'cases')
        verify_tree(doc, root)
        publish(root, args.out)
    print('ASSEMBLED', args.out)


def check_modules(root, expected):
    """The pinned Dapr module tree identity includes relative names, types and modes."""
    require(root.is_dir() and root.resolve(strict=True) == root.absolute(),
            f'Expected a real module directory: {root}')
    digest = hashlib.sha256()
    total = count = 0
    for p in sorted(root.rglob('*'), key=lambda x: x.relative_to(root).as_posix()):
        st = p.lstat()
        require(stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode), f'Not a plain entry: {p}')
        is_dir = stat.S_ISDIR(st.st_mode)
        size = 0 if is_dir else st.st_size
        count += 1
        total += size
        digest.update((b'D' if is_dir else b'F') + b'\0' +
                      p.relative_to(root).as_posix().encode() + b'\0' +
                      f'{st.st_mode & 0o777:o}'.encode() + b'\0' + size.to_bytes(8, 'big'))
        if not is_dir:
            with p.open('rb') as src:
                for chunk in iter(lambda: src.read(BLOCK), b''):
                    digest.update(chunk)
    require((count, total, digest.hexdigest()) ==
            (expected['members'], expected['expanded_bytes'], expected['tree']),
            f'Dapr Go module tree differs: {root}')


def dapr_paths(doc, cases):
    """The portable layout: <case>/evaluation and the Go module tree <case>/dapr-gomod."""
    case = effective(doc)['cases'][DAPR]
    base = cases.resolve(strict=True) / DAPR
    path = base / DAPR_BINDING
    check(path, case['files'][DAPR_BINDING])
    binding = read(path)
    native = PurePosixPath(DAPR_BINDING).parent
    for item in binding['inputs'].values():
        row = case['files'].get((native / relative(item['path']).as_posix()).as_posix())
        require(row is not None and row['sha256'] == item['sha256'], 'Incorrect bound Dapr input')
    require(binding['case_id'] == DAPR and binding.get('path_base') == 'contractedge.dapr_portable_binding.v1',
            'Not the portable Dapr binding')
    require(binding['module_cache'] == {'path': DAPR_MODULES, 'tree_sha256': doc['dapr_modules']['tree']},
            'Unknown Dapr module binding')
    return base, base / DAPR_MODULES


def runtime_dapr(doc, cases, action, gomod=None):
    bound, cache = dapr_paths(doc, cases)
    print(f'DAPR_EVALUATION={bound / "evaluation"}\nDAPR_GOMOD={cache}', flush=True)
    if action == 'paths':
        return
    case = effective(doc)['cases'][DAPR]
    verify_case(bound, case, 'evaluation')
    if action == 'install-dapr' and not os.path.lexists(cache):
        require(gomod is not None and gomod.is_dir(),
                'Pass the expanded CE90 gomod directory with --gomod. '
                'Run score.py install --case RW-DAPR-10220 without --fetch-only first.')
        check_modules(gomod, doc['dapr_modules'])
        with new_tree(cache) as tmp:
            target = Path(tmp) / 'gomod'
            shutil.copytree(gomod, target, symlinks=True)
            check_modules(target, doc['dapr_modules'])
            publish(target, cache)
    check_modules(cache, doc['dapr_modules'])
    print('DAPR_PATHS_AND_CACHE_OK')
    return bound / 'evaluation'


def system_env(doc, system):
    head = subprocess.check_output(['git', '-C', str(system), 'rev-parse', 'HEAD'],
                                   text=True).strip()
    require(head in (doc['baseline_commit'], doc['paired_commit']),
            'Use one of the two pinned clean Live checkouts')
    require(not subprocess.check_output(['git', '-C', str(system), 'status', '--porcelain',
                                         '--untracked-files=all', '--', '.']),
            'Uncommitted changes under system/')
    compare_locks(doc, system)
    env = {k: os.environ[k] for k in ('HOME', 'PATH', 'USER', 'LANG', 'LC_ALL',
                                     'DOCKER_HOST', 'XDG_RUNTIME_DIR') if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join(str(system / s) for s in ('src', 'release', 'scripts', '.')),
               PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', MSWEA_SILENT_STARTUP='1')
    return env


def run_release(system, env, script, *options):
    with tempfile.TemporaryDirectory(prefix='live32-empty-') as isolated:
        subprocess.run([sys.executable, '-B', system / 'release' / script, *options],
                       cwd=system, check=True, stdin=subprocess.DEVNULL,
                       env={**env, 'MSWEA_GLOBAL_CONFIG_DIR': isolated})


def previous_roots(admin, cid, cfg):
    """Use the previous registration only as a locator. No stored argv is executed."""
    record_file = admin / (cid + '.json')
    require(not record_file.is_symlink() and record_file.is_file(), f'Missing previous binding: {cid}')
    old = read(record_file)
    args = old['argv_template']
    lock = cfg['score_admin_lock']
    require(old['case_id'] == cid and old['release'] == cfg['score_published_release']
            and old['adapter_sha256'] == cfg['score_identity']['adapter_sha256']
            and old['broken']['sha256'] == cfg['score_public_identity']['broken-source.tar.gz']
            and len(args) == 10 and args[2::2] == ['--evaluation-root', '--case-id', '--patch', '--output']
            and args[5] == cid, f'Previous registration identity differs: {cid}')
    script = Path(args[1])
    roots = (Path(args[3]), script.parents[len(relative(lock['entry']).parts) - 1])
    require(script == roots[1] / lock['entry'], f'Wrong previous tool: {cid}')
    for group, directory in zip(('evaluation', 'tools'), roots):
        require(directory.is_absolute() and directory.resolve(strict=True) == directory,
                f'Invalid {group} directory: {cid}')
        for name, digest in lock[group].items():
            require(old['files'].get(str(directory / relative(name))) == digest,
                    f'Previous asset differs: {cid} {name}')
    if lock['entry'] == 'score_case.py':
        adapter = check_previous_route(roots[0], cid, lock['evaluation'],
                                       cfg['score_identity']['adapter_sha256'])
        check_generic_inputs(roots[0], adapter, lock['evaluation'])
    elif lock['entry'] == 'native_release_score.py':
        check_previous_native(roots[0], cid, lock['evaluation'], cfg['score_identity']['adapter_sha256'])
    return roots


def bind(doc, args):
    require(os.getuid() != 0, 'Use the unprivileged rootless Docker account')
    system = args.system.resolve(strict=True)
    env = system_env(doc, system)
    verify_tree(doc, args.root)
    cases = args.root.resolve() / 'cases'
    supplement_ids = set(doc['cases'])
    registry = read(system / 'release' / 'main140_score_locks.json')
    registry.update(read(system / 'release' / 'cases.json'))
    targets = {}
    if args.existing_admin:
        require(not args.skip_dapr, '--existing-admin requires all 32 cases')
        require(len(registry) == 150 and len(registry.keys() - supplement_ids) == 118,
                'Wrong 150-case registry')
        for c in sorted(registry.keys() - supplement_ids):
            targets[c] = previous_roots(args.existing_admin, c, registry[c])
    for c in doc['cases']:
        if args.skip_dapr and c == DAPR:
            continue
        evaluation = (runtime_dapr(doc, cases, 'verify-dapr') if c == DAPR
                      else cases / c / 'evaluation')
        targets[c] = (evaluation, cases / c / 'tools')
    with new_tree(args.admin) as tmp:
        admin = Path(tmp) / 'admin'
        admin.mkdir(mode=0o700)
        for c, (evaluation, tools) in targets.items():
            run_release(system, env, 'bind_score_assets.py', '--case', c,
                        '--evaluation', evaluation, '--tools', tools, '--admin', admin)
            data = read(admin / (c + '.json'))
            lock = registry[c]['score_admin_lock']
            require(data['case_id'] == c
                    and len(data['files']) == len(lock['evaluation']) + len(lock['tools'])
                    and data.get('score_timeout_seconds') == lock.get('scorer_timeout_seconds'),
                    'Bad binding: ' + c)
            print('BOUND', c, flush=True)
        publish(admin, args.admin)
    print(f"BIND_OK count={len(targets)}/{150 if args.existing_admin else 32} score_calls=0")


def stage_rebuilt(doc, args):
    """Use the selected system's own projector on the exact five public inputs."""
    system = args.system.resolve(strict=True)
    env = system_env(doc, system)
    require(not args.out.resolve().is_relative_to(system.parent), 'Use a private staging root')
    with new_tree(args.out) as tmp:
        tmp = Path(tmp)
        staged = tmp / 'staged'
        staged.mkdir(mode=0o700)
        for track in ('R4', 'R5'):
            spec = doc['archives'][track]
            archive = archive_path(args.cache, spec)
            needed = spec['members'].copy()
            with tarfile.open(archive, 'r|gz') as tf:
                for item in tf:
                    if item.name in needed:
                        require(item.isreg(), 'Expected a regular public asset')
                        with tf.extractfile(item) as src:
                            put(src, tmp / relative(item.name), needed.pop(item.name))
            require(not needed, f'Missing public inputs {list(needed)}')
        for c, files in doc['rebuilt'].items():
            base = tmp / 'rebuilt' / c
            inputs = base / 'inputs'
            with tarfile.open(base / 'public-inputs.tar.gz', 'r|gz') as tf:
                for item in tf:
                    if item.isdir():
                        continue
                    require(item.isreg(), f'Unexpected member {item.name}')
                    name = relative(item.name.removeprefix('./')).as_posix()
                    key = 'task/' + ('original-public-manifest.json' if name == 'manifest.json' else name)
                    if key in files and not name.startswith('dependencies/'):
                        with tf.extractfile(item) as src:
                            put(src, inputs / name, files[key])
            run_release(system, env, 'stage_benchmark.py', '--root', staged, '--case', c,
                        '--task-dir', inputs, '--rebuilt-dependencies', base / 'dependencies')
            for name, spec in files.items():
                check(staged / 'benchmarks' / c / relative(name), spec)
        publish(staged, args.out)
    print('PUBLIC_STAGE_OK cases=5')


def main():
    os.umask(0o077)
    doc = manifest()
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='cmd', required=True)
    for name in ('fetch', 'objects', 'verify', 'unpack', 'stage-public', 'assemble', 'check', 'paths',
                 'install-dapr', 'check-dapr', 'bind'):
        parser = commands.add_parser(name)
        if name in ('fetch', 'objects', 'assemble', 'stage-public'):
            parser.add_argument('--cache', type=Path, required=True)
        if name in ('unpack', 'assemble', 'stage-public'):
            parser.add_argument('--out', type=Path, required=True)
        if name in ('verify', 'unpack'):
            parser.add_argument('--archive', type=Path, required=True)
        if name in ('check', 'paths', 'check-dapr', 'install-dapr', 'bind'):
            parser.add_argument('--root', type=Path, required=True)
        if name in ('verify', 'check', 'assemble', 'bind', 'stage-public'):
            parser.add_argument('--system', type=Path, required=name in ('bind', 'stage-public'))
        if name == 'fetch':
            parser.add_argument('--include-public', action='store_true')
            parser.add_argument('--only-supplement', action='store_true')
        if name == 'assemble':
            parser.add_argument('--work', type=Path, action='append', default=[])
            parser.add_argument('--data', type=Path, action='append', default=[])
            parser.add_argument('--ce90-home', type=Path, default=os.getenv('CE90_HOME'))
        if name == 'install-dapr':
            parser.add_argument('--gomod', type=Path)
        if name == 'bind':
            parser.add_argument('--admin', type=Path, required=True)
            parser.add_argument('--existing-admin', type=Path)
            parser.add_argument('--skip-dapr', action='store_true')
    args = cli.parse_args()
    if args.cmd in ('verify', 'assemble', 'check') and args.system:
        compare_locks(doc, args.system)
    if args.cmd == 'fetch':
        for name, spec in doc['archives'].items():
            if name == 'supplement' or (name == 'kit' and not args.only_supplement) or (
                    name in ('R4', 'R5') and args.include_public):
                fetch(args.cache, spec)
    elif args.cmd == 'objects':
        fetch_objects(doc, args.cache)
    elif args.cmd == 'verify':
        unpack(doc, args.archive)
    elif args.cmd == 'unpack':
        with new_tree(args.out) as tmp:
            tree = Path(tmp) / 'supplement'
            unpack(doc, args.archive, tree)
            publish(tree, args.out)
    elif args.cmd == 'assemble':
        assemble(doc, args)
    elif args.cmd == 'stage-public':
        stage_rebuilt(doc, args)
    elif args.cmd == 'check':
        verify_tree(doc, args.root)
    elif args.cmd == 'bind':
        bind(doc, args)
    else:
        runtime_dapr(doc, args.root.resolve(strict=True) / 'cases', args.cmd,
                     getattr(args, 'gomod', None))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, http.client.HTTPException,
            tarfile.TarError, subprocess.CalledProcessError) as exc:
        sys.exit(f'live32: {exc}')
