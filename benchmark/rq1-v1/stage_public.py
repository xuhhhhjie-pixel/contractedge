#!/usr/bin/env python3
"""Export verified public batches to the supplemental system workspace format.

Five older routes are separately installed by the system's assets.py. Use a
fresh output directory. This command never runs a model, Docker or an evaluator.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from ce_rq1 import BATCHES, TAG, catalog, for_release, require

LEGACY = {
    'R3-KUSTOMIZE-5940', 'R3-KUSTOMIZE-6237', 'RW-KUBE-STATE-METRICS-2955',
    'RW-OTEL-COLLECTOR-10795', 'RW-TEMPO-6435',
}


def project(folder, destination, tool, row):
    folder = tool.local(folder / 'public', row['task_path'])
    target = tool.local(destination, 'benchmarks/' + row['case_id'])
    task = target / 'task'
    task.mkdir(mode=0o700, parents=True)
    for name, entry in row['files'].items():
        path = tool.local(task, name)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tool.local(folder, name).open('rb') as src, path.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        path.chmod(entry['mode'])
        tool.check_file(path, entry['sha256'], entry['bytes'])
    member = {k: row[k] for k in
              ('case_id', 'primary_class', 'source_sha256', 'task_manifest_sha256')}
    member['task_path'] = 'task'
    tool.write_new(target / 'manifest.jsonl', json.dumps(member, sort_keys=True, separators=(',', ':')) + '\n')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='ce_rq1.py installation')
    parser.add_argument('--output', type=Path, required=True, help='Fresh system public root')
    parser.add_argument('--batch', type=int, choices=BATCHES, action='append', help='Default: all three')
    args = parser.parse_args()
    root, out = args.root.resolve(strict=True), args.output.absolute()
    require(out.parent.is_dir() and not out.is_symlink() and not out.exists()
            and not out.resolve().is_relative_to(root), 'Use a fresh output outside the installation')
    selected = args.batch or list(BATCHES)
    require(selected == sorted(set(selected)), 'Use each batch once in increasing order')
    _, batches = catalog()
    count, legacy = 0, []
    with tempfile.TemporaryDirectory(prefix='.ce-public-', dir=out.parent) as tmp:
        stage = Path(tmp) / 'output'
        for b in selected:
            tool, _, _, rows = batches[b]
            for_release(tool)
            folder = tool.local(root, f'batch-{b}')
            tool.check_batch(folder, rows)
            for row in rows:
                if row['case_id'] in LEGACY:
                    legacy.append(row['case_id'])
                else:
                    project(folder, stage, tool, row)
                    count += 1
        require(count + len(legacy) == 50 * len(selected)
                and (len(selected) < 3 or set(legacy) == LEGACY), 'Bad projection')
        require(not out.is_symlink() and not out.exists(), 'Destination changed')
        stage.rename(out)
    print(json.dumps(dict(dataset=TAG, batches=selected, projected=count, needs_assets_py=legacy)))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        sys.exit(f'stage_public: {exc}')
