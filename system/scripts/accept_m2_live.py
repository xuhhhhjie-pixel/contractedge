"""No-fee formal Live M2 qualification with the real public Kustomize route."""
import argparse
import json
from pathlib import Path

from accept_common_live_single_loop import SYSTEM, SUBMIT, case, load, payload, records

TARGET = 'api/internal/target/kusttarget.go'
HELM = 'api/types/helmchartargs.go'


def action(op, **arguments):
    return payload('ce-m2 ' + json.dumps({'op': op, **arguments}, separators=(',', ':')))


def verify_m2(args):
    base = SYSTEM / 'configs/common-live-m2-off-loopback.json'
    enabled = SYSTEM / 'configs/common-live-m2-on-loopback.json'
    off_profile, on_profile = load(base), load(enabled)
    assert off_profile.pop('m2')['m2_retrieval'] is False
    assert on_profile.pop('m2')['m2_retrieval'] is True and off_profile == on_profile

    repeatable_write = payload('printf x >> /tmp/m2-side-effect && wc -c < /tmp/m2-side-effect')
    find = action('find', path=HELM, symbol='HelmChart.AsHelmArgs')
    inspect_new = action('find', path=TARGET, symbol='M2IntegrationFixture')
    # This engineering edit does not implement any part of the public task.
    edit = payload("printf '\\nfunc M2IntegrationFixture() string { return \"fixture\" }\\n' >> " + TARGET)
    _, before = case(args, 'm2-off', [repeatable_write, repeatable_write, payload(SUBMIT)],
                     research=True, profile_path=base)
    run, after = case(args, 'm2-on', [
        repeatable_write, repeatable_write, find, find, inspect_new,
        action('read', path='api/internal/../../.git/config', start=1, end=1),
        edit, inspect_new, find, payload(SUBMIT),
    ], research=True, profile_path=enabled, m2_parser=args.parser)
    verify_recorded(run, before, after)


def verify_recorded(run, before, after):
    off_first, on_first = before[0]['messages'], after[0]['messages']
    assert off_first[0] == on_first[0]
    assert 'ce-m2' not in off_first[1]['content'] and 'ce-m2' in on_first[1]['content']
    assert '<public_candidate_check>' not in before[1]['messages'][-1]['content']
    assert before[1]['messages'][-1] == after[1]['messages'][-1]
    assert before[2]['messages'][-1] == after[2]['messages'][-1]
    assert '\n2\n' in after[2]['messages'][-1]['content']

    tools = records(run / 'tools.jsonl')
    retrievals = {row['sequence']: json.loads(row['output']) for row in tools if 'm2' in row}
    first, repeated, absent, refused, new, invalidated = [retrievals[i] for i in (3, 4, 5, 6, 8, 9)]
    material = first['material']
    assert first['status'] == 'FOUND' and material['text'].startswith('func (h HelmChart) AsHelmArgs')
    assert material['complete_declaration'] and material['start_line'] == 154
    assert repeated['material']['repeat'] and repeated['material']['text'] == material['text']
    assert absent['status'] == 'NOT_FOUND_IN_SCANNED_SCOPE'
    assert refused['status'] == 'PATH_OUTSIDE_PUBLIC_SCOPE'
    assert new['material']['text'] == 'func M2IntegrationFixture() string { return "fixture" }'
    assert first['source'] != new['source'] and new['source'] == invalidated['source']
    assert invalidated['material']['text'] == material['text'] and not invalidated['material']['repeat']
    for number, result in retrievals.items():
        hits = after[number]['messages'][-1]['content']
        assert tools[number-1]['output'] in hits
        assert result['source'] in hits
        assert len(tools[number-1]['output'].encode()) <= 8000

    checks = records(run / 'candidate-checks/actions.jsonl')
    builds = [row for row in checks if row['status'] == 'EXECUTED']
    assert len(builds) == 1 and builds[0]['source_sha256'] == new['source']
    assert builds[0]['action'] == 7
    assert load(run / 'result.json')['run_status'] == 'Submitted'
    assert load(run / 'delivery.json')['status'] == 'SEALED'
    assert b'M2IntegrationFixture' in (run / 'candidate.patch').read_bytes()
    print('M2 on/off, real source read, revision, Bash effects and replay verified', flush=True)
    receipt = run / 'candidate-checks' / builds[0]['receipt']
    if not (receipt / 'execution/RESULT.json').is_file():
        fault = load(receipt / 'execution_error.json')
        message = after[7]['messages'][-1]['content']
        assert '<public_candidate_check>' in message and fault['status'] in message
        assert new['source'] in message
        raise RuntimeError(f'M4 production build not verified: {fault["status"]} ({fault["error_type"]})')
    result = load(receipt / 'execution/RESULT.json')
    assert result['status'] == 'OBSERVED_ASSERTION_FAIL' and result['binary_sha256']
    check_feedback = after[7]['messages'][-1]['content']
    assert '<public_candidate_check>' in check_feedback and 'OBSERVED_ASSERTION_FAIL' in check_feedback
    assert new['source'] in check_feedback
    print('M4 production build and feedback verified', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('dataset', 'out', 'modules', 'helm', 'parser'):
        parser.add_argument('--'+name, type=Path)
    parser.add_argument('--verify-existing', type=Path)
    args = parser.parse_args()
    if args.verify_existing:
        root = args.verify_existing.resolve()
        before, after = ([row['body'] for row in records(root / name / 'received.jsonl')]
                         for name in ('m2-off', 'm2-on'))
        verify_recorded(root / 'm2-on/run', before, after)
        return
    for name in ('dataset', 'out', 'modules', 'helm', 'parser'):
        path = getattr(args, name)
        if path is None:
            parser.error('--' + name + ' is required for a new run')
        setattr(args, name, path.resolve())
    args.out.mkdir(mode=0o700)
    verify_m2(args)


if __name__ == '__main__':
    main()
