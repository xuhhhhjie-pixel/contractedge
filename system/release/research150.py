"""Verify or materialize the fixed research-only panel. Never prepare a run."""
import argparse
from collections import Counter, namedtuple
from hashlib import sha256
import json
from pathlib import Path

import benchmark_index as public
import research_selection as selection
from host_admission import WAIT_POLICY
from contractedge.graph_repair.harness import investigation, ordinary_batch, public_feedback, rerun_standard
from contractedge.graph_repair.harness import post_edit_public_pair as post


VERSION = 'research150-v1'
MASTER = Path(__file__).resolve().parents[2] / 'docs/research/RESEARCH_150.v1.json'
# Position, original unit, original seed and case ID, in the three published batches.
ORDER = 'ba604d32da4b9fe8cdb6119981a7e56a3a05b24028592bb0617d02a796079c86'
INDEX = '0344ada9d8a51009057f5fdc7b661c2d828e3b21b4f54489d7e847fbe9f36746'
BATCH_FILES = {
    'baseline100/batch-1.jsonl': 'f3ef39da4acd9c9832617e864c9905959ff070252ff91f7c4ca417fb96a95338',
    'baseline100/batch-2.jsonl': '3b0a6d8042299971c27b81cd364be36332ce031486d0a2036f984b88e4ab6731',
    'baseline-batch3/batch-3.jsonl': '985bcdb791f065e36e3396cf0b312874f1efacc1b323bfdc60982d364e14949a',
}
SETTINGS = {
    'mode': ordinary_batch.RESEARCH_MODE,
    rerun_standard.FIELD: rerun_standard.VERSION,
    investigation.FIELD: investigation.ADAPTIVE,
    public_feedback.FIELD: public_feedback.FOCUSED,
    'resource_wait_policy': WAIT_POLICY,
}


Panel = namedtuple('Panel', 'version master settings options')


def encode(data):
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode()


def public_options():
    """Choose by published route and existing registration. No outcome data."""
    if sha256(public.INDEX.read_bytes()).hexdigest() != INDEX:
        raise ValueError('The registered task index changed')
    index = public.case_index()
    if Counter(row['track'] for row in index.values()) != {f'R{i}': 30 for i in range(1, 6)}:
        raise ValueError('Expected five public tracks of 30 cases each')
    bridges = {cid for cid, row in index.items() if row['route'] == 'generic:bridge:1'}
    bridges.update(selection.read(public.REBUILT))
    automatic = set(public_feedback.rules(public_feedback.EXTENDED)) | set(post.CASE_ORDER)
    if len(bridges) != 36 or len(automatic) != 9 or not automatic <= bridges:
        raise ValueError('Unexpected bridge registrations')
    options = {}
    for cid, row in index.items():
        method = {}
        if row['track'] == 'R1' and row['route'] in public.R1_HELM_ROUTES:
            method[post.OPTION] = post.HELM_INPUT_POLICY
        elif cid in bridges:
            method[post.LOCATOR_FIELD] = post.LOCATOR_VERSION
            if cid in automatic:
                method[post.OPTION] = post.POLICY
        options[cid] = method
    return options


PANEL = Panel(VERSION, MASTER, SETTINGS, public_options)


def validate(data, *, panel=PANEL):
    options = selection.validate(data)
    if (not rerun_standard.selection_enabled(data)
            or data != {**panel.settings, 'units': data['units'], selection.FIELD: panel.options()}
            or len(options) != 150 or len(data['units']) != 75):
        raise ValueError(f'This selection is not the registered {panel.version} panel')
    order = []
    for item in data['units']:
        for cid in item['case_order']:
            order.append([len(order) + 1, item['planning_unit'], item['planning_seed_only'], cid])
    if sha256(json.dumps(order, separators=(',', ':')).encode()).hexdigest() != ORDER:
        raise ValueError('Batch order, membership or seed changed')
    return data


def load(*, panel=PANEL):
    return validate(selection.read(panel.master), panel=panel)


def from_batches(benchmark, *, panel=PANEL):
    """Reproduce the master from a pinned public data checkout, not a category index."""
    units = []
    for relative, expected in BATCH_FILES.items():
        raw = (benchmark / relative).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f'Published file changed: {relative}')
        for line in raw.splitlines():
            row = json.loads(line)
            if row['unit'] == len(units) + 1:
                units.append({'planning_unit': row['unit'], 'planning_seed_only': row['seed'],
                              'case_order': [], 'arm_order': []})
            unit = units[-1]
            if row['unit'] != unit['planning_unit'] or row['seed'] != unit['planning_seed_only']:
                raise ValueError('Inconsistent unit metadata in public batches')
            unit['case_order'].append(row['case_id'])
            unit['arm_order'].append({'case': row['case_id'], 'arm': 'RESEARCH'})
    return validate({**panel.settings, 'units': units, selection.FIELD: panel.options()}, panel=panel)


def files(*, panel=PANEL):
    master = load(panel=panel)
    result = {}
    records = []
    # Never cross a batch boundary. Only local unit numbering is reset.
    for batch in range(1, 4):
        start = (batch - 1) * 25
        units = master['units'][start:start + 25]
        for offset in range(0, 25, 2):
            group = units[offset:offset + 2]
            rows = [dict(unit, planning_unit=i) for i, unit in enumerate(group, 1)]
            ids = [cid for unit in rows for cid in unit['case_order']]
            data = {**panel.settings, 'units': rows, selection.FIELD: {
                cid: master[selection.FIELD][cid] for cid in ids}}
            selection.validate(data)
            name = f'batch-{batch}-part-{offset // 2 + 1:02d}.selection.json'
            result[name] = encode(data)
            records.append({'file': name, 'sha256': sha256(result[name]).hexdigest(),
                            'units': [u['planning_unit'] for u in group], 'cases': ids})
    result['PLAN.json'] = encode({'version': panel.version, 'master_sha256': sha256(encode(master)).hexdigest(),
                                  'parts': records})
    return result


def check(directory, *, panel=PANEL):
    expected = files(panel=panel)
    if directory.is_symlink() or {p.name for p in directory.iterdir()} != set(expected):
        raise ValueError('Incomplete or unexpected plan files')
    for name, body in expected.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != body:
            raise ValueError(f'Plan mismatch: {name}')


def write(directory, *, panel=PANEL):
    expected = files(panel=panel)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, body in expected.items():
        with (directory / name).open('xb') as out:
            out.write(body)
    check(directory, panel=panel)


def main(*, panel=PANEL):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--benchmark', type=Path, help='optional public benchmark/ directory for exact input comparison')
    group = cli.add_mutually_exclusive_group()
    group.add_argument('--output', type=Path, help='new directory for 39 selection files and their index')
    group.add_argument('--check', type=Path, help='verify an existing selection directory')
    args = cli.parse_args()
    data = load(panel=panel)
    if args.benchmark and from_batches(args.benchmark, panel=panel) != data:
        raise ValueError('Selection differs from the public batches')
    if args.output:
        write(args.output, panel=panel)
    if args.check:
        check(args.check, panel=panel)
    print(json.dumps({'selection': panel.version, 'cases': len(data[selection.FIELD]), 'units': len(data['units']),
                      'parts': len(files(panel=panel)) - 1, 'sha256': sha256(encode(data)).hexdigest(),
                      'role': 'RESEARCH', 'selection_only': True}, sort_keys=True))


if __name__ == '__main__':
    main()
