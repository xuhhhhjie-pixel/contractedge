#!/usr/bin/env python3
"""Read-only public consistency checks and optional administrator checks.

This program never loads a scorer, materializes a candidate or sends a request.
The public totals describe a fixed calibration panel, not agent performance.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

import ce_rq1 as public

PIN = '2d1f18e70c53f32c009c3e785e4a8d4b575dd215717eefd5bcbab4f8e1173474'
DIAGNOSTICS = '2dd812b2523e94e3956d2e6409488013c3e3cd3e6b71d791607c8cd6c7a4e585'
ROLES = 'BTAUWX'
LINE_EXCEPTIONS = {21: 'blocked_contradiction', 25: 'unresolved_origin',
                   113: 'blocked_contradiction', 139: 'blocked_contradiction'}
REVISED = [48, 58, 81, 103, 127]
RESCORE = [25, 43, 45, 51, 52, 59, 110, 116, 123, 135]
REBUILT = [96, 100, 113, 125, 134]
require = public.require


def canonical(value):
    return public.digest(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=False).encode())


def file_at(root, name):
    """Read only the specified relative leaves, including when root is private."""
    path = root
    require(root.is_dir() and not root.is_symlink(), 'Use a real input directory')
    for part in Path(name).parts:
        require(part not in ('', '.', '..') and not Path(part).is_absolute(), 'Bad relative name')
        path = path / part
        require(not path.is_symlink(), 'Linked input in controlled material')
    return path


def checked(root, name, pin):
    return public.pinned(file_at(root, name), pin)


def histogram(values):
    require(set(values) == set(ROLES)
            and all(type(v) is int and v >= 0 for v in values.values()), 'Invalid role counts')
    return Counter(values)


def audit_rows(tasks, rows, meta):
    """Validate case joins, sample denominators, reuse actions and line coverage."""
    require(len(tasks) == len(rows) == len({a['case_id'] for a in rows}) == 150, 'Roster mismatch')
    samples, receipts, actions = Counter(), Counter(), Counter()
    projects, rebuilt, excluded = set(), [], []
    one = eligible = parent = issue = both = 0
    for i, (t, a) in enumerate(zip(tasks, rows), 1):
        require(i == t['position'] == a['position']
                and all(t[k] == a[k] for k in ('case_id', 'source_sha256', 'task_manifest_sha256'))
                and t['base_task_sha256'] == a['calibration_input_manifest_sha256'],
                f'Input mismatch at {i}')
        for k in ('adapter_sha256', 'base_adapter_sha256', 'registration_sha256'):
            require(re.fullmatch('[0-9a-f]{64}', a[k]), f'Invalid {k} at {i}')
        revised = t['task_manifest_sha256'] != t['base_task_sha256']
        rule_changed = a['adapter_sha256'] != a['base_adapter_sha256']
        require(revised == (i in REVISED) and rule_changed == (i in REVISED + RESCORE),
                f'Unexpected version change at {i}')
        action = ('regenerate_and_score' if revised else 'rescore_sealed' if rule_changed
                  else 'check_deployment' if i == 126 else 'no_release_change')
        require(action == a['action'], f'Wrong reuse recommendation at {i}')
        actions[action] += 1
        require(a['line_reference'] == LINE_EXCEPTIONS.get(i, 'retained'),
                f'Wrong line-reference disposition at {i}')
        eligible += a['line_reference'] == 'retained'
        s, r = histogram(a['samples']), histogram(a['receipts'])
        floor = a['minimum_per_endpoint']
        require(type(floor) is int and floor in (1, 3) and s['B'] == s['T'] == 1
                and min(r['B'], r['T']) >= floor and min(s[k] for k in 'AUW') >= 1
                and all(r[k] >= s[k] for k in 'AUW'), f'Insufficient panel coverage at {i}')
        one += floor == 1
        excluded.extend([i] * s['X'])
        samples.update(s)
        receipts.update(r)
        src = a['provenance']
        require(re.fullmatch(r'P[0-9]{3}', src['project_group'])
                and all(type(src[k]) is bool for k in
                        ('reconstructed', 'first_parent_match', 'prior_issue_evidence')),
                f'Unknown provenance at {i}')
        projects.add(src['project_group'])
        if src['reconstructed']:
            rebuilt.append(i)
        parent += src['first_parent_match']
        issue += src['prior_issue_evidence']
        both += src['first_parent_match'] and src['prior_issue_evidence']
    require(excluded == [66, 82, 116] and rebuilt == REBUILT and (parent, issue, both) == (113, 70, 46),
            'Provenance or boundary cases differ')
    summary = dict(cases=len(rows), projects=len(projects), paired_endpoints=len(rows),
                   minimum_one=one, minimum_three=len(rows) - one, reference_eligible=eligible,
                   control_samples=sum(samples[k] for k in 'AUW'), boundary_samples=samples['X'],
                   calibration_receipts=sum(receipts.values()), samples=dict(samples), receipts=dict(receipts))
    require(summary == meta['coverage'], 'Inconsistent denominators')
    return dict(coverage=summary, actions=dict(actions), first_parent_match=parent,
                prior_issue_evidence=issue, both_source_indicators=both, reconstructed=rebuilt)


def audit_diagnostics(diag, rows):
    """Keep the two-sided and previously unresolved comparisons separate."""
    examples = diag['rows']
    require(diag['schema'] == 'contractedge.rq1.diagnostics.v1'
            and diag['evaluation_sha256'] == PIN and diag['retrospective'] is True
            and diag['unit'] == 'case_with_candidate_tree'
            and [r['position'] for r in examples] == sorted(REVISED + RESCORE),
            'Wrong diagnostics cohort')
    totals = Counter()
    fields = ('patches', 'excluded', 'labelled_trees', 'agreed_both', 'new_acceptances',
              'new_rejections', 'previously_inconclusive')
    for ex in examples:
        i = ex['position']
        require(ex['case_id'] == rows[i-1]['case_id']
                and ex['requirement_amended'] is (i in REVISED)
                and ex['earlier_route'] == ('native_template' if i == 81 else 'controlled')
                and all(type(ex[k]) is int and ex[k] >= 0 for k in fields)
                and ex['labelled_trees'] == sum(ex[k] for k in fields[3:])
                and ex['labelled_trees'] + ex['excluded'] <= ex['patches'],
                f'Bad diagnostics at {i}')
        totals.update({k: ex[k] for k in fields})
    require([totals[k] for k in fields] == [94, 2, 91, 60, 2, 25, 4], 'Wrong diagnostic totals')
    for name, amended in [('all', None), ('unchanged_task', False), ('amended_task', True)]:
        group = [ex for ex in examples if amended is None or amended == ex['requirement_amended']]
        planned = sum(ex['labelled_trees'] for ex in group)
        unresolved = sum(ex['previously_inconclusive'] for ex in group)
        before = sum(ex['agreed_both'] for ex in group)
        paired = planned - unresolved
        require(diag['determinate_comparisons'][name] ==
                dict(planned=planned, paired=paired, before=before, after=paired, missing=unresolved,
                     gains=paired - before, losses=0), f'Bad comparison for {name}')
    return dict(totals)


def verify_deployment(root, rows, meta):
    """Check frozen metadata only. Actual assets still require the system binder."""
    for relative, pin in meta['administrative_files'].items():
        checked(root, relative, pin)
    release = file_at(root, 'system/release')
    tables = {name: json.loads(checked(release, name, pin))
              for name, pin in meta['registry_sha256'].items()}
    version = json.loads(file_at(release, 'VERSION.json').read_bytes())
    require(version['implementation_sha256'] == meta['implementation_sha256'],
            'Unexpected implementation')
    tasks = tables['main140_cases.json']['cases']
    projected = tables['main140_rebuilt_public.json']
    legacy, locked = tables['cases.json'], tables['main140_score_locks.json']
    require(len(legacy) == 5 and len(locked) == 145 and set(legacy).isdisjoint(locked)
            and set(tasks) == set(legacy) | set(locked) == {a['case_id'] for a in rows},
            'Incomplete score registry')
    for a in rows:
        cid = a['case_id']
        entry = tasks[cid]
        reg = tables[a['registry']][cid]
        require(reg['score_identity']['adapter_sha256'] == a['adapter_sha256']
                and reg['score_published_release'] == a['score_revision']
                and reg['score_admin_lock'].get('scorer_timeout_seconds', 900) == a['scoring_limit_seconds']
                and canonical(reg) == a['registration_sha256'], f'Score configuration for {cid}')
        # A pre-existing reconstruction has its own public projection. The
        # binder checks the resulting manifest against the actual task bytes.
        require((cid in projected) == a['provenance']['reconstructed']
                and entry['release'] == a['data_revision']
                and entry['source_sha256'] == a['source_sha256']
                and (cid in projected or entry['task_manifest_sha256'] == a['task_manifest_sha256']),
                f'Task registration for {cid}')


def verify_supplement(root, rows, meta):
    """Reconcile controlled records without printing payloads or file locations."""
    files = {name: json.loads(checked(root, name, pin))
             for name, pin in meta['restricted_sha256'].items()}
    seen = set()
    index = files['supplement/review-index.json']['records']
    require([obj['position'] for obj in index] == sorted(REVISED + RESCORE + [126]), 'Wrong review list')
    for obj in index:
        a = rows[obj['position'] - 1]
        require(obj['case'] == a['case_id'] and obj['task_after'] == a['task_manifest_sha256']
                and obj['after'] == a['adapter_sha256']
                and canonical(obj['registration']) == a['registration_sha256'], 'Wrong release delta')
        for blob in obj['changes']:
            pin = blob['after']
            require(pin not in seen and re.fullmatch('[0-9a-f]{64}', pin)
                    and len(checked(root, 'supplement/objects/' + pin, pin)) == blob['size'],
                    'Invalid or reused object')
            seen.add(pin)
    require(len(seen) == 64, 'Missing administrative changes')
    panel = files['evidence/panel.json']['cases']
    line = files['evidence/line-policy.json']['rows']
    require(len(panel) == len(line) == len(rows), 'Wrong policy roster')
    for a, p, ref in zip(rows, panel, line):
        require(a['case_id'] == p['case'] == ref['case']
                and a['position'] == p['position'] == ref['position']
                and a['source_sha256'] == p['source'] == ref['source_sha256']
                and a['adapter_sha256'] == p['adapter'] == ref['score_adapter_sha256']
                and a['calibration_input_manifest_sha256'] == p['task'] == ref['old_task_sha256']
                and a['task_manifest_sha256'] == ref['task_sha256']
                and a['line_reference'] == ref['disposition'], 'Panel or policy mismatch')
        if ref['eligible']:
            pin = ref['line_reference_sha256']
            require(re.fullmatch('[0-9a-f]{64}', pin) and checked(root, 'references/' + pin, pin),
                    'Missing reference')
        else:
            require(ref['line_reference_sha256'] is None, 'Ineligible reference supplied')


def public_audit():
    release, _ = public.catalog()
    meta = json.loads(public.pinned(public.HERE / 'evaluation.json', PIN))
    require(meta['schema'] == 'contractedge.evaluation.rq1.v1' and meta['tag'] == public.TAG
            and meta['release_sha256'] == public.PIN and meta['cases_sha256'] == release['cases_sha256'],
            'Different public and evaluation releases')
    tasks, rows = ([json.loads(s) for s in public.pinned(public.HERE / filename, pin).splitlines()]
                   for filename, pin in [('cases.jsonl', meta['cases_sha256']),
                                         ('evaluation.jsonl', meta['rows_sha256'])])
    report = audit_rows(tasks, rows, meta)
    diag = json.loads(public.pinned(public.HERE / 'diagnostics.json', DIAGNOSTICS))
    report['diagnostic_trees'] = audit_diagnostics(diag, rows)
    return meta, rows, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, help='Administrator checkout with applied release metadata')
    parser.add_argument('--supplement', type=Path, help='Extracted administrator supplement')
    args = parser.parse_args()
    meta, rows, report = public_audit()
    if args.deployment:
        verify_deployment(args.deployment, rows, meta)
    if args.supplement:
        verify_supplement(args.supplement, rows, meta)
    report.update(tag=public.TAG, evaluation_sha256=PIN, public_metadata_verified=True,
                  deployment_metadata_verified=bool(args.deployment),
                  controlled_files_verified=bool(args.supplement), score_calls=0, model_requests=0)
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        sys.exit(f'audit_release: {exc}')
