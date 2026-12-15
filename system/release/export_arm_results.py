"""Export ordinary-arm receipts and planned-denominator statistics without launching work."""
import argparse
from collections import Counter
import csv
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from statistics import mean, median

from assets import HERE, read
from benchmark_index import INDEX, SCORE_LOCK
from compare_contracts import export as compare_contract
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.source.snapshot import compute_snapshot
from patch_line_prf import METRIC, changes
from round_guard import unit_batch


def maybe(path):
    return read(path) if path.is_file() else {}


def lines(path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_bytes().splitlines() if line]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def checked(path, expected):
    if digest(path) != expected:
        raise ValueError(f'Identity mismatch: {path.name}')
    return read(path)


def number(value):
    return type(value) in (int, float) and value >= 0


def total(values):
    return sum(values) if all(number(v) for v in values) else None


def span(start, end):
    if not start or not end:
        return None
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return seconds if seconds >= 0 else None


def elapsed(row):
    start, end = row.get('start_monotonic'), row.get('end_monotonic')
    return end - start if number(start) and number(end) and end >= start else None


def reported_usage(entries):
    records = []
    for entry in sorted(entries):
        directory = entry.parent
        result = maybe(directory/'transport_result.json')
        body = directory/'response.body'
        usage = None
        if (maybe(directory/'http.json').get('status') == 200 and body.is_file()
                and digest(body) == result.get('response_sha256')):
            try:
                payload = read(body)
                usage = payload.get('usage') if isinstance(payload,dict) else None
            except ValueError:
                pass
        records.append(usage if isinstance(usage,dict) else None)
    return records


def accounting(live, started, generation, admission):
    money = maybe(live/'money.json')
    ledger = money.get('calls', [])
    settled = [row for row in ledger if row['status'] == 'SETTLED']
    pending = [row for row in ledger if row['status'] != 'SETTLED']
    settled_usage = [row.get('usage') or {} for row in settled]
    attempts = live/'provider-attempts'
    entries = list(attempts.glob('*/transport_entry.json'))
    local = (live/'transport.jsonl').is_file() and not attempts.is_dir()
    observed = len(lines(live/'transport.jsonl')) if local else len(entries)
    complete = not started or generation.get('closed') is True
    dispatched = generation.get('transport_entries') if complete and started else None
    if type(dispatched) is not int:
        dispatched = observed if complete and (attempts.is_dir() or local or not started) else None

    reported = reported_usage(entries)
    selected_usage = reported
    if len(settled_usage) == dispatched and any(row is None for row in reported):
        selected_usage = settled_usage  # Complete legacy settlement evidence.

    def usage(key):
        if dispatched == 0:
            return 0
        if dispatched is None or len(selected_usage) != dispatched:
            return None
        return total([row.get(key) if row else None for row in selected_usage])

    return {
        'model_requests_dispatched': dispatched,
        'confirmed_transport_entries': observed if attempts.is_dir() or local or not started else dispatched,
        'settled_requests': len(settled) if money or not started else None,
        'requests_refused_before_dispatch': int(bool(admission)) if complete or admission else None,
        'provider_input_tokens': None if local else usage('prompt_tokens'),
        'provider_output_tokens': None if local else usage('completion_tokens'),
        'provider_cache_hit_tokens': None if local else usage('prompt_cache_hit_tokens'),
        'provider_cache_miss_tokens': None if local else usage('prompt_cache_miss_tokens'),
        'provider_usage_by_settlement': settled_usage if money and not local else None,
        'provider_usage_by_transport': reported if attempts.is_dir() else None,
        'reserved_micro_cny': total([row.get('reserved_micro_cny') for row in ledger]) if money or not started else None,
        'settled_micro_cny': total([row.get('charged_micro_cny') for row in settled]) if money or not started else None,
        'unknown_reservations': len(pending) if money or not started else None,
        'unknown_reserved_micro_cny': total([row.get('reserved_micro_cny') for row in pending]) if money or not started else None,
        'admission_reason': admission.get('reason') if admission else None,
        'usage_origin': 'SYNTHETIC_LOCAL' if local else 'PROVIDER_REPORTED' if attempts.is_dir() else None,
    }


