"""Audit an untouched no-transport 32-case prepare_round directory. No execution."""
import argparse
import hashlib
from pathlib import Path

from live32 import HERE, effective, manifest, read, require

SELECTION = 'e1d2882625ac3eed5759760e1b077ef547836811025b58723469777ac5294f70'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    root = root.resolve(strict=True)
    doc = effective(manifest())
    selection = HERE / 'check-32.selection.json'
    require(sha(selection) == sha(root / 'SELECTION.json') == SELECTION, 'Selection changed')
    plan = read(selection)
    release = read(root / 'ROUND.json')
    entries = read(root / 'ENTRIES.json')
    require(release['system_commit'] in (doc['baseline_commit'], doc['paired_commit'])
            and release['dataset'] == doc['dataset_commit']
            and release['mode'] == 'baseline'
            and release['rerun_standard'] == plan['rerun_standard']
            and release['selection_sha256'] == SELECTION
            and entries['round_sha256'] == sha(root / 'ROUND.json'), 'Release mismatch')
    for forbidden in ('ROUND_APPROVAL.json', 'EXECUTION_LOCK.json', 'ROUND_UNIT_CLAIM.json'):
        require(not any(root.rglob(forbidden)), f'Only use with an unclaimed preparation: {forbidden}')
    seen = set()
    for i, (unit, frozen, entry) in enumerate(zip(plan['units'], release['units'],
                                                  entries['units'], strict=True), 1):
        name = f'unit-{i:02d}'
        path = root / name / 'batch' / 'freeze.json'
        state = 'PASS' if i == 1 else 'WAITING_FOR_REAL_PREDECESSOR'
        require(entry['preflight_state'] == state and entry['number'] == i == frozen['number']
                and Path(entry['path']) == path and not path.is_symlink()
                and sha(path) == entry['sha256'] == frozen['freeze_sha256'], name)
        batch = read(path)
        order = [c + '.BASELINE' for c in unit['case_order']]
        require(entry['order'] == batch['order'] == order
                and batch['seed'] == unit['planning_seed_only'], f'Order or seed changed: {name}')
        for cid, slot, row in zip(unit['case_order'], frozen['slots'], entry['slots'], strict=True):
            expected = cid + '.BASELINE'
            require(cid not in seen and slot['case'] == cid and slot['arm'] == 'BASELINE'
                    and row['slot'] == expected == slot['slot'], f'Duplicate or wrong role: {cid}')
            seen.add(cid)
            prefix = root / 'preparation' / f'{name}.{expected}.describe'
            path = Path(str(prefix) + '.stdout')
            require(Path(row['admin_describe']) == path and not path.is_symlink()
                    and read(Path(str(prefix) + '.exit.json'))['exit_code'] == 0, cid)
            receipt = read(path)
            case = doc['cases'][cid]
            require(receipt['case'] == cid and receipt['slot'] == expected
                    and receipt['asset_count'] == case['locked']
                    and receipt['adapter_sha256'] == case['adapter']
                    and receipt['score_invocations'] == 0, f'Unexpected describe: {cid}')
    require(seen == set(doc['cases']), 'Incomplete coverage')
    print(f"PREPARE_OK cases={len(seen)} units={len(plan['units'])} "
          f"score_invocations=0 system={release['system_commit']}")


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    try:
        verify(cli.parse_args().root)
    except (ValueError, KeyError, OSError) as exc:
        cli.error(str(exc))
