#!/usr/bin/env python3
"""Public, offline-after-install ContractEdge R3–R5 patch scoring."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

if sys.version_info < (3, 10):
    raise SystemExit("Python 3.10+ required.")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ce90_assets import TAGS, checked, get_images, get_public, local, require, sha
from ce90_dapr import read_index, restore
from ce90_engine import bounded, parse
from ce90_modules import verify_tree
from ce90_pack import materialize
from ce90_run import (
    SETTLED,
    aggregate,
    batch_inputs,
    build_summary,
    comparison,
    execute,
    exclusive,
    load_run,
    make_plan,
)

MANIFEST_SHA256 = 'a6dff3d496418444f5dd80062a3ec6e81603d1dee079efdd0877982610019872'
DEFAULT_HOME = Path(
    os.environ.get('CE90_HOME', str(Path.home() / '.local/share/contractedge/r3r5-score-20261215'))
)


def catalog():
    data = bounded(HERE / 'manifest.json', 8 * 2**20)
    require(hashlib.sha256(data).hexdigest() == MANIFEST_SHA256, 'Wrong manifest for this launcher')
    m = parse(data)
    require(
        m['schema'] == 'contractedge.standalone-score.1' and m['release'] == 'r3r5-score-20261215',
        'Wrong release version',
    )
    rows = m['cases']
    require(
        [r['position'] for r in rows] == list(range(61, 151))
        and len({r['case_id'] for r in rows}) == 90
        and Counter(r['primary_class'] for r in rows) == {'R3': 30, 'R4': 30, 'R5': 30},
        'Incomplete case list',
    )
    for row in rows:
        require(
            row['batch'] == (2 if row['position'] <= 100 else 3) and row['dataset_tag'] in TAGS,
            'Dataset identity mismatch',
        )
    return m


def selected(m, args):
    rows = m['cases']
    if getattr(args, 'case', None):
        names = set(args.case)
        rows = [r for r in rows if r['case_id'] in names or str(r['position']) in names]
        require(len(rows) == len(args.case), 'Unknown or repeated case. Use list to check IDs.')
    if getattr(args, 'track', None):
        rows = [r for r in rows if r['primary_class'] == args.track]
    if getattr(args, 'batch', None):
        rows = [r for r in rows if r['batch'] == args.batch]
    require(rows, 'Empty case selection')
    return rows


def requirements(m, rows):
    ids = {v[0] for row in rows for v in row['files'].values()}
    for row in rows:
        if 'public_pack' in row:
            ids.discard(row['public_pack']['sha256'])
            ids.update(r['sha256'] for r in row['public_pack']['members'])
        for field in ('expanded_cache', 'module_cache'):
            if field in row:
                ids.add(row[field]['archive'])
    require(ids <= (m['kit'].keys() | m['objects'].keys()), 'Unknown input object')
    objects = {k: m['objects'][k] for k in sorted(ids & m['objects'].keys())}
    attached = {k: m['kit'][k] for k in sorted(ids & m['kit'].keys())}
    refs = {}
    for row in rows:
        for name, digest in row['images'].items():
            require(refs.setdefault(name, digest) == digest, 'Conflicting image pin')
    return objects, attached, refs


def verify_program(m):
    """Check packaged code, manifest and complete list of attached score assets."""
    sums = bounded(local(HERE, 'SHA256SUMS'), 2**20).decode('utf-8').splitlines()
    pins = {}
    for line in sums:
        digest, sep, name = line.partition('  ')
        require(
            sep and name not in pins and re.fullmatch('[0-9a-f]{64}', digest),
            'Malformed distribution checksum list',
        )
        path = local(HERE, name)
        pins[name] = digest
        if not name.startswith(('extra/', 'payload/')):
            require(path.is_file() and sha(path) == digest, 'Program or index changed: ' + name)
    required = {
        'score.py',
        'manifest.json',
        'native_score_result.py',
        'scorer/model.py',
        'scorer/patches.py',
        'scorer/__init__.py',
        'ce90_assets.py',
        'ce90_modules.py',
        'ce90_pack.py',
        'ce90_run.py',
        'ce90_dapr.py',
        'ce90_engine.py',
    }
    require(
        required <= pins.keys() and pins['manifest.json'] == MANIFEST_SHA256,
        'Incomplete or inconsistent code distribution',
    )
    expected = {'payload/' + h: h for h in m['kit']}
    for a in m['images'].values():
        if a['tag'] == m['release']:
            expected['extra/' + a['name']] = a['sha256']
    for row in m['cases']:
        if 'module_cache' in row:
            a = row['module_cache']
            expected['extra/' + a['name']] = a['sha256']
    require(
        {n: h for n, h in pins.items() if n.startswith(('extra/', 'payload/'))} == expected,
        'Unexpected scoring material in checksum list',
    )
    for family in ('payload', 'extra'):
        directory = local(HERE, family)
        require(
            directory.is_dir()
            and {family + '/' + f.name for f in directory.iterdir()}
            == {n for n in expected if n.startswith(family + '/')},
            'Unexpected attached file list',
        )


def verify_adapter_inputs(row, adapter):
    """Follow the adapter's own references, even when upstream file lists omit a dependency."""
    require(adapter['case_id'] == row['case_id'], 'Adapter and case disagree')
    root = Path('evaluation') / Path(row['adapter']).parent
    references = [
        (adapter['broken_archive'], adapter['broken_sha256']),
        (adapter['evaluator_archive'], adapter['evaluator_sha256']),
        *((a['archive'], a['sha256']) for a in adapter['public_mounts']),
    ]
    for rel, digest in references:
        require(
            isinstance(rel, str)
            and rel
            and not Path(rel).is_absolute()
            and '..' not in rel.split('/')
            and Path(rel).as_posix() == rel
            and '\\' not in rel,
            'Invalid artifact reference',
        )
        obj = row['files'].get((root / rel).as_posix())
        require(
            obj and obj[0] == digest,
            f"Missing or mismatched runtime input for {row['case_id']}: {rel}",
        )
    require(
        {adapter['image_digest'], adapter['evaluator_image_digest']} <= set(row['images'].values()),
        'Adapter requires an unregistered image',
    )


