"""Read-only asset audit for every registered case (no model calls, no scoring).

For each case: public task staging (live.case_assets), administrator scoring
binding (live.score_binding), and presence of the method/public-runtime images.
Writes one JSON line per case and prints a summary by track and failure stage.
"""
import collections
import json
import subprocess
import sys
from pathlib import Path

import live
from benchmark_index import case_ids, case_index

root, admin, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
index = case_index()
legacy = live.read(live.HERE / 'cases.json')
images_present = set(subprocess.check_output(['docker', 'image', 'ls', '--no-trunc', '--format', '{{.ID}}'],
                                             text=True).split())
digests_present = set(subprocess.check_output(
    ['docker', 'image', 'ls', '--digests', '--no-trunc', '--format', '{{.Repository}}@{{.Digest}}'], text=True).split())


def image_ok(reference):
    result = subprocess.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', reference],
                            capture_output=True, text=True, timeout=30)
    return result.returncode == 0


rows = []
for cid in case_ids():
    track = index.get(cid, {}).get('track') or ('legacy-' + cid.split('-')[0])
    route = index.get(cid, {}).get('route') or 'legacy'
    row = {'case': cid, 'track': track, 'route': route,
           'benchmark_dir': (root / 'benchmarks' / cid).is_dir(), 'admin_file': (admin / f'{cid}.json').is_file()}
    try:
        config, profile, *_ = live.case_assets(root, cid, 'BASELINE')
        row['public'] = 'OK'
        runtime = config['public_runtime'].get('runtime_image')
        row['method_image'] = image_ok(profile['method_image'])
        row['runtime_image'] = image_ok(runtime) if runtime else None
    except Exception as exc:  # report the first failing stage only
        row['public'] = f'{type(exc).__name__}: {exc}'[:200]
        config = None
    if config is not None:
        try:
            live.score_binding(admin, cid, config)
            row['score'] = 'OK'
        except Exception as exc:
            row['score'] = f'{type(exc).__name__}: {exc}'[:200]
    rows.append(row)

with out.open('w') as stream:
    for row in rows:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')

print('cases', len(rows))
summary = collections.Counter()
for row in rows:
    stage = ('READY' if row.get('public') == 'OK' and row.get('score') == 'OK'
             and row.get('method_image') and row.get('runtime_image') is not False
             else 'PUBLIC_MISSING' if row.get('public') != 'OK'
             else 'SCORE_MISSING' if row.get('score') != 'OK' else 'IMAGE_MISSING')
    row['stage'] = stage
    summary[(row['track'], stage)] += 1
for key in sorted(summary):
    print(*key, summary[key])
reasons = collections.Counter((r['stage'], (r.get('score') if r['stage'] == 'SCORE_MISSING' else r.get('public'))[:90])
                              for r in rows if r['stage'] in ('PUBLIC_MISSING', 'SCORE_MISSING'))
for (stage, reason), n in reasons.most_common(12):
    print(stage, n, reason)
