"""Validate public handoffs, execute one scorer per submitted case and verify results."""
from __future__ import annotations

from contextlib import contextmanager
import csv
import hashlib
import io
import re
import sys

from ce90_assets import local, require
from ce90_engine import (
    PAIR,
    atomic,
    bounded,
    collect,
    encoded,
    evaluate,
    ledger,
    parse,
    stage,
    submission,
    process_limit,
    finish_current_score,
)
from ce90_modules import prepare_runtime

PATCH_LIMIT = 4 * 2**20
SETTLED = {'PASS', 'SEMANTIC_FAIL', 'BUILD_FAIL', 'INVALID_PATCH', 'PATCH_APPLY_FAIL'}
METHOD = re.compile('[A-Za-z0-9][A-Za-z0-9._-]{0,79}')


def incoming(row, method, roots, raw=None):
    require(METHOD.fullmatch(method) is not None, 'Invalid method identifier')
    if raw is not None:
        data = bounded(raw, PATCH_LIMIT)
        return data, submission(row, method, data)
    matches = set()
    for root in roots:
        require(root.is_dir(), f'Handoff directory missing: {root}')
        # Accept DATA, DATA/handoff and DATA/handoff/METHOD.
        for prefix in (f'handoff/{method}/', f'{method}/', '' if root.name == method else None):
            if prefix is None:
                continue
            path = local(root, prefix + row['case_id'])
            if path.exists():
                matches.add(path)
    if not matches:
        return None
    require(len(matches) == 1, 'Ambiguous handoff for ' + row['case_id'])
    folder = matches.pop()
    require(folder.is_dir(), 'Invalid handoff directory')
    require(
        {p.name for p in folder.iterdir()} == {'candidate.patch', 'submission.json'},
        'Unexpected files in handoff: ' + str(folder),
    )
    data = bounded(local(folder, 'candidate.patch'), PATCH_LIMIT)
    identity = parse(bounded(local(folder, 'submission.json'), 2**20))
    require(isinstance(identity, dict), 'Handoff must contain an object')
    return data, submission(row, method, data, identity)


def batch_inputs(rows, method, roots, raw=None):
    require(
        (roots and raw is None) or (not roots and raw is not None and len(rows) == 1),
        'Use --case ID with --patch FILE, or --handoff DIR and --method NAME',
    )
    data = {}
    for row in rows:
        try:
            data[row['case_id']] = incoming(row, method, roots, raw)
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise ValueError(f"{row['case_id']}: {error}") from error
    return data


def make_plan(rows, method, inputs, digest):
    expected = []
    for row in rows:
        key = row['case_id']
        item = inputs[key]
        record = dict(
            case_id=key,
            position=row['position'],
            primary_class=row['primary_class'],
            delivery='MISSING',
            patch_sha256=None,
            patch_bytes=None,
        )
        if item is not None:
            meta = item[1]
            record.update((k, meta[k]) for k in ('delivery', 'patch_sha256', 'patch_bytes'))
        expected.append(record)
    return dict(schema='ce90.plan.1', method=method, manifest_sha256=digest, cases=expected)


def csv_bytes(records, fields):
    s = io.StringIO(newline='')
    tab = csv.DictWriter(s, fieldnames=fields, extrasaction='ignore')
    tab.writeheader()
    tab.writerows(records)
    return s.getvalue().encode('utf-8-sig')


def build_summary(plan, records):
    totals = ledger(records)
    totals.update(
        scorer_starts=sum(r.get('scorer_starts', 0) for r in records),
        scorer_seconds=round(sum(r.get('seconds', 0) for r in records), 3),
    )
    by_class = {}
    for track in ('R3', 'R4', 'R5'):
        subset = [x for x in records if x['primary_class'] == track]
        if subset:
            by_class[track] = ledger(subset)
    return dict(
        schema='ce90.summary.1',
        method=plan['method'],
        manifest_sha256=plan['manifest_sha256'],
        plan_sha256=hashlib.sha256(encoded(plan)).hexdigest(),
        totals=totals,
        classes=by_class,
        cases=records,
    )


