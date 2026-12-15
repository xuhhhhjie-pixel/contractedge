"""Read-only cross-version study audit. Never replace a strict key or authorize a run."""
import argparse
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess

from assets import HERE, read
from benchmark_index import INDEX, SCORE_LOCK
import compare_contracts
import compare_research_outcomes as outcomes
from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_entry, common_paid, investigation, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post
from export_arm_results import collect_arm
import research_selection
from round_guard import SCHEMA, slot_identities, unit_batch


BASE, STUDY = outcomes.ROLES
USAGE = (*outcomes.USAGE, 'provider_cache_hit_tokens', 'provider_cache_miss_tokens')
TIMES = ('controller_seconds', 'public_execution_seconds', 'score_stage_seconds', 'start_to_receipt_seconds')
ROOT = HERE.parent.parent
IMPLEMENTATION = 'system_implementation_sha256'
METHOD = frozenset({'initial_retrieval', 'm2', 'm2_prefer', 'research', 'research_fusion',
                    investigation.FIELD, public_feedback.FIELD, post.MARKER, post.OPTION, post.LOCATOR_FIELD})
LOCATION = frozenset({'scratch_root', 'fusion_pair', 'round_unit'})
# Extra space for public observations is attributed to the method. Model
# lifetime, spend, context, CPU/RAM, public time and scoring are shared.
COMMON = frozenset({'budget', 'case', 'model', 'resources', 'method_image', 'pricing', 'live_yaml_sha256',
                    'schema', 'public_execution_feedback', 'request_capacity', 'shared_public', 'tools',
                    'tools_sha256'})
POLICIES = ('delivery_policy', 'resource_wait_policy', 'recovery_policy', 'max_isolated_cache_failures',
            'retained_resource_policy')


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def common_diff(left, right, old, new):
    """Exact types, key presence and values. Bind both implementation digests explicitly."""
    if not all(outcomes.digest(x) for x in (old, new)):
        raise ValueError('Unpinned implementation')
    differences = set(left) ^ set(right)
    for k in (set(left) & set(right)) - {IMPLEMENTATION}:
        if canonical(left[k]) != canonical(right[k]):
            differences.add(k)
    if left.get(IMPLEMENTATION) != old or right.get(IMPLEMENTATION) != new:
        differences.add(IMPLEMENTATION)
    return sorted(differences)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _checked(path, expected):
    _require(outcomes.digest(expected) and not path.is_symlink() and file_sha(path) == expected,
             'Unbound or modified input: ' + path.name)
    return research_selection.read(path)


def _git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), '--no-replace-objects', *args])


def _source_digest(commit):
    """Recompute common_entry.tool_identity from immutable Git blobs, with no checkout."""
    prefix = 'system/src/contractedge/'
    listing = _git('ls-tree', '-rz', commit, '--', prefix)
    blobs = {}
    for item in listing.split(b'\0'):
        if not item:
            continue
        meta, name = item.split(b'\t', 1)
        mode, kind, identity = meta.split()
        path = name.decode()
        _require(mode in (b'100644', b'100755') and kind == b'blob' and path.startswith(prefix),
                 'Invalid implementation tree')
        relative = path[len(prefix):]
        if '__pycache__' not in Path(relative).parts and not relative.endswith('.pyc'):
            blobs[relative] = identity
    _require(bool(blobs), 'Empty implementation tree')
    raw = subprocess.check_output(
        ['git', '-C', str(ROOT), '--no-replace-objects', 'cat-file', '--batch'],
        input=b''.join(sha+b'\n' for sha in blobs.values()))
    position = 0
    files = {}
    for path, expected in blobs.items():
        end = raw.index(b'\n', position)
        oid, kind, size = raw[position:end].split()
        position = end+1
        stop = position+int(size)
        _require(oid == expected and kind == b'blob' and raw[stop:stop+1] == b'\n',
                 'Truncated implementation blob')
        files[path] = sha256(raw[position:stop]).hexdigest()
        position = stop+1
    _require(position == len(raw), 'Unexpected implementation blob')
    return compare_contracts.pair_key(files)


