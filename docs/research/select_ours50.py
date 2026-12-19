"""Reproducible selection of our own 50 paired cases (research + baseline).

Pool: cases that have pinned scoring assets on the server (ready list) AND a
registered RESEARCH resource lock (resource_floors.RESEARCH).  Per track take up
to 10 cases; the R5 shortfall is filled from R3.  Within a track, cases are
sampled with random.Random(SEED) over sorted ids.  Baseline outcomes are never
read.  Order: every track spread evenly (key (i+0.5)/n, ties by track, id), two
cases per unit, a case with empty shared_public (R3-KUSTOMIZE-5940) is never
followed inside its unit.

Usage (system/src and system/release on PYTHONPATH, run from system/release):
  python select_ours50.py READY_LIST OUT_DIR
"""
import json
import random
import sys
from pathlib import Path

from assets import HERE, read
from benchmark_index import REBUILT, SCORE_LOCK, case_index

SEED = 20261218
STANDARD = 'baseline-rerun-v3-20261216'
QUOTA = {'R1': 10, 'R2': 10, 'R3': 14, 'R4': 10, 'R5': 6}
NO_FOLLOWER = {'R3-KUSTOMIZE-5940'}
ROUND_UNITS = 2  # a 4-unit round reserves 15.6 GiB; the shared disk had 14.3 GiB free on 2026-12-18
LOCATOR = {'public_dependency_locator': 'public-dependency-locator-v1'}
M5 = {'post_edit_public_validation': 'post-edit-public-validation-v1'}
# Cases on which the research group registered M5 in its v3 method (kept as method config).
M5_CASES = {'R3-CDK8S-327', 'R3-KUBESPAWNER-451', 'R3-KUBESPAWNER-654', 'R3-KUBEVELA-7041',
            'R3-PREFECT-7244', 'R3-YTT-1000', 'R3-YTT-550', 'R4-EXTERNAL-SECRETS-6933',
            'RW-PROMETHEUS-17807'}
BRIDGE_ROUTES = {'generic:bridge:1'}


def main():
    ready_path, out = Path(sys.argv[1]), Path(sys.argv[2])
    ready = sorted({line.strip() for line in ready_path.read_text().splitlines() if line.strip()})
    index = case_index()
    registered = read(HERE / 'cases.json')
    registered.update(read(SCORE_LOCK))
    rebuilt = read(REBUILT)

    def research_ok(cid):
        entry = registered[cid]
        floors = entry.get('resource_floors') or entry.get('profiles', {})
        return 'RESEARCH' in floors

    pool = {}
    for cid in ready:
        if research_ok(cid):
            pool.setdefault(index[cid]['track'], []).append(cid)
    rng = random.Random(SEED)
    chosen = {}
    for track in sorted(QUOTA):
        cases = sorted(pool.get(track, []))
        if len(cases) < QUOTA[track]:
            raise SystemExit(f'{track}: only {len(cases)} research-capable cases')
        chosen[track] = sorted(rng.sample(cases, QUOTA[track]))
    if sum(map(len, chosen.values())) != 50:
        raise SystemExit('Selection is not 50 cases')

    keyed = sorted(((i + 0.5) / len(cases), track, cid)
                   for track, cases in chosen.items() for i, cid in enumerate(cases))
    order = [cid for _, _, cid in keyed]
    units = [order[i:i + 2] for i in range(0, len(order), 2)]
    for unit in units:
        if unit[0] in NO_FOLLOWER and len(unit) == 2:
            unit.reverse()

    def options(cid):
        row = {}
        if index[cid]['route'] in BRIDGE_ROUTES or cid in rebuilt:
            row.update(LOCATOR)
        if cid in M5_CASES:
            row.update(M5)
        return row

    def unit_rows(arm):
        return [{'planning_unit': n, 'planning_seed_only': SEED * 100 + n, 'case_order': unit,
                 'arm_order': [{'case': cid, 'arm': arm} for cid in unit]}
                for n, unit in enumerate(units, 1)]

    research = {'mode': 'research', 'rerun_standard': STANDARD,
                'research_investigation': 'investigation-window-v3',
                'research_public_feedback': 'public-feedback-v3',
                'resource_wait_policy': 'resource-admission-wait-v1',
                'research_case_options': {cid: options(cid) for cid in order},
                'units': unit_rows('RESEARCH')}
    baseline = {'mode': 'baseline', 'rerun_standard': STANDARD,
                'resource_wait_policy': 'resource-admission-wait-v1',
                'units': unit_rows('BASELINE')}
    out.mkdir(parents=True, exist_ok=True)
    for name, data in (('RESEARCH_OURS50.rerun-standard.json', research),
                       ('BASELINE_OURS50.rerun-standard.json', baseline)):
        (out / name).write_text(json.dumps(data, indent=1) + '\n')
    # Disk allows about two units per round; each round file renumbers its units from 1
    # and keeps the global planning seed. Rounds alternate RESEARCH and BASELINE.
    rounds = []
    for r, start in enumerate(range(0, len(units), ROUND_UNITS), 1):
        for name, data in (('RESEARCH', research), ('BASELINE', baseline)):
            part = {k: v for k, v in data.items() if k != 'units'}
            rows = [dict(row, planning_unit=i) for i, row in
                    enumerate(data['units'][start:start + ROUND_UNITS], 1)]
            part['units'] = rows
            if name == 'RESEARCH':
                ids = {cid for row in rows for cid in row['case_order']}
                part['research_case_options'] = {c: o for c, o in research['research_case_options'].items()
                                                 if c in ids}
            path = out / 'rounds' / f'{name}-round-{r:02d}.selection.json'
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(part, indent=1) + '\n')
            rounds.append({'round': r, 'arm': name, 'selection': path.name,
                           'cases': [c for row in rows for c in row['case_order']]})
    (out / 'rounds' / 'ROUNDS.json').write_text(json.dumps(rounds, indent=1) + '\n')
    summary = {track: cases for track, cases in chosen.items()}
    (out / 'OURS50.cases.json').write_text(json.dumps(
        {'seed': SEED, 'quota': QUOTA, 'pool_sizes': {t: len(v) for t, v in sorted(pool.items())},
         'cases': summary, 'units': units}, indent=1) + '\n')
    print(json.dumps({t: len(v) for t, v in sorted(pool.items())}), len(units))


if __name__ == '__main__':
    main()