def delivery_view(live, writer, delivery):
    proof = delivery.get('status') in {'SEALED', 'EMPTY_PATCH'}
    paths = delivery.get('paths')
    path = live/'candidate.patch'
    base = {'sha256': delivery.get('patch_sha256'), 'empty_patch': None,
            'changed_files': None, 'added_lines': None, 'deleted_lines': None}
    if not proof:
        return False if delivery else None, base
    valid = (writer.get('dispatch_closed') is True and writer.get('remaining') == []
             and bool(delivery.get('candidate_tree'))
             and delivery['candidate_tree'] == delivery.get('replay_tree')
             and path.is_file() and digest(path) == delivery.get('patch_sha256'))
    if not valid:
        return False, base
    base.update(empty_patch=path.stat().st_size == 0,
                changed_files=len(set(paths)) if isinstance(paths,list) else None)
    try:
        stats = changes(path.read_bytes())
    except ValueError:
        return True, base
    base.update(added_lines=sum(n for (_, direction, _), n in stats.items() if direction == b'+'),
                deleted_lines=sum(n for (_, direction, _), n in stats.items() if direction == b'-'))
    return True, base


def sealed_replay_snapshot(live, final_source_sha256):
    """Resolve the same project root as the sealed replay, never a guessed child."""
    if not final_source_sha256:
        return None
    try:
        workspace = live.resolve(strict=True) / 'clean-broken'
        source = workspace / 'source'
        manifest = workspace / 'workspace.json'
        if workspace.is_symlink() or source.is_symlink() or manifest.is_symlink():
            return None
        root = source
        if manifest.exists():
            if not manifest.is_file():
                return None
            record = read(manifest)
            name = record.get('source_root') if isinstance(record, dict) else None
            if not isinstance(name, str):
                return None
            root = Path(name)
            if not root.is_relative_to(source) or '..' in root.parts:
                return None
            # Reject intermediate links too, including links back into this workspace.
            parent = source
            for part in root.relative_to(source).parts:
                parent = parent / part
                if parent.is_symlink():
                    return None
        # Only legacy layouts with no manifest may implicitly use source itself.
        if not root.is_dir() or source_tree_sha(root) != final_source_sha256:
            return None
        return compute_snapshot(root).snapshot_id
    except (OSError, ValueError, RuntimeError):
        return None


def public_checks(live, complete):
    explicit = [item for item in lines(live/'tools.jsonl')
                if item.get('command','').strip() == 'ce-public'
                and (live/'public-checks'/str(item.get('sequence'))/'launcher/process-started.json').is_file()]
    registered = [item for item in lines(live/'candidate-checks/actions.jsonl') if item.get('status') == 'EXECUTED']
    auto_events = lines(live/'automatic-public-events.jsonl')
    automatic = [item for item in auto_events
                 if item.get('status') in {'RUN_CLOSED','RUN_INTERRUPTED'} and item.get('started') is True]
    measurements = [elapsed(item) for item in explicit]
    for item in registered:
        raw = item.get('observation', {})
        scenarios = raw.get('scenarios') or []
        measurements.append(raw.get('elapsed_seconds', total([r.get('elapsed_seconds') for r in scenarios])
                                    if scenarios else None))
    measurements.extend(item.get('seconds') for item in automatic)
    return len(measurements) if complete else None, total(measurements) if complete else None


def context_refused(reason):
    """Keep the raw stop reason intact and match complete live capacity codes only."""
    if reason == 'CONTEXT_LIMIT':
        return True
    prefix = 'Live request capacity refusal: '
    if not isinstance(reason, str) or not reason.startswith(prefix):
        return False
    return 'CONTEXT_LIMIT' in reason[len(prefix):].split(', ')