def aggregate(plan, records, out):
    report = build_summary(plan, records)
    atomic(out / 'summary.json', encoded(report), replace=True)
    fields = [
        'position',
        'case_id',
        'primary_class',
        'method',
        'delivery',
        'patch_bytes',
        'patch_sha256',
        'status',
        'behavior',
        'reason',
        'exit_code',
        'scorer_starts',
        'seconds',
        'score_sha256',
        'adapter_sha256',
        'packaged_adapter_sha256',
        'score_version',
        'outer_timeout_seconds',
        'reference_timeout_seconds',
        'above_reference_time',
    ]
    atomic(out / 'results.csv', csv_bytes(records, fields), replace=True)
    return report


def blank(item, method, state):
    return dict(item, method=method, status=state, behavior='UNKNOWN', reason=state, scorer_starts=0)


def read_result(row, folder, item, method):
    """Recheck returned patch, original result JSON, method, exit code and bindings."""
    result = parse(bounded(local(folder, 'RESULT.json'), 1024**2))
    data = bounded(local(folder, 'candidate.patch'), PATCH_LIMIT)
    md = parse(bounded(local(folder, 'submission.json'), 1024**2))
    require(isinstance(md, dict), 'Invalid saved submission')
    submission(row, method, data, md)
    for key in ('delivery', 'patch_sha256', 'patch_bytes'):
        require(md[key] == item[key], 'Saved patch disagrees with plan')
    require(
        all(result[k] == v for k, v in item.items()) and method == result['method'],
        'Saved result conflicts with plan',
    )
    require(
        result['source_sha256'] == row['source_sha256']
        and result['task_manifest_sha256'] == row['task_manifest_sha256']
        and result['source_adapter_sha256'] == row['source_adapter_sha256']
        and result['packaged_adapter_sha256'] == row['adapter_sha256']
        and result['scorer_entry'] == row['entry']
        and result['score_version'] == row['release'],
        'Changed evaluation binding',
    )
    require(
        result['reference_timeout_seconds'] == row['timeout']
        and result['outer_timeout_seconds'] == process_limit(row)
        and result['above_reference_time'] is (result['seconds'] > row['timeout']),
        'Inconsistent timing metadata',
    )
    if 'module_cache' not in row:
        require(result['adapter_sha256'] == row['adapter_sha256'], 'Adapter differs from release')
    else:
        # Dapr includes the machine-local paths in its runner binding.
        require(
            re.fullmatch('[a-f0-9]{64}', result['adapter_sha256']) is not None,
            'Invalid relocated adapter binding',
        )
    require(
        result['scorer_starts'] == int(local(folder, 'STARTED.json').is_file()),
        'Inconsistent invocation receipt',
    )
    if result['status'] == 'NOT_SCORED':
        require(
            result['score_sha256'] is None and result['behavior'] == 'UNKNOWN',
            'Unscored submission marked as scored',
        )
        return result
    require(
        result['scorer_starts'] == 1 and type(result['exit_code']) is int,
        'Scoring process was not recorded',
    )
    status, reason, digest = collect(
        dict(row, adapter_sha256=result['adapter_sha256']),
        folder,
        md['patch_sha256'],
        result['exit_code'],
    )
    require(
        (status, reason, digest) == (result['status'], result['reason'], result['score_sha256'])
        and result['behavior'] == (status if status in PAIR else 'UNKNOWN'),
        'Raw score disagrees with RESULT.json',
    )
    return result


def load_run(out, catalog, digest):
    plan = parse(bounded(local(out, 'PLAN.json'), 2**20))
    require(
        plan['schema'] == 'ce90.plan.1'
        and plan['manifest_sha256'] == digest
        and METHOD.fullmatch(plan['method']) is not None,
        'Foreign result directory',
    )
    by_id = {r['case_id']: r for r in catalog['cases']}
    ids = [entry['case_id'] for entry in plan['cases']]
    require(ids and len(ids) == len(set(ids)) and set(ids) <= set(by_id), 'Invalid case list')
    records = []
    for entry in plan['cases']:
        row = by_id[entry['case_id']]
        require(
            (entry['position'], entry['primary_class']) == (row['position'], row['primary_class']),
            'Wrong position or track',
        )
        folder = local(out, row['case_id'])
        require(entry['delivery'] in {'MISSING', 'EMPTY', 'PATCH'}, 'Invalid delivery state')
        if entry['delivery'] == 'MISSING':
            require(
                entry['patch_sha256'] is None and entry['patch_bytes'] is None,
                'Missing record cannot have patch bytes',
            )
            require(not folder.exists(), 'Unexpected result for a missing submission')
            result = blank(entry, plan['method'], 'MISSING')
        elif not folder.exists():
            result = blank(entry, plan['method'], 'NOT_RUN')
        elif not local(folder, 'RESULT.json').exists():
            result = blank(entry, plan['method'], 'INTERRUPTED')
            result['scorer_starts'] = int(local(folder, 'STARTED.json').is_file())
        else:
            result = read_result(row, folder, entry, plan['method'])
        records.append(result)
    return plan, records


