"""Compare trusted, sealed v2 exports offline. Never used by generation or scoring."""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import fmean

from patch_line_prf import METRIC


ROLES = ('BASELINE', 'RESEARCH')
USAGE = ('model_requests_dispatched', 'settled_micro_cny', 'provider_input_tokens', 'provider_output_tokens')
GT = ('precision', 'recall', 'f1')


def digest(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{64}', value))


def determined(arm):
    state = arm['state']
    return (state.get('execution') == 'COMPLETED' and state.get('legal_delivery') is True
            and state.get('score_receipt_verified') is True and state.get('replayed') is True
            and type(state.get('score_calls_confirmed')) is int and state['score_calls_confirmed'] == 1
            and state.get('behavior') in ('PASS', 'SEMANTIC_FAIL')
            and state.get('score_status_raw') == state['behavior'])


def settled(row):
    count = row.get('model_requests_dispatched')
    return (type(count) is int and count > 0 and row.get('usage_origin') == 'PROVIDER_REPORTED'
            and row.get('settled_requests') == row.get('confirmed_transport_entries') == count
            and row.get('unknown_reservations') == row.get('unknown_reserved_micro_cny') == 0)


def ground_truth(arm):
    gt = arm['gt']
    return (gt.get('metric') == METRIC and gt.get('status') == 'COMPUTED'
            and digest(gt.get('candidate_sha256')) and gt['candidate_sha256'] == arm['patch'].get('sha256')
            and all(digest(gt.get(key)) for key in ('base_sha256', 'reference_sha256'))
            and all(type(gt.get(k)) in (int, float) and 0 <= gt[k] <= 1 for k in GT))


def summary(pairs):
    if not pairs:
        return {'n': 0, 'baseline_mean': None, 'research_mean': None, 'mean_delta': None}
    return {'n': len(pairs), 'baseline_mean': fmean(b for b, r in pairs),
            'research_mean': fmean(r for b, r in pairs), 'mean_delta': fmean(r-b for b, r in pairs),
            'higher': sum(r > b for b, r in pairs), 'lower': sum(r < b for b, r in pairs),
            'equal': sum(b == r for b, r in pairs)}


def compare(cases, arms):
    if (type(cases) is not list or not cases or not all(isinstance(c, str) and c for c in cases)
            or len(set(cases)) != len(cases)):
        raise ValueError('A unique, nonempty planned case list is required')
    plan = {c: {} for c in cases}
    seen = set()
    for row in arms:
        identity = row['identity']
        case, role = identity['case_id'], identity['arm']
        if case not in plan:
            continue
        if (row.get('schema') != 'contractedge.ordinary_arm_result.v2'
                or row.get('qualification_only') is not False or role not in ROLES
                or row['accounting'].get('usage_origin') == 'SYNTHETIC_LOCAL'
                or role in plan[case]):
            raise ValueError(f'Ineligible or duplicate arm for {case}')
        for key in ('run_id', 'score_id'):
            value = identity.get(key)
            if not value or (key, value) in seen:
                raise ValueError('Missing or reused run or score identity')
            seen.add((key, value))
        plan[case][role] = row

    measures = {k: [] for k in ('pass', *USAGE, 'controller_seconds', *GT)}
    excluded = {}
    for case, group in plan.items():
        if len(group) != 2:
            excluded[case] = ['MISSING_ARM']
            continue
        pair = [group[role] for role in ROLES]
        left, right = [a['identity'] for a in pair]
        if (not all(digest(left.get(k)) for k in ('pair_key_sha256', 'score_adapter_sha256',
                                                  'implementation_sha256'))
                or not all(left.get(k) and left[k] == right.get(k) for k in
                           ('case_version', 'dataset_commit', 'pair_key_sha256',
                            'implementation_sha256', 'score_adapter_sha256'))):
            excluded[case] = ['CONTRACT_MISMATCH']
            continue
        if not all(map(determined, pair)):
            excluded[case] = ['UNDETERMINED_OR_INCOMPLETE']
            continue
        measures['pass'].append(tuple(int(a['state']['behavior'] == 'PASS') for a in pair))
        reasons = []
        accounts = [a['accounting'] for a in pair]
        if all(map(settled, accounts)):
            for key in USAGE:
                values = tuple(a.get(key) for a in accounts)
                if all(type(v) is int and v >= 0 for v in values):
                    measures[key].append(values)
                else:
                    reasons.append('MISSING_' + key.upper())
        else:
            reasons.append('INCOMPLETE_ACCOUNTING')
        seconds = tuple(a['time'].get('controller_seconds') for a in pair)
        if all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in seconds):
            measures['controller_seconds'].append(seconds)
        else:
            reasons.append('MISSING_CONTROLLER_TIME')
        if (all(map(ground_truth, pair)) and
                all(pair[0]['gt'][k] == pair[1]['gt'][k] for k in ('base_sha256', 'reference_sha256'))):
            for key in GT:
                measures[key].append(tuple(a['gt'][key] for a in pair))
        else:
            reasons.append('GT_UNAVAILABLE_OR_MISMATCH')
        if reasons:
            excluded[case] = reasons
    return {'schema':'contractedge.research_paired_outcomes.v1', 'planned':len(cases),
            'planned_cases':cases, 'gt_metric':METRIC, 'excluded_from_one_or_more_metrics':excluded,
            'paired':{k:summary(v) for k, v in measures.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', required=True, type=Path)
    parser.add_argument('exports', nargs='+', type=Path)
    args = parser.parse_args()
    reports = [json.loads(path.read_bytes()) for path in args.exports]
    if any(r.get('schema') != 'contractedge.ordinary_round_results.v2' for r in reports):
        raise ValueError('Expected ordinary v2 exports')
    rows = (row for report in reports for row in report['arms'])
    print(json.dumps(compare(json.loads(args.cases.read_bytes()), rows), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