def process_view(live, started, generation, run, admission, delivery):
    """Read recorded action and wire evidence without inferring edits from shell text."""
    keys = ('first_edit_after_request', 'substantive_change_count', 'public_feedback_dispatched',
            'final_candidate_publicly_checked', 'context_limit', 'request_budget_exhausted', 'tool_stop')
    value = dict.fromkeys(keys)
    reasons = dict.fromkeys(keys, 'NOT_STARTED' if not started else 'NOT_COLLECTED')
    if not started:
        return {**value, 'missing': reasons}

    stop = generation.get('run_status') or run.get('run_status')
    if stop is not None:
        value['tool_stop'] = stop == 'ToolStop'
        value['context_limit'] = context_refused(admission.get('reason'))
        value['request_budget_exhausted'] = (
            stop == 'BudgetStop' and (run.get('detail') or '').startswith('Global model calls budget exhausted:'))
    by_action = {row['sequence']: row for row in lines(live/'tools.jsonl')}
    action_path = live/'candidate-checks/actions.jsonl'
    changes = [row for row in lines(action_path) if row.get('status') in {'EXECUTED', 'REUSED_IDENTICAL'}]
    if generation.get('closed') is True and action_path.is_file():
        value['substantive_change_count'] = len(changes)
        if not changes:
            reasons['first_edit_after_request'] = 'NOT_APPLICABLE'

    requests = []
    complete = generation.get('closed') is True
    for entry in sorted((live/'provider-attempts').glob('*/transport_entry.json')):
        transport = read(entry)
        body = entry.parent/'request.body'
        if not body.is_file() or digest(body) != transport.get('body_sha256'):
            complete = False
            continue
        requests.append((int(entry.parent.name), transport.get('start_monotonic'), read(body)['messages']))
    complete = complete and len(requests) == generation.get('transport_entries')
    if changes and complete:
        first = by_action.get(changes[0]['action'], {}).get('start_monotonic')
        if number(first):
            before = [index for index, when, _ in requests if number(when) and when <= first]
            if before:
                value['first_edit_after_request'] = max(before)

    visible = {(row['system_observation'], row.get('end_monotonic')) for row in by_action.values()
               if isinstance(row.get('system_observation'), str)}
    explicit = [(row.get('public_execution_receipt'), row.get('end_monotonic')) for row in by_action.values()
                if isinstance(row.get('public_execution_receipt'), dict)]
    projection = maybe(live/'automatic-public-delivery.json')
    sent = False
    for index, when, messages in requests:
        if not number(when):
            complete = False
            continue
        for msg in messages:
            if msg.get('role') not in {'user', 'tool'} or not isinstance(msg.get('content'), str):
                continue
            text = msg['content']
            if index == projection.get('next_request') and sha256(text.encode()).hexdigest() == projection.get('content_sha256'):
                sent = True
            candidates = re.findall(r'<public_candidate_check>\s*(.*?)\s*</public_candidate_check>', text, re.S)
            if any(note in candidates and number(end) and end <= when for note, end in visible):
                sent = True
            for receipt in re.findall(r'<public_execution_receipt>\s*(.*?)\s*</public_execution_receipt>', text, re.S):
                try:
                    content = json.loads(receipt)
                except ValueError:
                    continue
                if any(content == note and number(end) and end <= when for note, end in explicit):
                    sent = True
    if sent or complete:
        value['public_feedback_dispatched'] = sent

    final = delivery.get('final_source_sha256')
    if final:
        matched = any(
            row.get('source_sha256') == final and row.get('closure_confirmed') is True
            and row.get('observation', {}).get('source_sha256') == final
            and not row.get('observation', {}).get('status', '').startswith('INFRA')
            for row in changes)
        explicit_snapshots = {note.get('snapshot_id') for note, _ in explicit
                              if note.get('execution_status') in {'EXECUTION_PASS', 'EXECUTION_FAILED'}}
        if not matched and explicit_snapshots:
            replay_id = sealed_replay_snapshot(live, final)
            if replay_id is not None:
                matched = replay_id in explicit_snapshots
                if not projection:
                    value['final_candidate_publicly_checked'] = matched
            else:
                reasons['final_candidate_publicly_checked'] = 'SEALED_REPLAY_UNAVAILABLE'
        if matched or (action_path.is_file() and not explicit_snapshots and not projection):
            value['final_candidate_publicly_checked'] = matched
    elif delivery.get('status') in {'SEALED', 'EMPTY_PATCH'}:
        reasons['final_candidate_publicly_checked'] = 'SEALED_SNAPSHOT_BINDING_NOT_RECORDED'
    return {**value, 'missing': {key: reasons[key] for key in keys if value[key] is None}}