@lru_cache(None)
def _version(commit):
    _require(isinstance(commit, str) and re.fullmatch('[a-f0-9]{40}', commit), 'Expected an exact Git commit')
    _require(_git('rev-parse', '--verify', commit+'^{commit}').decode().strip() == commit, 'Unknown commit')
    release = json.loads(_git('show', commit+':system/release/VERSION.json'))
    _require(release['implementation_sha256'] == _source_digest(commit), 'Git implementation digest differs')
    for path in ('system/release/requirements-linux-amd64-py310.lock', 'system/requirements-dev.lock',
                 'system/release/score_admin.py', 'system/release/patch_line_prf.py'):
        release[path] = sha256(_git('show', commit+':'+path)).hexdigest()
    return release


@lru_cache(None)
def transition(previous, current):
    """Fingerprints what needs review, never infers equivalence from a file allowlist."""
    old, new = _version(previous), _version(current)
    preserved = [k for k in old if k.startswith('system/')]
    changes = _git('diff', '--no-ext-diff', '--no-renames', '--raw', '-z', '--abbrev=40',
                   previous, current, '--', 'system')
    return {'commits': [previous, current], 'implementations': [v['implementation_sha256'] for v in (old, new)],
            'changed_protected_files': sorted(k for k in preserved if old[k] != new[k]),
            'delta_sha256': sha256(changes).hexdigest()}


def _contract(round_, unit, plan, label, scores, members):
    row = plan['slots'][label]
    slot = row['slot']
    role, cid = slot['arm'], slot['id']
    files = plan['files']
    path = Path(slot['profile'])
    metadata = _checked(path, files[str(path)])
    binding = _checked(Path(slot['score_binding']), files[slot['score_binding']])
    manifest = Path(plan['resources'])
    _require(set(metadata) <= COMMON | LOCATION | (METHOD if role == STUDY else set()),
             'Unexpected method or configuration field')
    _require(common_entry.load_profile(path) == metadata, 'Profile changed')
    common_paid.validate_profile(metadata)
    marker = metadata['fusion_pair']
    _require(marker == dict(arm=role, implementation_sha256=plan['implementation_sha256'],
                            manifest=manifest.name, sha256=files[str(manifest)])
             and metadata['case'] == slot['case_binding'] and metadata['case']['id'] == cid
             and metadata['case']['dataset_main'] == plan['dataset']
             and metadata.get('shared_public') == slot['shared_public']
             and metadata['round_unit'] == plan['round_unit']
             and metadata['scratch_root'] == plan['scratch_root']
             and row['argv'][-2:] == ['--endpoint', common_paid.OFFICIAL_ENDPOINT]
             and row['quote']['sha256'] == files[row['body']] == file_sha(Path(row['body'])),
             'Incomplete case, role, endpoint or first request binding')
    if role == STUDY:
        _require(metadata[investigation.FIELD] == investigation.ADAPTIVE
                 and metadata[public_feedback.FIELD] == public_feedback.FOCUSED
                 and metadata['research_fusion']['implementation_sha256'] == plan['implementation_sha256'],
                 'Expected the reviewed v3 research method')
    registration = scores[cid]
    identity = slot['score_assets']
    _require(binding['case_id'] == cid and binding['broken']['sha256'] == metadata['case']['source_sha256']
             and all(canonical(binding[k]) == canonical(v) for k, v in identity.items())
             and binding.get('score_timeout_seconds') == registration['score_admin_lock'].get('scorer_timeout_seconds'),
             'Scoring asset, source, or timeout drift')
    contract = compare_contracts.export(plan, label, registration, members[cid],
                                        metadata['live_yaml_sha256'], plan['implementation_sha256'])
    shared = {**contract['common'],
              'profile': {k: metadata[k] for k in COMMON if k in metadata},
              'policies': {k: round_[k] for k in POLICIES if k in round_},
              'seed': plan['seed'], 'endpoint': row['argv'][-1],
              'score_binding_sha256': files[slot['score_binding']],
              'score_timeout_seconds': binding.get('score_timeout_seconds')}
    export_id = dict(case_id=cid, arm=role, system_commit=round_['system_commit'],
                     implementation_sha256=plan['implementation_sha256'], dataset_commit=plan['dataset'],
                     case_version=metadata['case']['case_version'], freeze_sha256=unit['freeze_sha256'],
                     pair_key_sha256=contract['pair_key_sha256'])
    return dict(common=shared, identity=export_id, method_sha256=compare_contracts.pair_key(contract['method']),
                plan=plan, tag=label, batch=path.parent)


