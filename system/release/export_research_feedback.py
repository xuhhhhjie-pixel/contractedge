"""Read-only process evidence for a single public feedback Live directory."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from export_arm_results import delivery_view, digest, lines, maybe, read
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.graph_repair.harness.public_feedback import VERSIONS
from contractedge.source.snapshot import compute_snapshot


def delivery_state(live, row, projection):
    if not projection:
        return 'PERSISTED_ONLY'
    path = live / 'provider-attempts' / f"{projection['next_request']:02d}"
    entry = maybe(path / 'transport_entry.json')
    if not entry:
        return 'PERSISTED_ONLY'
    body = path / 'request.body'
    if (not body.is_file() or digest(body) != entry['body_sha256']
            or entry['start_monotonic'] < row['end_monotonic']):
        return 'UNVERIFIED'
    messages = read(body)['messages']
    for message in messages:
        text = message['content']
        if (message['role'] == 'user' and sha256(text.encode()).hexdigest() == projection['content_sha256']):
            block = text.rpartition('<public_feedback>')[2].partition('</public_feedback>')[0]
            if not block or json.loads(block) != row['public_feedback']['note']:
                return 'UNVERIFIED'
            break
    else:
        return 'UNVERIFIED'
    result = maybe(path / 'transport_result.json')
    if (result.get('body_sha256') == entry['body_sha256']
            and result.get('start_monotonic') == entry['start_monotonic']
            and maybe(path / 'http.json').get('status') == 200
            and (path / 'response.body').is_file()
            and digest(path / 'response.body') == result.get('response_sha256')):
        return 'RESPONSE_RECORDED'
    return 'TRANSPORT_ENTERED'


def final_check(live, events):
    delivery = maybe(live / 'delivery.json')
    valid, _ = delivery_view(live, maybe(live / 'writer_closure.json'), delivery)
    replay = live / 'clean-broken/source'
    source = delivery.get('final_source_sha256')
    if not valid or not replay.is_dir() or replay.is_symlink() or source_tree_sha(replay) != source:
        return None
    snapshot = compute_snapshot(replay).snapshot_id
    return next((event['status'] for event in reversed(events)
                 if event['source_sha256'] == source and event['snapshot'] == snapshot
                 and event['status'] != 'NOT_CHECKED'), 'NOT_CHECKED')


def investigation_metrics(rows):
    """Count tool actions only. Emitting a page is separate from requesting another one."""
    result = dict(m2_read_ranges=0, m2_paged_ranges=0, m2_read_continuations=0, shell_paged=0,
                  public_logs_paged=0, page_requests=0, page_rejections=0, rejected_edits=0,
                  first_read_action=None)
    previous = 0
    for row in rows:
        sequence = row['sequence']
        if type(sequence) is not int or sequence <= previous:
            raise ValueError('Invalid investigation action order')
        previous = sequence
        if row.get('m2', {}).get('status') == 'TEXT_RANGE':
            result['m2_read_ranges'] += 1
            if result['first_read_action'] is None:
                result['first_read_action'] = sequence
            query = json.loads(row['command'].strip().partition(' ')[2])
            if query.get('byte_offset', 0) > 0:
                result['m2_read_continuations'] += 1
            if row.get('model_output'):
                view = json.loads(row['model_output'])
                if view.get('presentation', {}).get('status') == 'PARTIAL_SOURCE_RANGE':
                    result['m2_paged_ranges'] += 1
        result['shell_paged'] += int('shell_page' in row)
        result['public_logs_paged'] += int('public_log_page' in row)
        if row.get('page_request') is True:
            result['page_requests'] += 1
            result['page_rejections'] += int(row.get('returncode') == 1)
        result['rejected_edits'] += int(row.get('literal', {}).get('edits_applied') is False)
    return result


def export(live):
    selection = read(live / 'public-feedback-selection.json')
    if selection['version'] not in VERSIONS:
        raise ValueError('Unexpected feedback protocol')
    projections = lines(live / 'public-feedback-projections.jsonl')
    projected = {p['action']: p for p in projections}
    if len(projected) != len(projections):
        raise ValueError('Duplicate feedback projection')
    edits, events, hints, repeats = [], [], [], []
    rows = lines(live / 'tools.jsonl')
    for row in rows:
        if 'decision_hint' in row:
            hints.append({'action': row['sequence'], 'hint': row['decision_hint']})
        if 'same_output_as' in row:
            repeats.append({'action': row['sequence'], 'original': row['same_output_as']})
        edit = row.get('literal')
        if edit and edit['edits_applied'] and edit['before_snapshot'] != edit['candidate_snapshot']:
            edits.append((row['sequence'], edit['candidate_snapshot']))
        if 'public_feedback' not in row:
            continue
        evidence = row['public_feedback']
        note = evidence['note']
        if (note['action'] != row['sequence'] or note['scope'] != selection['scope']
                or (edit and note['snapshot'] != edit['candidate_snapshot'])
                or (events and events[-1]['action'] >= row['sequence'])):
            raise ValueError('Inconsistent feedback history')
        state = delivery_state(live, row, projected.pop(row['sequence'], None))
        events.append({**note, 'source_sha256': evidence['source_sha256'], 'delivery': state})
    if projected:
        raise ValueError('Missing feedback action')
    chains = []
    for event in events:
        if event['status'] not in ('MISMATCH', 'EXECUTION_FAILED'):
            continue
        # Temporal association only. Do not claim that a message caused the next edit.
        after = None
        if event['delivery'] == 'RESPONSE_RECORDED':
            after = next(((n, s) for n, s in edits if n > event['action'] and s != event['snapshot']), None)
        recheck = None
        if after:
            recheck = next((e for e in events if e['action'] >= after[0] and e['snapshot'] == after[1]
                            and e['status'] not in ('NOT_CHECKED', 'UNOBSERVED')), None)
        chains.append({'diagnostic': event['action'], 'delivery': event['delivery'],
                       'subsequent_edit': after[0] if after else None,
                       'recheck': recheck['action'] if recheck else None,
                       'recheck_status': recheck['status'] if recheck else None})
    return {'selection': selection, 'events': events, 'diagnostics': chains,
            'investigation': investigation_metrics(rows) if (live/'tools.jsonl').is_file() else None,
            'decision_hints': hints, 'repeated_shell_outputs': repeats,
            'first_changed_edit': edits[0][0] if edits else None,
            'final_public_status': final_check(live, events)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', type=Path, required=True)
    print(json.dumps(export(parser.parse_args().live), sort_keys=True))