def flattened(row):
    for key in ('schema', 'qualification_only'):
        yield key, row[key]
    for group, record in row.items():
        if isinstance(record, dict):
            for key, value in record.items():
                yield f'{group}.{key}', json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict,list)) else value


def export_files(output_dir, report, round_root):
    if output_dir.resolve().is_relative_to(round_root.resolve()):
        raise ValueError('Export outputs must be outside the immutable round')
    output_dir.mkdir(mode=0o700)
    (output_dir/'arms.json').write_text(json.dumps(report['arms'], indent=2, allow_nan=False) + '\n')
    (output_dir/'statistics.json').write_text(json.dumps(report['statistics'], indent=2, allow_nan=False) + '\n')
    rows = [dict(flattened(row)) for row in report['arms']]
    with (output_dir/'arms.csv').open('w', newline='', encoding='utf-8') as stream:
        names = sorted({key for row in rows for key in row})
        writer = csv.DictWriter(stream, fieldnames=names)
        if names:
            writer.writeheader()
            writer.writerows(rows)

def retained(*roots):
    present = [p for p in roots if p.is_dir()]
    if not present:
        return None
    count = size = 0
    for root in present:
        for directory, _, files in os.walk(root, followlinks=False):
            for name in files:
                file = Path(directory)/name
                try:
                    if not file.is_symlink() and file.is_file():
                        size += file.stat().st_size
                        count += 1
                except FileNotFoundError:
                    return None
    return {'logical_bytes_at_export':size,'regular_files_at_export':count}


def gt_view(reference, legal, patch, broken):
    result = {'metric': METRIC, 'status': 'NOT_RUN', 'reason': 'CANDIDATE_NOT_SEALED',
              'base_sha256': broken, 'reference_sha256': None, 'candidate_sha256':patch['sha256'],
              'precision': None, 'recall': None, 'f1': None, 'lemod_reference': None}
    if not legal:
        return result
    if not reference:
        return {**result, 'status':'MISSING', 'reason':'MISSING_ARTIFACT'}
    if (reference.get('candidate_sha256') != patch['sha256'] or reference.get('broken_sha256') != broken
            or reference.get('metric') != METRIC):
        return {**result, 'status':'NOT_COMPUTABLE', 'reason':'GT_IDENTITY_MISMATCH'}
    if (reference.get('status') == 'COMPUTED' and reference.get('reference_sha256')
            and all(number(reference.get(k)) and reference[k] <= 1 for k in ('precision','recall','f1'))):
        return {**result, 'status':'COMPUTED','reason':None,
                **{k:reference.get(k) for k in ('reference_sha256','precision','recall','f1','lemod_reference')}}
    return {**result, 'status':'NOT_COMPUTABLE','reason':reference.get('reason') or 'NOT_COMPUTABLE'}


def missing_reasons(sections, *, started, scored, gt):
    reasons={}
    for name, group in sections.items():
        for key, value in group.items():
            if value is not None:
                continue
            if name == 'gt':
                reason = gt.get('reason') or 'NOT_REPORTED'
            elif not started:
                reason = 'NOT_STARTED'
            elif key.startswith('score_') and not scored:
                reason = 'NOT_RUN'
            elif key.startswith('provider_'):
                reason = 'NOT_REPORTED'
            elif key in {'peak_rss_bytes','cpu_seconds','public_execution_seconds'}:
                reason = 'NOT_COLLECTED'
            elif key in {'pass','reason','admission_reason'}:
                reason = 'NOT_APPLICABLE'
            else:
                reason = 'MISSING_ARTIFACT'
            reasons[f'{name}.{key}'] = reason
    return reasons


