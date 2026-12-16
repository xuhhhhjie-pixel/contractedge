"""Read-only plan for staging the R3-R5 cases (no writes, no model calls, no scoring).

For each R3/R4/R5 case of the frozen index: where its public task directory is,
whether every scoring-lock file digest is available from the standalone score
package or its materialized objects, and which Docker images are missing.
"""
import collections
import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path

from benchmark_index import REBUILT, SCORE_LOCK, case_index
from assets import read

HOME = Path.home()
DATASETS = [HOME / 'contractedge-baseline100-20261214/datasets/baseline100-public-20261214',
            HOME / 'contractedge-batch3-20261215/datasets/baseline-batch3-public-20261215']
PACKAGE = HOME / 'ce90-score-20261215/contractedge-r3r5-score'
TARBALL = HOME / 'ce90-score-20261215/contractedge-r3r5-score-20261215.tar.gz'
OBJECTS = HOME / 'ce90-runtime/objects'
out = Path(sys.argv[1])


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 << 20), b''):
            h.update(block)
    return h.hexdigest()


index = case_index()
locks = read(SCORE_LOCK)
rebuilt = read(REBUILT)
manifest = json.loads((PACKAGE / 'manifest.json').read_text())
with tarfile.open(TARBALL) as archive:
    kit = {Path(m.name).name for m in archive.getmembers() if '/payload/' in m.name}
materialized = {p.name for p in OBJECTS.iterdir()} if OBJECTS.is_dir() else set()
package_objects = set(manifest['objects'])
source_archives = manifest['sources']

task_dirs = {}
for root in DATASETS:
    for path in root.glob('**/tasks/*/manifest.json'):
        task_dirs.setdefault(path.parent.name, []).append(path.parent)


def image_ok(reference):
    return subprocess.run(['docker', 'image', 'inspect', reference], capture_output=True).returncode == 0


rows = []
for cid, entry in sorted(index.items()):
    if entry['track'] not in ('R3', 'R4', 'R5'):
        continue
    row = {'case': cid, 'track': entry['track'], 'route': entry['route']}
    want = entry['task_manifest_sha256']
    found = None
    for directory in task_dirs.get(cid, []):
        digest = sha(directory / 'manifest.json')
        if digest == want or (cid in rebuilt and digest == rebuilt[cid].get('task_manifest_sha256')):
            found = directory
            break
    row['public_dir'] = str(found) if found else None
    row['public_candidates'] = len(task_dirs.get(cid, []))
    row['overlay'] = bool(entry.get('overlay_files'))
    row['rebuilt'] = cid in rebuilt
    lock = locks.get(cid)
    if lock is None:
        row['score'] = 'NO_LOCK'
    else:
        admin = lock['score_admin_lock']
        missing = []
        for group in ('evaluation', 'tools'):
            for name, digest in admin[group].items():
                if digest not in kit and digest not in materialized and digest not in package_objects:
                    missing.append(f'{group}/{name}')
        unmaterialized = sum(1 for group in ('evaluation', 'tools') for d in admin[group].values()
                             if d not in kit and d not in materialized)
        row['score_missing'] = missing
        row['score_needs_source_extraction'] = unmaterialized
        row['score_images_missing'] = [i for i in lock['score_images'].values() if not image_ok(i)]
    if found is not None:
        env = found / 'environment.json'
        if env.is_file():
            image = json.loads(env.read_text()).get('runtime_image')
            row['runtime_image'] = image
            row['runtime_image_present'] = image_ok(image) if image else None
    rows.append(row)

out.write_text(''.join(json.dumps(r) + '\n' for r in rows))
print('R3-R5 cases', len(rows))
print('public dir found', sum(bool(r['public_dir']) for r in rows),
      'missing', [r['case'] for r in rows if not r['public_dir']][:12])
print('score files missing', sum(bool(r.get('score_missing')) for r in rows),
      [r['case'] for r in rows if r.get('score_missing')][:8])
print('score files needing extraction from source archives', sum(r.get('score_needs_source_extraction', 0) for r in rows))
print('score image ids missing', sorted({i for r in rows for i in r.get('score_images_missing', [])})[:20])
print('runtime images missing', sorted({r['runtime_image'] for r in rows if r.get('runtime_image_present') is False})[:20])
print('package image ids', list(manifest['images'])[:20])
print(collections.Counter((r['track'], bool(r['public_dir']), not r.get('score_missing')) for r in rows))
