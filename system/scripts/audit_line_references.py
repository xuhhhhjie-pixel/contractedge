"""Check a pinned, evaluator-only reference policy against one sealed cohort.

This offline diagnostic deliberately has no live runner, database, GT lookup,
publication step or option to substitute an exploratory reference. The trusted
exporter must verify the seals and the Git trees before constructing the inputs.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import statistics


def load_metric():
    file = Path(__file__).resolve().parents[1] / 'release' / 'patch_line_prf.py'
    spec = importlib.util.spec_from_file_location('patch_line_prf', file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


metric = load_metric()
REFERENCE = 'line_reference_sha256'
IDENTITY = ['position', 'case', 'source_sha256', 'task_sha256',
            'score_adapter_sha256', REFERENCE, 'result_tree']
POLICY = {'schema': 'contractedge.rq1.line_reference_policy.review.v1',
          'metric': 'patch_line_prf_v1', 'freeze': 'review_only', 'timing': 'after_seal_only',
          'missing': 'null', 'preconditions': IDENTITY}
POLICY_KEYS = set(IDENTITY) | {'eligible', 'disposition', 'old_task_sha256', 'exploratory_sha256'}
CANDIDATE_KEYS = set(IDENTITY) | {'candidate_sha256', 'seal_sha256'}
COLUMNS = ('candidate_lines', 'reference_lines', 'matched_lines', 'precision', 'recall', 'f1')


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def strict_json(payload):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'Duplicate key')
        return obj

    def reject(_literal):
        raise ValueError('Nonfinite number')

    return json.loads(payload.decode('utf-8'), object_pairs_hook=unique, parse_constant=reject)


def digest(value, digits=64):
    require(isinstance(value, str) and re.fullmatch(r'[0-9a-f]{%d}' % digits, value),
            'Invalid digest')
    return value


def pinned(path, expected):
    digest(expected)
    require(path.is_file() and not path.is_symlink(), 'Expected a regular file')
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected, 'File digest mismatch')
    return strict_json(data)


def identity(row, pos, fields):
    require(isinstance(row, dict) and row.keys() == fields, 'Wrong fields')
    require(type(row['position']) is int and row['position'] == pos, 'Wrong position')
    require(isinstance(row['case'], str) and re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', row['case']),
            'Bad case id')
    for key in ['source_sha256', 'task_sha256', 'score_adapter_sha256']:
        digest(row[key])
    if row[REFERENCE] is None:
        require(row['result_tree'] is None, 'Orphaned reference tree')
    else:
        digest(row[REFERENCE])
        digest(row['result_tree'], 40)


def policies(policy):
    require(isinstance(policy, dict) and policy.keys() == (set(POLICY) | {'rows'})
            and all(policy[k] == v for k, v in POLICY.items()) and policy['metric'] == metric.METRIC,
            'Invalid policy')
    require(isinstance(policy['rows'], list) and policy['rows'], 'Missing policy rows')
    seen = set()
    for pos, row in enumerate(policy['rows'], 1):
        identity(row, pos, POLICY_KEYS)
        require(row['case'] not in seen, 'Repeated case')
        seen.add(row['case'])
        digest(row['old_task_sha256'])
        reason = row['disposition']
        require(reason in ('retained', 'blocked_contradiction', 'unresolved_origin')
                and row['eligible'] is (reason == 'retained')
                and row['eligible'] is (row[REFERENCE] is not None), 'Contradictory policy')
        if reason == 'blocked_contradiction':
            digest(row['exploratory_sha256'])
        else:
            require(row['exploratory_sha256'] is None, 'Unexpected alternative')
    return policy['rows']


def pairs(policy, cohort):
    refs = policies(policy)
    require(isinstance(cohort, dict) and cohort.keys() == {'schema', 'arm', 'positions', 'rows'}
            and cohort['schema'] == 'contractedge.rq1.candidate_pool.review.v1'
            and cohort['arm'] in ('BASELINE', 'RESEARCH'), 'Invalid cohort')
    pos = cohort['positions']
    require(isinstance(pos, list) and pos and all(type(x) is int and 1 <= x <= len(refs) for x in pos)
            and sorted(set(pos)) == pos, 'Unsorted, duplicate or unknown position')
    items = cohort['rows']
    require(isinstance(items, list) and len(items) == len(pos), 'Incomplete planned rows')
    seen = set()
    for i, row in zip(pos, items, strict=True):
        identity(row, i, CANDIDATE_KEYS)
        ref = refs[i-1]
        require(ref['case'] == row['case'], 'Mismatched case')
        if not ref['eligible']:
            require(row[REFERENCE] is None, 'Blocked reference supplied')
        if row['candidate_sha256'] is not None:
            digest(row['candidate_sha256'])
            seal = digest(row['seal_sha256'])
            require(seal not in seen, 'Repeated seal')
            seen.add(seal)
        else:
            require(row['seal_sha256'] is None, 'Seal without patch')
        yield ref, row


def inspect(ref, row, objects):
    different = [key for key in IDENTITY if row[key] != ref[key]]
    out = {**row, **dict.fromkeys(COLUMNS), 'mismatch': different, 'reason': None}
    if not ref['eligible']:
        return dict(out, reason=ref['disposition'].upper())
    if row['candidate_sha256'] is None:
        return dict(out, reason='NOT_SEALED')
    if row[REFERENCE] is None:
        return dict(out, reason='REFERENCE_MISSING')
    if different:
        return dict(out, reason='IDENTITY_MISMATCH')
    candidate = metric.checked_patch(objects / row['candidate_sha256'], row['candidate_sha256'])
    reference = metric.checked_patch(objects / ref[REFERENCE], ref[REFERENCE])
    result = metric.evaluate(candidate, reference)
    require(result['reference_lines'] > 0, 'Empty line reference')
    return dict(out, **result)


def compare(policy, cohort, objects):
    require(objects.is_dir() and not objects.is_symlink(), 'Expected object directory')
    approved = list(pairs(policy, cohort))
    rows = [inspect(ref, arm, objects) for ref, arm in approved]
    values = [r['f1'] for r in rows if r['reason'] is None]
    missing = Counter(r['reason'] for r in rows if r['reason'] is not None)
    # Secondary exclusions are visible even if another reason takes priority.
    flagged = sum(bool(r['mismatch']) for r in rows)
    return dict(schema='contractedge.rq1.line_reference_audit.v1', formal=False, arm=cohort['arm'],
                mismatched_rows=flagged, policy_exclusions=sum(not ref['eligible'] for ref, _ in approved),
                metric=metric.METRIC, planned=len(rows), measured=len(values), missing=dict(missing),
                macro_f1=statistics.mean(values) if values else None, rows=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--objects', required=True, type=Path)
    for label in ('policy', 'cohort'):
        p.add_argument('--'+label, type=Path, required=True)
        p.add_argument('--'+label+'-sha256', required=True)
    args = p.parse_args()
    try:
        policy = pinned(args.policy, args.policy_sha256)
        cohort = pinned(args.cohort, args.cohort_sha256)
        result = compare(policy, cohort, args.objects)
    except (ValueError, RecursionError, OSError, OverflowError):
        p.error('Invalid manifest, input binding or patch. No result produced.')
    result.update(policy_sha256=args.policy_sha256, cohort_sha256=args.cohort_sha256)
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    main()