def arm_result(*, plan, tag, batch, identity, reference=None, qualification=False):
    slot = plan['slots'][tag]['slot']
    live, score = (Path(slot[key]) for key in ('live_out','score_out'))
    log = batch.parent/'logs'
    stage = lambda suffix: maybe(log/f'{tag}.{suffix}.json')
    run = maybe(live/'result.json')
    generation = maybe(live/'generation_closed.json')
    writer = maybe(live/'writer_closure.json')
    admission = maybe(live/'admission_stop.json')
    delivery = maybe(live/'delivery.json')
    grade = maybe(score/'RESULT.json')
    start_receipt = maybe(score/'SCORER_STARTED.json')
    started = live.exists() or score.exists() or bool(stage('live.started'))
    terminal = maybe(log/'BATCH_TERMINAL.json').get('slots',{}).get(tag,{})
    completion = stage('completion')
    legal, patch = delivery_view(live,writer,delivery)
    status = grade.get('status')
    raw_score = score/'independent-score/score.json'
    trusted_score = bool(legal and grade.get('scorer_invocations') == 1
                         and patch['sha256'] == grade.get('patch_sha256')
                         and raw_score.is_file() and digest(raw_score) == grade.get('score_sha256'))
    behavior = status if trusted_score and status in {'PASS','SEMANTIC_FAIL'} else 'UNKNOWN'
    technical = (terminal.get('status') not in (None,'COMPLETED','NOT_STARTED')
                 or bool(status and status not in {'PASS','SEMANTIC_FAIL'})
                 or run.get('run_status') not in (None,'Submitted','BudgetStop'))
    execution = ('TECHNICAL_STOP' if technical else 'COMPLETED' if completion else
                 'UNKNOWN' if started else 'UNSTARTED')
    known_calls = grade.get('scorer_invocations', start_receipt.get('scorer_invocations'))
    if known_calls is None and not (score/'INVOCATION.json').exists() and (not started or terminal):
        known_calls = 0
    replay = (bool(delivery.get('candidate_tree'))
              and delivery['candidate_tree'] == delivery.get('replay_tree')) if delivery else None
    state = {'execution':execution,'generation_stop_raw':generation.get('run_status') or run.get('run_status'),
             'delivery_status_raw':delivery.get('status'),'legal_delivery':legal,
             'writer_closed':writer.get('dispatch_closed'),'replayed':replay,
             'score_status_raw':status,'score_reason_raw':grade.get('reason'),
             'score_calls_confirmed':known_calls,'behavior':behavior,
             'pass':behavior == 'PASS' if behavior != 'UNKNOWN' else None,
             'score_receipt_verified':trusted_score if grade else None,
             'reason':('SCORE_RECEIPT_NOT_VERIFIED' if status in {'PASS','SEMANTIC_FAIL'} and not trusted_score else
                       terminal.get('detail') or run.get('detail') or admission.get('reason'))}
    usage = accounting(live,started,generation,admission)
    count, seconds = public_checks(live, not started or generation.get('closed') is True)
    stage_start = stage('preflight.started').get('utc')
    terminal_batch = maybe(log/'BATCH_TERMINAL.json')
    stage_end = completion.get('utc') or (terminal_batch.get('utc') if terminal.get('status') == 'EXCEPTION_STOP' else None)
    score_time = stage('score.exit').get('elapsed_seconds')
    time = {'controller_seconds':run.get('elapsed_seconds',stage('live.exit').get('elapsed_seconds')),
            'public_execution_count':count,'public_execution_seconds':seconds,
            'score_seconds':score_time if known_calls else None,
            'score_time_basis':'SUPERVISED_SCORE_STAGE_INCLUDING_PREFLIGHT' if known_calls and score_time is not None else None,
            'score_stage_seconds':score_time,
            'start_to_receipt_seconds':span(stage_start,stage_end),
            'preflight_started_utc':stage_start,'archive_receipt_utc':stage_end}
    # Some score-launch versions lack UTC receipts. The enclosing score stage
    # remains separately measurable but includes launch preflight.
    resources = {'preflight_available':maybe(live/'batch_preflight.json').get('available'),
                 'retained':retained(live,score),
                 'cpu_seconds':None,'peak_rss_bytes':None}
    gt = gt_view(reference,legal,patch,slot['case_binding']['source_sha256'])
    actual = {**identity,'run_id':live.name,'score_id':score.name,
              'profile_sha256':plan['files'][slot['profile']],
              'candidate_tree':delivery.get('candidate_tree'),
              'score_adapter_sha256':slot['score_assets']['adapter_sha256']}
    grouped = {'identity':actual,'state':state,'accounting':usage,'time':time,'patch':patch,
               'resources':resources,'gt':gt}
    try:
        process = process_view(live,started,generation,run,admission,delivery if legal else {})
    except (ValueError, TypeError, KeyError, OSError):
        process = {'missing': {'process_evidence': 'EVIDENCE_READ_FAILED'}}
    return {'schema':'contractedge.ordinary_arm_result.v2','qualification_only':qualification,
            **grouped,'process':process, 'null_reasons':missing_reasons(grouped,started=started,scored=bool(known_calls),gt=gt)}