def inspect(root, expected, role, implementation, *, subset=None):
    """Only local files under trusted, explicitly pinned round and binding roots."""
    root = root.resolve(strict=True)
    index = _checked(root/'ROUND.json', expected)
    selection = _checked(root/'SELECTION.json', index['selection_sha256'])
    version = _version(index['system_commit'])
    members = read(INDEX)
    scores = {**read(SCORE_LOCK), **read(HERE/'cases.json')}
    _require(index['schema'] == SCHEMA and role in outcomes.ROLES and index['mode'] == role.lower()
             and selection['mode'] == index['mode'] and bool(index['units'])
             and len(index['units']) == len(selection['units'])
             and version['implementation_sha256'] == index['implementation_sha256'] == implementation
             and version['dataset_commit'] == index['dataset'] == members['dataset_commit'],
             'Unreviewed role, version, or dataset')
    if role == STUDY:
        research_selection.validate(selection)
    rows, ids, seen = {}, set(), set()
    for number, (unit, selected) in enumerate(zip(index['units'], selection['units']), 1):
        batch = unit_batch(root, number)
        plan = _checked(batch/'freeze.json', unit['freeze_sha256'])
        order = [f'{cid}.{role}' for cid in selected['case_order']]
        manifest = _checked(Path(plan['resources']), plan['files'][plan['resources']])
        _require(unit['number'] == selected['planning_unit'] == number and type(plan['seed']) is int
                 and plan['seed'] == selected['planning_seed_only'] and not plan.get('qualification_only')
                 and plan['mode'] == index['mode'] and plan['dataset'] == index['dataset']
                 and plan['implementation_sha256'] == implementation
                 and plan['order'] == order and set(plan['slots']) == set(order)
                 and plan['round_unit']['number'] == number and Path(plan['round_unit']['root']) == root
                 and slot_identities(plan) == unit['slots']
                 and manifest['cases'] == [plan['slots'][k]['slot'] for k in order],
                 'Unit, seed, case order or round identity drift')
        if role == STUDY:
            research_selection.verify(plan)
        for reg in unit['slots']:
            cid, tag = reg['case'], reg['slot']
            _require(reg['arm'] == role and cid not in seen and reg['live_id'] != reg['score_id']
                     and not ids.intersection((reg['live_id'], reg['score_id'])), 'Missing or duplicate case identity')
            seen.add(cid)
            ids.update((reg['live_id'], reg['score_id']))
            if subset is not None and cid not in subset:
                continue
            for key in ('live_out', 'score_out', 'profile'):
                _require(Path(plan['slots'][tag]['slot'][key]).resolve().parent == batch, 'Ambiguous slot paths')
            rows[cid] = _contract(index, unit, plan, tag, scores, members['cases'])
    limits = dict(calls_per_arm=24, reservation_micro_cny=300000, arm_micro_cny=7200000,
                  total_calls=24*len(seen), total_micro_cny=7200000*len(seen), scores=len(seen))
    _require(canonical(index['limits']) == canonical(limits), 'Unrecognized round limits')
    return rows


