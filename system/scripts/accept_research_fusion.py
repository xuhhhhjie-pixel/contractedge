"""Verify the selected research combination through the formal local Live CLI."""
import argparse
from pathlib import Path
import json

from accept_common_live_single_loop import SUBMIT, case, load, payload, records

from contractedge.graph_repair.harness.research_fusion import source_tree_sha


def tagged(content, tag):
    return content.split(f'<{tag}>\n', 1)[1].split(f'</{tag}>', 1)[0]


def latest(body):
    return body['messages'][-1]['content']


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('profile', 'out', 'upstream', 'm1_response', 'm1_request'):
        cli.add_argument('--' + name.replace('_', '-'), type=Path, required=True)
    cli.add_argument('--abstain', action='store_true')
    args = cli.parse_args()
    upstream = load(args.upstream)
    assets = upstream['assets']
    args.dataset, args.modules, args.helm, args.parser = (
        Path(assets['public']).parent, Path(assets['modules']), Path(assets['helm']), Path(assets['m2_go_parser']))
    for field in ('profile', 'out'):
        setattr(args, field, getattr(args, field).resolve())
    args.out.mkdir(mode=0o700)
    profile = load(args.profile)
    assert profile['pricing']['usage_kind'] == 'SYNTHETIC_LOCAL'
    if args.abstain:
        assert profile['research']['m4']['kind'] == 'unregistered'
    else:
        assert profile['research']['m4']['kind'] == 'offline-krusty'

    data = {}
    fixture_response = load(args.m1_response)['content']
    original_m1_body = load(args.m1_request)

    def m1(body):
        assert body == original_m1_body
        assert body['response_format'] == {'type': 'json_object'}
        return fixture_response

    def start(body):
        assert 'B-prime' in latest(body) and 'ce-edit' in latest(body)
        assert 'Bash for other investigation and editing' not in latest(body)
        assert 'for editing and permitted execution' not in latest(body)
        assert 'a normal single Bash edit action' not in latest(body)
        assert 'Public baseline calibration' in latest(body)
        assert 'OBSERVED_ASSERTION_FAIL' in latest(body) and 'calibrated' in latest(body)
        return payload('ce-m2 {"op":"find","path":"api/internal/target/kusttarget.go","symbol":"KustTarget"}')

    def read_source(body):
        result = json.loads(tagged(latest(body), 'output'))
        hit = result['material']
        assert result['status'] == 'FOUND'
        data['before_source'] = result['source']
        data['path'] = hit['path']
        return payload('ce-m2 ' + json.dumps({
            'op': 'read', 'path': hit['path'], 'start': hit['start_line'], 'end': hit['start_line'],
        }))

    def bad_edit(body):
        result = json.loads(tagged(latest(body), 'output'))
        assert result['source'] == data['before_source']
        anchor = result['text'].rstrip('\n')
        assert anchor.startswith('type KustTarget struct')
        data['edit'] = {'edits': [{'change_id': 'fixture', 'path': result['path'], 'operation': 'MODIFY',
                                  'old_text': anchor, 'new_text': '// Fusion qualification only.\n'+anchor}]}
        return payload('ce-edit ' + json.dumps({**data['edit'], 'type': 'extra'}))

    def edit(body):
        rejected = json.loads(tagged(latest(body), 'output'))
        assert rejected['status'] == 'DELIVERY_INVALID_SHAPE' and not rejected['edits_applied']
        return payload('ce-edit ' + json.dumps(data['edit']))

    def try_shell(body):
        text = next(row['content'] for row in reversed(body['messages']) if '<public_candidate_check>' in row['content'])
        verdict = json.loads(tagged(text, 'output'))
        result = json.loads(tagged(text, 'public_candidate_check'))
        feedback = result['reducer']
        assert verdict['edits_applied'] and verdict['changed_paths'] == [data['path']]
        assert result['result']['status'] == 'OBSERVED_ASSERTION_FAIL'
        assert feedback['source_sha256'] != data['before_source']
        assert feedback['source_sha256'] == result['result']['source_sha256']
        assert feedback['next_actions'] and feedback['stale_from_previous']
        data['after_source'] = feedback['source_sha256']
        return payload(f"printf '\\n' >> /testbed/{data['path']}")

    def submit(body):
        assert 'Read-only file system' in latest(body)
        return payload(SUBMIT)

    def abstain_edit(body):
        text = latest(body)
        assert 'ABSTAINED' in text and 'NO_REGISTERED_PUBLIC_SCENARIO' in text and 'NOT_RUN' in text
        data['path'] = 'api/internal/target/kusttarget.go'
        return payload('ce-edit ' + json.dumps({'edits': [{
            'change_id': 'fixture', 'path': data['path'], 'operation': 'MODIFY',
            'old_text': 'type KustTarget struct {', 'new_text': '// Qualification abstention.\ntype KustTarget struct {',
        }]}))

    def abstain_submit(body):
        text = next(row['content'] for row in reversed(body['messages']) if '<public_candidate_check>' in row['content'])
        assert json.loads(tagged(text, 'output'))['edits_applied']
        result = json.loads(tagged(text, 'public_candidate_check'))
        assert result['status'] == 'ABSTAINED' and result['m5_execution'] == 'NOT_RUN' and result['m6_coverage'] == 'UNKNOWN'
        return payload(SUBMIT)

    replies = [m1, abstain_edit, abstain_submit] if args.abstain else [
        m1, start, read_source, bad_edit, edit, try_shell, submit,
    ]
    run, captures = case(args, 'fusion', replies, research=True, profile_path=args.profile,
                         m2_parser=args.parser, duplicate=True)
    assert not load(run / 'result.json')['real_provider_called']
    assert len(load(run / 'requests.json')) == load(run / 'result.json')['local_accounting']['calls'] == len(replies)
    resource = load(run / 'research_resource_preflight.json')
    assert resource['by_device']
    handoff = load(run / 'm1_handoff.json')
    assert handoff['call_sequence'] == 1 and handoff['mechanical']['status'] == 'MECHANICALLY_USABLE'
    assert load(run / 'delivery.json')['behavior_scoring'] == 'NOT_RUN'
    mount = next(row for row in load(run / 'container.json')['mounts'] if row['Destination'] == '/testbed')
    assert mount['RW'] is False
    candidate = Path(load(run / 'candidate/workspace.json')['source_root'])
    replay = Path(load(run / 'clean-broken/workspace.json')['source_root'])
    identity = source_tree_sha(candidate)
    assert identity == source_tree_sha(replay)
    if args.abstain:
        assert load(run / 'fusion_m5_abstention.json')['execution'] == 'NOT_RUN'
        assert not (run / 'candidate-checks').exists()
    else:
        assert data['after_source'] == identity
        rows = [row for row in records(run / 'candidate-checks/actions.jsonl') if row['status'] == 'EXECUTED']
        assert [row['action'] for row in rows] == [0, 4]
        assert rows[0]['source_sha256'] == data['before_source']
        assert rows[1]['source_sha256'] == data['after_source']
        for check in rows:
            receipt = load(run / 'candidate-checks' / check['receipt'] / 'execution/RESULT.json')
            assert receipt['binary_sha256'] and receipt['production_exit'] == 0
        ends = records(run / 'agent-state/agent-events.jsonl')
        assert any(event['event'] == 'initial_retrieval_ended' and event['requests'] == 4 for event in ends)
    print(json.dumps({'requests': len(captures), 'case_builds': 0 if args.abstain else 2,
                      'scorer_calls': 0, 'candidate_sha256': identity}, ensure_ascii=False))


if __name__ == '__main__':
    main()