def collect_arm(*, plan, tag, batch, identity, reference=None, qualification=False):
    try:
        return arm_result(plan=plan,tag=tag,batch=batch,identity=identity,
                          reference=reference,qualification=qualification)
    except (ValueError, KeyError, TypeError, OSError) as error:
        # A damaged receipt cannot erase this planned slot or turn an unknown
        # counter into zero. Fail closed on the round/profile identity in main.
        groups = ('identity','state','accounting','time','patch','resources','gt')
        schema = read(HERE/'result_contract_v2.json')['properties']
        row = {key:dict.fromkeys(schema[key]['required']) for key in groups}
        slot = plan['slots'][tag]['slot']
        row['identity'].update(identity,run_id=Path(slot['live_out']).name,
                               score_id=Path(slot['score_out']).name,
                               profile_sha256=plan['files'][slot['profile']],
                               score_adapter_sha256=slot['score_assets']['adapter_sha256'])
        row['state'].update(execution='UNKNOWN',behavior='UNKNOWN',
                            reason=f'EVIDENCE_READ_FAILED:{type(error).__name__}')
        row['gt'].update(metric=METRIC,status='NOT_COMPUTABLE',reason='EVIDENCE_READ_FAILED',
                         base_sha256=slot['case_binding']['source_sha256'])
        missing = {f'{group}.{key}':'EVIDENCE_READ_FAILED' for group in groups
                   for key,value in row[group].items() if value is None}
        return {'schema':'contractedge.ordinary_arm_result.v2','qualification_only':qualification,
                **row,'null_reasons':missing}


