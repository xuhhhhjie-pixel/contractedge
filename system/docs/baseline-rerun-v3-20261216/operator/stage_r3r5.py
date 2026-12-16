"""Stage R3-R5 public tasks and bind their scoring locks into a separate rerun root.

Inputs are read-only: the frozen public datasets (12-14/12-15) and the published
standalone R3-R5 score package (r3r5-score-20261215). Every file is verified by
SHA-256 against the frozen case index or score lock. Files are hard-linked when
possible (same filesystem), so no extra space is used. No model calls, no scoring.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import stage_benchmark
from assets import read
from benchmark_index import SCORE_LOCK, case_index
from contractedge.dataset.benchmark import file_sha

HOME = Path.home()
RERUN = HOME / 'ce-rerun-v3-20261216'
ROOT, ADMIN, SCORE = RERUN / 'assets', RERUN / 'admin', RERUN / 'score-r3r5'
PLAN = RERUN / 'r3r5-plan.jsonl'
PACKAGE = HOME / 'ce90-score-20261215/contractedge-r3r5-score'
TARBALL = HOME / 'ce90-score-20261215/contractedge-r3r5-score-20261215.tar.gz'
OBJECTS = HOME / 'ce90-runtime/objects'
PUBLIC_BY_BATCH = {1: HOME / 'contractedge-baseline100-20261214/datasets/baseline100-public-20261214/batch-1/public',
                   2: HOME / 'contractedge-baseline100-20261214/datasets/baseline100-public-20261214/batch-2/public',
                   3: HOME / 'contractedge-batch3-20261215/datasets/baseline-batch3-public-20261215/batch-3/public'}
RELEASE = Path(__file__).resolve().parent if (Path(__file__).parent / 'live.py').exists() else Path.cwd()


def link_or_copy(source, target, *args, **kwargs):
    target = Path(target)
    if target.is_dir():
        target = target / Path(source).name
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)
    return target


def place(digest, target, payload, objects):
    """Materialize one content-addressed file at target and verify it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if file_sha(target) != digest:
            raise ValueError(f'Conflicting file at {target}')
        return
    candidates = []
    if (OBJECTS / digest).is_file():
        candidates.append(OBJECTS / digest)
    for source in objects.get(digest, {}).get('sources', []):
        public = PUBLIC_BY_BATCH.get(source['batch'])
        if public is not None:
            candidates.append(public / source['member'])
    for candidate in candidates:
        if candidate.is_file() and file_sha(candidate) == digest:
            link_or_copy(candidate, target)
            return
    if digest in payload:
        with tarfile.open(TARBALL) as archive:
            stream = archive.extractfile(payload[digest])
            with target.open('xb') as out:
                shutil.copyfileobj(stream, out)
        if file_sha(target) != digest:
            target.unlink()
            raise ValueError(f'Package payload digest differs: {digest}')
        return
    raise FileNotFoundError(f'No verified source for {digest} ({target.name})')


def main():
    rows = [json.loads(line) for line in PLAN.read_text().splitlines()]
    ready = [r for r in rows if r['public_dir'] and not r.get('score_missing')]
    legacy = read(RELEASE / 'cases.json')
    locks = {**legacy, **read(SCORE_LOCK)}
    manifest = json.loads((PACKAGE / 'manifest.json').read_text())
    objects = manifest['objects']
    with tarfile.open(TARBALL) as archive:
        payload = {Path(m.name).name: m for m in archive.getmembers() if '/payload/' in m.name and m.isfile()}
    stage_benchmark.shutil.copy2 = link_or_copy  # hard links instead of copies, digests still verified
    report = {'public': {}, 'score': {}}
    for row in ready:
        cid = row['case']
        if cid in legacy:
            # Legacy cases install their public asset from downloads, not benchmarks/.
            report['public'][cid] = 'LEGACY_DOWNLOAD_ROUTE'
            continue
        try:
            if (ROOT / 'benchmarks' / cid).exists():
                report['public'][cid] = 'ALREADY'
            else:
                stage_benchmark.stage(ROOT, cid, Path(row['public_dir']))
                report['public'][cid] = 'STAGED'
        except Exception as exc:
            report['public'][cid] = f'{type(exc).__name__}: {exc}'[:300]
            continue
        lock = locks[cid]
        if (ADMIN / f'{cid}.json').exists():
            report['score'][cid] = 'ALREADY'
            continue
        # One root per case: locks of the same release pin different tool versions.
        evaluation, tools = SCORE / cid / 'evaluation', SCORE / cid / 'tools'
        try:
            for group, base in (('evaluation', evaluation), ('tools', tools)):
                for name, digest in lock['score_admin_lock'][group].items():
                    place(digest, base / name, payload, objects)
            result = subprocess.run([sys.executable, str(RELEASE / 'bind_score_assets.py'), '--case', cid,
                                     '--evaluation', str(evaluation), '--tools', str(tools), '--admin', str(ADMIN)],
                                    capture_output=True, text=True, timeout=600)
            report['score'][cid] = 'BOUND' if result.returncode == 0 else ('BIND_FAILED: ' + result.stderr[-300:])
        except Exception as exc:
            report['score'][cid] = f'{type(exc).__name__}: {exc}'[:300]
    (RERUN / 'stage-r3r5-report.json').write_text(json.dumps(report, indent=2) + '\n')
    for group in report:
        values = list(report[group].values())
        print(group, {v: values.count(v) for v in set(v if len(v) < 20 else 'ERROR' for v in values)})
    for group in report:
        for cid, value in report[group].items():
            if value not in ('STAGED', 'ALREADY', 'BOUND', 'LEGACY_DOWNLOAD_ROUTE'):
                print(group, cid, value)


if __name__ == '__main__':
    main()
