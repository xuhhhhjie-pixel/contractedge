"""Read-only consistency checks for an RQ1 calibration panel.

The caller verifies the original files and prepares two pinned projections.
Scores for agents and release decisions are deliberately outside this tool.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re


EMPTY = hashlib.sha256(b'').hexdigest()
TARGET = {'B': 'SEMANTIC_FAIL', 'T': 'PASS', 'U': 'SEMANTIC_FAIL',
          'A': 'PASS', 'W': 'SEMANTIC_FAIL'}
VERDICTS = {'PASS', 'SEMANTIC_FAIL'}
TECHNICAL = {'TIMEOUT', 'BUILD_FAIL', 'INFRA_ERROR', 'UNKNOWN', 'UNCLASSIFIED',
             'INVALID_OBSERVATION', 'EXECUTION_FAIL', 'INVALID_PATCH', 'BUDGET_EXCEEDED',
             'BYPASS_ATTEMPT'}
IDENTITY = {'position', 'case', 'task', 'source', 'adapter'}


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def fields(value: dict, keys: set[str]) -> None:
    require(isinstance(value, dict) and set(value) == keys, 'Unexpected object fields')


def digest(item: str) -> str:
    require(isinstance(item, str) and re.fullmatch(r'[0-9a-f]{64}', item) is not None,
            'Expected a lowercase SHA-256')
    return item


def read(path: Path, expected: str) -> dict:
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest(expected), 'Input digest mismatch')

    def unique(items):
        obj = {}
        for key, value in items:
            require(key not in obj, 'Duplicate JSON field')
            obj[key] = value
        return obj

    def reject(_):
        raise ValueError('Nonfinite JSON number')

    data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=reject)
    require(isinstance(data, dict), 'Expected a JSON object')
    return data


def controls(case: dict) -> dict[str, str]:
    fields(case, IDENTITY | {'positive', 'minimum', 'controls'})
    require(isinstance(case['case'], str) and
            re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', case['case']) is not None,
            'Invalid case identifier')
    for key in ('task', 'source', 'adapter'):
        digest(case[key])
    require(type(case['minimum']) is int and case['minimum'] in (1, 3), 'Bad repeat minimum')
    positive = digest(case['positive'])
    require(positive != EMPTY, 'Positive control must be different from the broken input')
    roles = {EMPTY: 'B', positive: 'T'}
    require(isinstance(case['controls'], list), 'Expected a list of controls')
    for item in case['controls']:
        fields(item, {'kind', 'patch'})
        patch = digest(item['patch'])
        require(item['kind'] in ('U', 'A', 'W', 'X') and patch not in roles,
                'Invalid role or reused patch within a case')
        roles[patch] = item['kind']
    return roles


def by_patch(cases: list, role_maps: dict, runs: list) -> dict:
    seen = set()
    grouped = defaultdict(list)
    for run in runs:
        fields(run, IDENTITY | {'patch', 'receipt', 'level', 'closed', 'verdict'})
        position = run['position']
        require(type(position) is int and position in role_maps, 'Position outside panel')
        case = cases[position - 1]
        require(all(run[k] == case[k] for k in ('case', 'task', 'source')), 'Case identity mismatch')
        patch = digest(run['patch'])
        role = role_maps[position].get(patch)
        require(role is not None, 'Unplanned patch')
        if run['level'] == 'exact':
            require(run['adapter'] == case['adapter'], 'Adapter identity mismatch')
        else:
            require(run['level'] == 'linked' and run['adapter'] is None and role not in ('B', 'T'),
                    'Only auxiliary evidence may lack a current adapter binding')
        receipt = digest(run['receipt'])
        require(receipt not in seen, 'Receipt used more than once')
        seen.add(receipt)
        require(type(run['closed']) is bool and isinstance(run['verdict'], str)
                and run['verdict'] in VERDICTS | TECHNICAL, 'Invalid execution outcome')
        grouped[position, patch].append(run)
    return grouped


def assess(case: dict, roles: dict, grouped: dict) -> dict:
    position = case['position']
    failures, unresolved, missing, excluded = [], [], [], []
    supported, exact = {}, {}
    for patch, kind in roles.items():
        rows = grouped[position, patch]
        if kind == 'X':
            # Non-triggering or ambiguous inputs are disclosed, never labelled as successes.
            excluded.append({'patch': patch, 'receipts': [r['receipt'] for r in rows]})
            continue
        needed = case['minimum'] if kind in ('B', 'T') else 1
        complete = len(rows) >= needed
        if not complete:
            missing.append({'kind': kind, 'patch': patch, 'required': needed, 'found': len(rows)})
        for row in rows:
            if not row['closed'] or row['verdict'] not in VERDICTS:
                unresolved.append(row['receipt'])
                complete = False
            elif row['verdict'] != TARGET[kind]:
                failures.append(row['receipt'])
                complete = False
        supported[patch] = complete
        exact[patch] = complete and sum(r['level'] == 'exact' for r in rows) >= needed

    def covers(kinds, table):
        return (all(k in roles.values() for k in kinds)
                and all(table[p] for p, k in roles.items() if k in kinds))

    return {'position': position, 'case': case['case'], 'endpoints': covers('BT', exact),
            'controls_supported': covers('UAW', supported), 'controls_exact': covers('UAW', exact),
            'absent_roles': [k for k in 'UAW' if k not in roles.values()],
            'excluded_controls': len(excluded), 'excluded': excluded,
            'failures': failures, 'unresolved': unresolved, 'missing': missing}


def summarize(panel: dict, data: dict, panel_sha256: str) -> dict:
    fields(panel, {'schema', 'cases'})
    fields(data, {'schema', 'panel', 'runs'})
    require(panel['schema'] == 'rq1.panel.v1' and data['schema'] == 'rq1.receipts.v1'
            and data['panel'] == digest(panel_sha256), 'Invalid schemas or evidence for another panel')
    cases, runs = panel['cases'], data['runs']
    require(isinstance(cases, list) and cases and isinstance(runs, list), 'Bad panel or runs')
    identifiers, maps = set(), {}
    for position, case in enumerate(cases, 1):
        maps[position] = controls(case)
        require(type(case['position']) is int and case['position'] == position,
                'Positions must start at one and follow consecutive roster order')
        require(case['case'] not in identifiers, 'Duplicate case')
        identifiers.add(case['case'])
    grouped = by_patch(cases, maps, runs)
    rows = [assess(c, maps[c['position']], grouped) for c in cases]
    counts = {k: sum(row[k] for row in rows) for k in
              ('endpoints', 'controls_supported', 'controls_exact', 'excluded_controls')}
    counts.update(planned=len(cases), runs=len(runs),
                  both_exact=sum(r['endpoints'] and r['controls_exact'] for r in rows))
    return {'schema': 'rq1.panel-audit.v1', 'panel': panel_sha256, 'counts': counts, 'cases': rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('panel', 'receipts'):
        parser.add_argument('--' + name, type=Path, required=True)
        parser.add_argument('--' + name + '-sha256', required=True)
    args = parser.parse_args()
    try:
        result = summarize(read(args.panel, args.panel_sha256),
                           read(args.receipts, args.receipts_sha256), args.panel_sha256)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    result['receipts'] = args.receipts_sha256
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