@contextmanager
def exclusive(directory):
    import fcntl

    with local(directory, '.ce90-session').open('a+b') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise ValueError('Another process is writing the same output directory') from e
        yield


def execute(catalog, digest, rows, plan, inputs, out, store, bundle, work, resume):
    if not resume:
        out.mkdir(parents=True, mode=0o700, exist_ok=False)
    require(out.is_dir(), 'No run to resume')
    with exclusive(out):
        if not resume:
            atomic(out / 'PLAN.json', encoded(plan))
        old, records = load_run(out, catalog, digest)
        require(encoded(old) == encoded(plan), 'Plan or patch changed since the first invocation')
        require(
            not any(r['status'] == 'INTERRUPTED' for r in records),
            'Interrupted scorer: inspect original folder. No repeat call will be made.',
        )
        report = aggregate(plan, records, out)
        require(
            all(r['status'] in SETTLED | {'MISSING', 'NOT_RUN'} for r in records),
            'Unresolved scorer status. Inspect the original logs before any new experiment.',
        )
        for i, (row, item) in enumerate(zip(rows, plan['cases'])):
            if records[i]['status'] != 'NOT_RUN':
                continue
            key = row['case_id']
            print(f"[{i+1}/{len(rows)}] {key}", file=sys.stderr, flush=True)
            data, meta = inputs[key]
            folder = local(out, key)
            with finish_current_score() as pending_stop, stage(row, store, bundle, work) as base:
                active = prepare_runtime(row, base, store)
                evaluate(active, folder, base, meta, data)
                result = read_result(row, folder, item, plan['method'])
            records[i] = result
            report = aggregate(plan, records, out)
            print(
                f"  {result['status']} {result['reason']} ({result['seconds']:.1f}s)",
                file=sys.stderr,
                flush=True,
            )
            if pending_stop:
                break
            if result['status'] not in SETTLED:
                print(
                    'Stopped on an unresolved scorer/runtime state. Inspect the case logs.',
                    file=sys.stderr,
                )
                break
        return report


def comparison(left, right, out):
    a, b = left['cases'], right['cases']
    require(
        left['manifest_sha256'] == right['manifest_sha256']
        and [x['case_id'] for x in a] == [x['case_id'] for x in b],
        'Mismatched selections or releases',
    )
    pairs = []
    counts = {}
    for x, y in zip(a, b):
        key = x['behavior'] + '/' + y['behavior']
        counts[key] = counts.get(key, 0) + 1
        pairs.append(
            dict(
                case_id=x['case_id'],
                position=x['position'],
                primary_class=x['primary_class'],
                left_status=x['status'],
                right_status=y['status'],
                left_behavior=x['behavior'],
                right_behavior=y['behavior'],
                comparable='UNKNOWN' not in key,
                same_patch=bool(x['patch_sha256'] and x['patch_sha256'] == y['patch_sha256']),
            )
        )
    report = dict(
        left_method=left['method'],
        right_method=right['method'],
        left=left['totals'],
        right=right['totals'],
        planned=len(pairs),
        comparable=sum(p['comparable'] for p in pairs),
        outcomes=counts,
        manifest_sha256=left['manifest_sha256'],
        cases=pairs,
    )
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    atomic(out / 'comparison.json', encoded(report))
    atomic(out / 'comparison.csv', csv_bytes(pairs, list(pairs[0])))
    return report
