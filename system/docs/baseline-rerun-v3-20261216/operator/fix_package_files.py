"""Complete each bound R3-R5 score root with the package's full per-case score file set.

Score locks pin only some files (for native routes: NATIVE.json, which itself
pins every bundle file by digest), so staging from the locks left routing
registries and native bundles incomplete. For every ready case in the public
score package, each package file (evaluation/... or tools/...) is mapped into
the case's bound evaluation/tools roots. Missing files are materialized from
the content-addressed package (digest-checked); existing files with another
digest are only reported. Cases whose bound adapter differs from the package
(their lock is an older version) are skipped and reported.

Usage: fix_package_files.py check|write
"""
import collections
import json
import sys
import tarfile
from pathlib import Path

import stage_r3r5_rerun as s
from contractedge.dataset.benchmark import file_sha

mode = sys.argv[1]
R = s.RERUN
package = json.loads((s.PACKAGE / 'manifest.json').read_text())
cases = {c['case_id']: c for c in package['cases']}
with tarfile.open(s.TARBALL) as archive:
    payload = {Path(x.name).name: x for x in archive.getmembers() if '/payload/' in x.name and x.isfile()}

summary = collections.Counter()
for cid in (R / 'ready-cases.txt').read_text().split():
    if cid not in cases:
        continue
    row = cases[cid]
    binding = json.loads((R / 'admin' / f'{cid}.json').read_text())
    argv = binding['argv_template']
    tools = Path(argv[1]).parent
    if '--evaluation-root' in argv:
        evaluation = Path(argv[argv.index('--evaluation-root') + 1])
    else:
        evaluation = Path(binding['adapter_path']).parents[2]
    if row.get('adapter_sha256') and row['adapter_sha256'] != binding['adapter_sha256']:
        print('SKIP-OLDER-LOCK', cid)
        continue
    missing, conflict = [], []
    for name, (digest, size) in row['files'].items():
        head, _, rel = name.partition('/')
        base = {'evaluation': evaluation, 'tools': tools}.get(head)
        if base is None:
            conflict.append(('unmapped', name))
            continue
        target = base / rel
        if target.exists():
            if name != 'evaluation/manifest.jsonl' and file_sha(target) != digest:
                conflict.append(('digest', name))
        else:
            missing.append((digest, target, name))
    summary['cases'] += 1
    if missing or conflict:
        print(cid, 'missing', len(missing), 'conflict', conflict[:3], [m[2].split('/')[-1] for m in missing[:4]])
    if mode == 'write':
        for digest, target, name in missing:
            s.place(digest, target, payload, package['objects'])
            if file_sha(target) != digest:
                raise SystemExit(f'{cid}: placed file differs: {name}')
        summary['placed'] += len(missing)
    summary['missing'] += len(missing)
    summary['conflict'] += len(conflict)
print(dict(summary))