def backend(live, count, model, initial_sha256=None):
    """Require a verified response for every actual transport, including M1."""
    if type(count) is not int or not 1 <= count <= 24:
        return None
    try:
        directory = live/'provider-attempts'
        names = [f'{n:02d}' for n in range(1, count+1)]
        if sorted(p.parent.name for p in directory.glob('*/transport_entry.json')) != names:
            return None
        versions = set()
        for name in names:
            attempt = directory/name
            entry = research_selection.read(attempt/'transport_entry.json')
            result = research_selection.read(attempt/'transport_result.json')
            if name == '01' and initial_sha256 is not None and entry['body_sha256'] != initial_sha256:
                return None
            request = _checked(attempt/'request.body', entry['body_sha256'])
            response = _checked(attempt/'response.body', result['response_sha256'])
            expected = common_paid.OFFICIAL_ENDPOINT + '/chat/completions'
            fingerprint = response.get('system_fingerprint')
            if (request['model'] != model or response['model'] != model or entry['mode'] != 'paid'
                    or any(entry[k] != result[k] for k in ('body_sha256', 'mode', 'start_monotonic', 'expected_url'))
                    or entry['expected_url'] != expected or result['final_url'] != expected
                    or research_selection.read(attempt/'http.json')['status'] != 200
                    or not isinstance(fingerprint, str) or not fingerprint):
                return None
            versions.add((model, fingerprint))
        return next(iter(versions)) if len(versions) == 1 else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _arm(row, gt):
    slot = row['plan']['slots'][row['tag']]['slot']
    live = Path(slot['live_out'])
    result = collect_arm(plan=row['plan'], tag=row['tag'], batch=row['batch'], identity=row['identity'],
                         reference=gt.get(live.name))
    version = backend(live, result['accounting'].get('model_requests_dispatched'), row['common']['model']['id'],
                      row['plan']['slots'][row['tag']]['quote']['sha256'])
    return result, version


def _statistics(pairs):
    """Only measured, verified pairs. Preserve counts separately for each metric."""
    fields = {k: [] for k in ('pass', *USAGE, *TIMES, *outcomes.GT)}
    for first, second in pairs:
        pair = (first, second)
        fields['pass'].append(tuple(int(r['state']['behavior'] == 'PASS') for r in pair))
        for k in USAGE:
            values = tuple(r['accounting'].get(k) for r in pair)
            if all(type(v) is int and v >= 0 for v in values):
                fields[k].append(values)
        for k in TIMES:
            times = tuple(r['time'].get(k) for r in pair)
            if all(type(t) in (int, float) and math.isfinite(t) and t >= 0 for t in times):
                fields[k].append(times)
        if (all(map(outcomes.ground_truth, pair)) and
                all(first['gt'][k] == second['gt'][k] for k in ('reference_sha256', 'base_sha256'))):
            for k in outcomes.GT:
                fields[k].append(tuple(r['gt'][k] for r in pair))
    table = Counter(fields['pass'])
    wins, losses = table[0, 1], table[1, 0]
    n = wins + losses
    prob = min(1, 2*sum(math.comb(n, i) for i in range(min(wins, losses)+1)) / 2**n) if n else None
    return dict(paired={k: outcomes.summary(v) for k, v in fields.items()},
                pass_discordance=dict(research_only=wins, baseline_only=losses,
                                      both_pass=table[1, 1], neither=table[0, 0], exact_two_sided_p=prob))


def _projection(arm):
    """Keep observed failures and costs even for unpaired, stopped or incomplete arms."""
    metrics = {k: arm['accounting'].get(k) for k in USAGE}
    metrics.update({k: arm['time'].get(k) for k in TIMES})
    metrics.update({k: arm['state'].get(k) for k in ('behavior', 'execution', 'legal_delivery',
                                                       'score_status_raw', 'score_calls_confirmed')})
    valid = outcomes.ground_truth(arm)
    metrics.update({k: arm['gt'][k] if valid else None for k in outcomes.GT})
    return metrics


