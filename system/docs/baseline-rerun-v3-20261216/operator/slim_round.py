"""Slim a closed rerun round in place: remove the two regenerable source trees per Live.

Removed per Live directory: candidate/ (the final workspace) and clean-broken/
(the clean replay of the sealed patch). Both are reproducible from the frozen
broken source plus candidate.patch, and delivery.json keeps their tree hashes.
Everything else (patch, trajectory, requests, money, audit, delivery, score
results, receipts, logs) stays. A slimmed.json receipt is written per Live.

Refuses unless every claimed unit has a terminal state and no driver is running
for the round. Files owned by container sub-UIDs are removed through the
rootless Docker daemon (container root maps to this user).

Usage: slim_round.py ROUND_DIR...
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DOCKER = {'DOCKER_HOST': 'unix:///run/user/1009/docker.sock'}
IMAGE = 'contractedge/ce100-swe-golang:20261214c'


def size(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def remove(path):
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        subprocess.run(['docker', 'run', '--rm', '--network=none', '-v', f'{path.parent}:/p', IMAGE,
                        'rm', '-rf', f'/p/{path.name}'], env={**os.environ, **DOCKER}, check=True,
                       capture_output=True, timeout=1800)
    if path.exists():
        raise SystemExit(f'could not remove {path}')


for arg in sys.argv[1:]:
    root = Path(arg).resolve()
    number = int(root.name.split('-')[1])
    running = subprocess.run(['pgrep', '-f', f'rerun_driver.py {number}( |$)'], capture_output=True, text=True)
    if running.stdout.strip():
        raise SystemExit(f'{root.name}: a driver is running for this round')
    units = sorted(root.glob('unit-*'))
    for unit in units:
        claimed = (unit / 'ROUND_UNIT_CLAIM.json').exists()
        if claimed and not (unit / 'logs' / 'BATCH_TERMINAL.json').exists():
            raise SystemExit(f'{unit}: claimed without a terminal state')
    freed = 0
    for live in sorted(root.glob('unit-*/batch/live-*')):
        if not live.is_dir() or live.name.endswith('.method-cache') or live.name == 'live-supervision':
            continue
        receipt = live / 'slimmed.json'
        if receipt.exists():
            continue
        delivery = json.loads((live / 'delivery.json').read_text()) if (live / 'delivery.json').exists() else {}
        removed = {}
        for name in ('candidate', 'clean-broken'):
            target = live / name
            if target.is_dir():
                removed[name] = size(target)
                remove(target)
        freed += sum(removed.values())
        receipt.write_text(json.dumps({
            'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
            'removed_bytes': removed,
            'reproducible_from': 'frozen broken source + candidate.patch',
            'delivery_status': delivery.get('status'), 'candidate_tree': delivery.get('candidate_tree'),
            'replay_tree': delivery.get('replay_tree'), 'final_source_sha256': delivery.get('final_source_sha256'),
            'patch_sha256': delivery.get('patch_sha256')}, indent=1) + '\n')
    print(f'{root.name} slimmed, freed {freed / 1024 ** 3:.2f} GiB', flush=True)
