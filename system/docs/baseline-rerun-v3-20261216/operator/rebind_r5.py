"""Give the score_case R5 cases that share the locked r5 root their own score root.

The shared r5-v3.4-rebuilt evaluation root holds RW-TEMPO-6509's locked
manifest.jsonl (one row), so the other score_case cases there cannot be
registered in it. For each such case: hard-link exactly its bound files into
score-r3r5/<case>/{evaluation,tools}, add its registry row from the public
score package, move the old binding aside, and bind again with the release's
bind_score_assets.py (which re-checks every file against the case's score lock).

Usage: rebind_r5.py CASE...
"""
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import stage_r3r5_rerun as s
from contractedge.dataset.benchmark import file_sha

R = s.RERUN
ADMIN = R / 'admin'
ASIDE = R / 'admin-superseded-20261216'
package = json.loads((s.PACKAGE / 'manifest.json').read_text())
rows_by_case = {c['case_id']: c for c in package['cases']}
with tarfile.open(s.TARBALL) as archive:
    payload = {Path(x.name).name: x for x in archive.getmembers() if '/payload/' in x.name and x.isfile()}
ASIDE.mkdir(mode=0o700, exist_ok=True)

for cid in sys.argv[1:]:
    old_path = ADMIN / f'{cid}.json'
    binding = json.loads(old_path.read_text())
    argv = binding['argv_template']
    old_eval = Path(argv[argv.index('--evaluation-root') + 1])
    old_tools = Path(argv[1]).parent
    new = s.SCORE / cid
    ev, tl = new / 'evaluation', new / 'tools'
    if new.exists():
        raise SystemExit(f'{cid}: {new} already exists')
    for name, digest in binding['files'].items():
        path = Path(name)
        base, target_root = (old_eval, ev) if path.is_relative_to(old_eval) else (old_tools, tl)
        if not path.is_relative_to(base) or file_sha(path) != digest:
            raise SystemExit(f'{cid}: bound file outside the roots or changed: {name}')
        target = target_root / path.relative_to(base)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(path, target)
    digest = rows_by_case[cid]['files']['evaluation/manifest.jsonl'][0]
    copy = R / 'manifest-objects' / digest
    s.place(digest, copy, payload, package['objects'])
    mine = [json.loads(x) for x in copy.read_text().splitlines() if x.strip() and json.loads(x)['case_id'] == cid]
    if (len(mine) != 1 or mine[0]['adapter_sha256'] != binding['adapter_sha256']
            or file_sha(ev / mine[0]['adapter']) != binding['adapter_sha256']):
        raise SystemExit(f'{cid}: registry row does not match the bound adapter')
    (ev / 'manifest.jsonl').write_text(json.dumps(mine[0], ensure_ascii=False, sort_keys=True) + '\n')
    os.rename(old_path, ASIDE / old_path.name)
    result = subprocess.run([sys.executable, 'bind_score_assets.py', '--case', cid, '--evaluation', str(ev),
                             '--tools', str(tl), '--admin', str(ADMIN)], capture_output=True, text=True, timeout=900)
    if result.returncode:
        os.rename(ASIDE / old_path.name, old_path)
        raise SystemExit(f'{cid}: bind failed, old binding restored: {result.stderr[-400:]}')
    fresh = json.loads(old_path.read_text())
    print(cid, 'REBOUND', fresh['argv_template'][3], 'files', len(fresh['files']),
          'adapter_same', fresh['adapter_sha256'] == binding['adapter_sha256'])
