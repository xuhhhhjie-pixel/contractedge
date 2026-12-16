"""Add the evaluator registry (evaluation/manifest.jsonl) to staged R3-R5 score roots.

score_case.py routes a case through <evaluation-root>/manifest.jsonl, which the
score locks do not list, so asset staging never placed it. Rows come verbatim
from each case's own manifest in the public score package (content-addressed),
are checked against the bound adapter digest and the files under the root, and
are merged per root. A root whose manifest already exists (it is then locked by
some case) is never modified; its unregistered cases are reported.

Usage: fix_manifests.py check|write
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
FALLBACK = Path.home() / 'contractedge-official-pilot-20261020/active-case/package/R3-quality30-full-20261019/evaluation/manifest.jsonl'
store = R / 'manifest-objects'
store.mkdir(mode=0o700, exist_ok=True)

groups = collections.defaultdict(list)
for cid in (R / 'ready-cases.txt').read_text().split():
    binding = json.loads((R / 'admin' / f'{cid}.json').read_text())
    argv = binding['argv_template']
    if Path(argv[1]).name != 'score_case.py':
        continue  # native_release_score.py routes without the registry
    root = Path(argv[argv.index('--evaluation-root') + 1])
    manifest = root / 'manifest.jsonl'
    if manifest.exists():
        rows = [json.loads(x) for x in manifest.read_text().splitlines() if x.strip()]
        if sum(r['case_id'] == cid for r in rows) == 1:
            continue
    digest = cases[cid]['files']['evaluation/manifest.jsonl'][0]
    copy = store / digest
    s.place(digest, copy, payload, package['objects'])
    rows = [json.loads(x) for x in copy.read_text().splitlines() if x.strip()]
    mine = [r for r in rows if r['case_id'] == cid]
    if len(mine) != 1:
        raise SystemExit(f'{cid}: package manifest has {len(mine)} rows for the case')
    row = mine[0]
    if 'adapter' in row and row['adapter_sha256'] != binding['adapter_sha256']:
        # Cases recovered from the October quality30 package keep its registry row.
        older = [json.loads(x) for x in FALLBACK.read_text().splitlines() if x.strip()]
        older = [r for r in older if r['case_id'] == cid and r.get('adapter_sha256') == binding['adapter_sha256']]
        if len(older) != 1:
            raise SystemExit(f'{cid}: no unique registry row for the bound adapter')
        row = older[0]
    if 'adapter' in row:
        adapter = root / row['adapter']
        if not (adapter.is_file() and file_sha(adapter) == row['adapter_sha256'] == binding['adapter_sha256']):
            raise SystemExit(f'{cid}: adapter row does not match the bound adapter')
    if 'runner_entry' in row and not (root / row['runner_entry']).exists():
        raise SystemExit(f'{cid}: runner entry missing under the root')
    groups[root].append((cid, row, len(rows)))

for root, items in sorted(groups.items()):
    manifest = root / 'manifest.jsonl'
    names = [cid for cid, _, _ in items]
    if manifest.exists():
        print('LOCKED-ROOT', root, 'unregistered:', names)
        continue
    body = ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n'
                   for _, row, _ in sorted(items, key=lambda x: x[0]))
    print('WRITE' if mode == 'write' else 'WOULD-WRITE', root, len(items), 'rows', names[:4],
          'package rows per case:', sorted({n for _, _, n in items}))
    if mode == 'write':
        with manifest.open('x') as stream:
            stream.write(body)