def statistics_for(rows, planned):
    official = [r for r in rows if not r['qualification_only']]
    states = [r['state'] for r in official]
    series = {}
    for group, fields in {'accounting':('model_requests_dispatched','provider_input_tokens',
                                        'provider_output_tokens','settled_micro_cny'),
                          'time':('controller_seconds','public_execution_count','public_execution_seconds',
                                  'score_seconds','start_to_receipt_seconds'),
                          'gt':('precision','recall','f1')}.items():
        for key in fields:
            sample=[r[group][key] for r in official if number(r[group][key])]
            series[key]={'count':len(sample),'missing_from_plan':planned-len(sample),
                         'total':sum(sample) if sample else None,'mean':mean(sample) if sample else None,
                         'median':median(sample) if sample else None}
    started = [r['time'] for r in official if r['state']['execution'] != 'UNSTARTED']
    window = None
    if started and all(t['preflight_started_utc'] and t['archive_receipt_utc'] for t in started):
        window = span(min(t['preflight_started_utc'] for t in started),
                      max(t['archive_receipt_utc'] for t in started))
    result = {'planned':planned,'official_rows':len(official),'observed_run_window_seconds':window,
            'independent_pass':sum(s['pass'] is True for s in states),
            'legal_delivery_and_pass':sum(s['pass'] is True and s['legal_delivery'] for s in states),
            'legal_delivery':sum(s['legal_delivery'] is True for s in states),
            'score_result_coverage':sum(s.get('score_receipt_verified') is True for s in states),
            'behavior_result_coverage':sum(s['behavior'] != 'UNKNOWN' for s in states),
            'score_call_coverage':sum(number(s['score_calls_confirmed']) and s['score_calls_confirmed']>0 for s in states),
            'execution_status_counts':dict(Counter(s['execution'] for s in states)),
            'behavior_status_counts':dict(Counter(s['behavior'] for s in states)),
            'score_status_counts':dict(Counter(s['score_status_raw'] or 'NO_RAW_RESULT' for s in states)),
            'gt_computed':sum(r['gt']['status']=='COMPUTED' for r in official),'observations':series,
            'note':'Stage sums overlap. Wall clock is the earliest to latest recorded receipt for started slots.'}
    result['rates_over_planned'] = {key:result[key]/planned if planned else None for key in (
        'independent_pass','legal_delivery_and_pass','legal_delivery','score_result_coverage',
        'behavior_result_coverage','gt_computed')}
    flags = [r['patch']['empty_patch'] for r in official if type(r['patch']['empty_patch']) is bool]
    result['empty_patch'] = {'count':sum(flags),'observed_sealed_patches':len(flags),
                             'missing_from_plan':planned-len(flags),
                             'rate_over_observed':sum(flags)/len(flags) if flags else None}
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--round',type=Path,required=True)
    cli.add_argument('--round-sha256',required=True)
    cli.add_argument('--gt-index',type=Path,help='Private post-seal metric results indexed by run_id')
    cli.add_argument('--output-dir', type=Path, help='New directory outside the run for JSON and CSV exports')
    args=cli.parse_args()
    round_ = checked(args.round/'ROUND.json',args.round_sha256)
    if round_.get('mode','pairs') not in {'baseline','pairs','research'}:
        cli.error('Only ordinary BASELINE/RESEARCH slots are supported')
    gt = read(args.gt_index) if args.gt_index else {}
    members=read(INDEX)
    scores={**read(SCORE_LOCK),**read(HERE/'cases.json')}
    rows=[]
    for unit in round_['units']:
        batch=unit_batch(args.round,unit['number'])
        plan=checked(batch/'freeze.json',unit['freeze_sha256'])
        if (plan['implementation_sha256'] != round_['implementation_sha256']
                or plan['dataset'] != round_['dataset']
                or plan['mode'] != round_.get('mode','pairs')
                or plan['order'] != [row['slot'] for row in unit['slots']]):
            raise ValueError('Frozen slot, code, or dataset drift')
        for registration in unit['slots']:
            tag=registration['slot']
            slot=plan['slots'][tag]['slot']
            if (slot['id'] != registration['case'] or slot['arm'] != registration['arm']
                    or Path(slot['live_out']).name != registration['live_id']
                    or Path(slot['score_out']).name != registration['score_id']):
                raise ValueError('Frozen run or score identity drift')
            case=slot['id']
            prof=Path(slot['profile'])
            metadata=checked(prof,plan['files'][str(prof)])
            contract=compare_contract(plan,tag,scores[case],members['cases'][case],
                                      metadata['live_yaml_sha256'],plan['implementation_sha256'])
            identity={'case_id':case,'arm':slot['arm'],'system_commit':round_['system_commit'],
                      'implementation_sha256':plan['implementation_sha256'],'dataset_commit':plan['dataset'],
                      'case_version':metadata['case']['case_version'],'freeze_sha256':unit['freeze_sha256'],
                      'pair_key_sha256':contract['pair_key_sha256']}
            rows.append(collect_arm(plan=plan,tag=tag,batch=batch,identity=identity,
                                   reference=gt.get(Path(slot['live_out']).name),
                                   qualification=bool(plan.get('qualification_only'))))
    report = {'schema':'contractedge.ordinary_round_results.v2','round_sha256':args.round_sha256,
              'arms':rows,'statistics':statistics_for(rows,sum(len(u['slots']) for u in round_['units']))}
    if args.output_dir:
        export_files(args.output_dir, report, args.round)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__=='__main__':
    main()