def verify_package(m, rows):
    payload = local(HERE, 'payload')
    require(
        payload.is_dir(),
        'Scoring material missing. Download the .tar.gz release, not the Git source archive.',
    )
    verify_program(m)
    objects, attached, refs = requirements(m, rows)
    for h, size in attached.items():
        checked(local(payload, h), h, size)
    for h in set(refs.values()):
        spec = m['images'][h]
        if spec['tag'] not in TAGS:
            require(spec['tag'] == m['release'], 'Unexpected image release')
            checked(local(HERE / 'extra', spec['name']), spec['sha256'], spec['bytes'])
    for row in rows:
        if row['entry'] == 'score_case.py':
            adapter_file = local(payload, row['adapter_sha256'])
            verify_adapter_inputs(row, parse(bounded(adapter_file, 2**20)))
        if 'module_cache' in row:
            read_index(HERE / 'extra', row['module_cache'])
    return objects, attached, refs


def ready(m, rows, home, args):
    installing = args.command == 'install'
    fetch_only = bool(getattr(args, 'fetch_only', False))
    cache = args.cache.expanduser().resolve() if getattr(args, 'cache', None) else local(home, 'cache')
    roots = [r.expanduser().resolve() for r in getattr(args, 'data', [])]
    require(all(p.is_dir() for p in roots), 'Invalid --data folder')
    objects, attached, refs = verify_package(m, rows)
    store = local(home, 'objects')
    offline = not installing or args.offline
    if installing:
        store.mkdir(mode=0o700, parents=True, exist_ok=True)
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        get_public(objects, m['sources'], roots, cache, store, offline)
    else:
        for digest, spec in objects.items():
            checked(local(store, digest), digest, spec['bytes'])
    for row in rows:
        if 'public_pack' in row:
            materialize(store, row['public_pack'], installing)
        if 'module_cache' in row:
            root = local(home, 'gomod')
            if installing:
                restore(
                    row['module_cache'],
                    HERE / 'extra',
                    store,
                    root,
                    cache,
                    offline,
                    args.proxy,
                    fetch_only,
                )
            else:
                verify_tree(root, row['module_cache'])
    if not fetch_only:
        require(shutil.which('git') and shutil.which('docker'), 'Git and Docker CLI are required')
    get_images(
        m['images'],
        refs,
        roots,
        cache,
        offline,
        HERE / 'extra',
        load=installing,
        download_only=fetch_only,
    )
    return dict(
        cases=len(rows),
        score_objects=len(attached),
        public_objects=len(objects),
        images=len(set(refs.values())),
        release=m['release'],
        status='FETCHED_ONLY' if fetch_only else 'READY',
    )


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest='command', required=True)
    for cmd in ('list', 'check-package', 'install', 'verify', 'audit', 'score', 'summary', 'compare'):
        t = commands.add_parser(cmd)
        if cmd not in ('summary', 'compare'):
            g = t.add_mutually_exclusive_group(required=cmd not in ('list', 'check-package'))
            g.add_argument('--all', action='store_true')
            g.add_argument('--track', choices=['R3', 'R4', 'R5'])
            g.add_argument('--batch', type=int, choices=[2, 3])
            g.add_argument(
                '--case', action='append', help='Case ID or position (61..150). Repeatable.'
            )
        if cmd in ('install', 'verify', 'score'):
            t.add_argument(
                '--home', type=Path, default=DEFAULT_HOME, help='Installation directory, or CE90_HOME'
            )
        if cmd == 'list':
            t.add_argument('--json', action='store_true')
        if cmd == 'install':
            t.add_argument(
                '--data', type=Path, action='append', default=[], help='Existing ce100/ce3 DATA root'
            )
            t.add_argument('--cache', type=Path, help='Directory with cached release tar files')
            t.add_argument(
                '--offline', action='store_true', help='Do not contact release or module servers'
            )
            t.add_argument(
                '--fetch-only', action='store_true', help='Prepare offline cache without Docker'
            )
            t.add_argument(
                '--proxy',
                choices=['official', 'cn'],
                default='official',
                help='First public mirror for Dapr modules, with fallback to the other',
            )
        if cmd in ('score', 'audit'):
            inp = t.add_mutually_exclusive_group(required=True)
            inp.add_argument(
                '--handoff', type=Path, action='append', help='Batch handoff or DATA root. Repeatable.'
            )
            inp.add_argument('--patch', type=Path, help='UTF-8 Git patch for one case, max 4 MiB')
            t.add_argument(
                '--method', help='e.g. swe-agent or openhands-codeact. Defaults to manual for --patch'
            )
        if cmd in ('score', 'summary', 'compare'):
            t.add_argument('--out', type=Path, required=True)
        if cmd == 'score':
            t.add_argument(
                '--work', type=Path, help='Private temporary workspace visible to local Docker'
            )
            t.add_argument('--resume', action='store_true', help='Same plan, untouched cases only')
        if cmd == 'compare':
            t.add_argument('--left', type=Path, required=True)
            t.add_argument('--right', type=Path, required=True)
    return p