def audit(baseline, study, old, new, reviewed, gt):
    results, pairs, sources = [], [], {}
    for case, right in study.items():
        left = baseline.get(case)
        if not left:
            results.append(dict(case=case, status='MISSING_BASELINE'))
            continue
        keys = (left['identity']['system_commit'], right['identity']['system_commit'])
        proof = transition(*keys)
        review = compare_contracts.pair_key(proof)
        sources[review] = proof
        differences = common_diff(left['common'], right['common'], old, new)
        record = dict(case=case, source_review_sha256=review, differing_fields=differences,
                      strict_keys={r['identity']['arm']: r['identity']['pair_key_sha256'] for r in (left, right)},
                      freeze_sha256s=[r['identity']['freeze_sha256'] for r in (left, right)],
                      method_sha256=right['method_sha256'])
        results.append(record)
        if differences or proof['changed_protected_files']:
            record['status'] = 'CONTRACT_MISMATCH'
            continue
        if review not in reviewed:
            record['status'] = 'REQUIRES_SOURCE_REVIEW'
            continue
        (a, va), (b, vb) = (_arm(r, gt) for r in (left, right))
        record['observations'] = {BASE: _projection(a), STUDY: _projection(b)}
        if not all(map(outcomes.determined, (a, b))):
            record['status'] = 'NO_COMPLETED_PAIR'
        elif not all(outcomes.settled(r['accounting']) for r in (a, b)):
            record['status'] = 'INCOMPLETE_ACCOUNTING'
        elif not va or va != vb:
            record['status'] = 'BACKEND_UNVERIFIED_OR_CHANGED'
        else:
            record.update(status='PAIRED', backend_sha256=compare_contracts.pair_key(va))
            pairs.append((a, b))
    _require(set(reviewed) <= set(sources), 'Stale source review')
    matched = sum(r['status'] not in ('MISSING_BASELINE', 'CONTRACT_MISMATCH') for r in results)
    return dict(schema='contractedge.research_only_audit.v1', planned=len(study), preflight_matches=matched,
                completed_pairs=len(pairs), status_counts=dict(Counter(r['status'] for r in results)),
                source_transitions=sources, cases=results, **_statistics(pairs))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--baseline', nargs=2, required=True, action='append', metavar=('ROOT', 'ROUND_SHA256'))
    cli.add_argument('--research', nargs=2, required=True, metavar=('ROOT', 'ROUND_SHA256'))
    cli.add_argument('--baseline-implementation', required=True)
    cli.add_argument('--reviewed-transition', action='append', default=[])
    cli.add_argument('--gt-index', nargs=2, metavar=('PATH', 'SHA256'))
    args = cli.parse_args()
    old = args.baseline_implementation
    new = read(HERE/'VERSION.json')['implementation_sha256']
    _require(common_entry.tool_identity(HERE.parent/'src/contractedge') == new, 'Unexpected installed implementation')
    study = inspect(Path(args.research[0]), args.research[1], STUDY, new)
    plans = {}
    seen = set()
    for path, digest in args.baseline:
        rows = inspect(Path(path), digest, BASE, old, subset=set(study))
        _require(not set(rows).intersection(plans), 'Duplicate baseline case across rounds')
        plans.update(rows)
    for row in [*plans.values(), *study.values()]:
        slot = row['plan']['slots'][row['tag']]['slot']
        ids = {Path(slot[k]).name for k in ('live_out', 'score_out')}
        _require(len(ids) == 2 and not seen.intersection(ids), 'Reused run or score identity')
        seen.update(ids)
    gt = _checked(Path(args.gt_index[0]), args.gt_index[1]) if args.gt_index else {}
    report = audit(plans, study, old, new, set(args.reviewed_transition), gt)
    report.update(baseline_rounds=[d for _, d in args.baseline], research_round=args.research[1],
                  reviewed_transitions=args.reviewed_transition)
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    main()