def result_code(report):
    return 0 if set(report['totals']['counts']) <= SETTLED else 2


def show(obj):
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True))


def main(argv=None):
    if hasattr(os, 'umask'):
        os.umask(0o077)
    args = parser().parse_args(argv)
    cmd = args.command
    m = catalog()
    if cmd in ('summary', 'compare'):
        if cmd == 'summary':
            out = args.out.expanduser().resolve()
            require(out.is_dir(), 'Result directory missing')
            with exclusive(out):
                report = aggregate(*load_run(out, m, MANIFEST_SHA256), out)
            show(report['totals'])
            return result_code(report)
        runs = [
            build_summary(*load_run(d.expanduser().resolve(), m, MANIFEST_SHA256))
            for d in (args.left, args.right)
        ]
        out = args.out.expanduser().resolve()
        report = comparison(*runs, out)
        show({k: v for k, v in report.items() if k != 'cases'})
        return max(result_code(x) for x in runs)
    rows = selected(m, args)
    if cmd == 'list':
        records = [
            {
                k: r[k]
                for k in (
                    'position',
                    'case_id',
                    'primary_class',
                    'batch',
                    'case_version',
                    'dataset_tag',
                    'entry',
                    'release',
                )
            }
            for r in rows
        ]
        if args.json:
            show(records)
        else:
            print('\t'.join(records[0]))
            for row in records:
                print('\t'.join(map(str, row.values())))
        return 0
    if cmd == 'check-package':
        public, attached, refs = verify_package(m, rows)
        show(
            dict(
                release=m['release'],
                manifest_sha256=MANIFEST_SHA256,
                cases=len(rows),
                score_objects=len(attached),
                public_objects_required=len(public),
                status='PACKAGE_OK',
            )
        )
        return 0
    if cmd in ('score', 'audit'):
        method = args.method or ('manual' if args.patch else None)
        require(method, 'Use --method with --handoff')
        roots = [x.expanduser().resolve() for x in (args.handoff or [])]
        inputs = batch_inputs(rows, method, roots, args.patch)
        plan = make_plan(rows, method, inputs, MANIFEST_SHA256)
        missing = [key for key, item in inputs.items() if item is None]
        if cmd == 'audit':
            show(
                dict(
                    method=method,
                    planned=len(rows),
                    missing=missing,
                    deliveries=dict(Counter(t['delivery'] for t in plan['cases'])),
                )
            )
            return 2 if missing else 0
        out = args.out.expanduser().resolve()
        require(
            args.resume == out.exists(),
            'Select a new output directory, or use --resume with an existing plan',
        )
        require(
            not any(out.is_relative_to(p) for p in roots), 'Keep scoring results outside the handoff'
        )
        require(any(inputs.values()), 'No matching submissions. Check --method and --handoff.')
    home = args.home.expanduser().resolve()
    if cmd in ('install', 'verify'):
        show(ready(m, rows, home, args))
        return 0
    work = args.work.expanduser().resolve() if args.work else local(home, 'tmp')
    for folder in (home, work, out):
        require(
            not any(c in str(folder) for c in ',:\r\n'), 'Unsupported character in Docker mount path'
        )
    require(
        not out.is_relative_to(HERE / 'payload')
        and not out.is_relative_to(HERE / 'extra')
        and not out.is_relative_to(home / 'objects'),
        'Do not write results to an input store',
    )
    ready(m, [r for r in rows if inputs[r['case_id']] is not None], home, args)
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = execute(
        m,
        MANIFEST_SHA256,
        rows,
        plan,
        inputs,
        out,
        home / 'objects',
        HERE / 'payload',
        work,
        args.resume,
    )
    show(report['totals'])
    return result_code(report)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RuntimeError,
        tarfile.TarError,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
    ) as exc:
        print(f'ce90: {exc}', file=sys.stderr)
        raise SystemExit(2)
