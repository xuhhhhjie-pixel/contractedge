"""Qualify registered modules on 5940 with only loopback fixed responses."""
from argparse import ArgumentParser, Namespace
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import json
import shlex
import shutil

from accept_common_live_single_loop import BASE, MODEL, SYSTEM, SUBMIT, case, load, payload, records
from contractedge.dataset.benchmark import file_sha
from contractedge.experiments import m1
from contractedge.graph_repair import m2
from contractedge.graph_repair.harness.common_checks import source_tree_sha

TARGET = 'api/internal/target/kusttarget.go'
CASE = 'R3-KUSTOMIZE-5940'


def check_file(path, digest):
    if file_sha(path) != digest:
        raise ValueError(f'Frozen packet identity changed: {path}')
    return path


def run_m1(root, packet, digest, response, expected_wire):
    config = m1.load_config(SYSTEM / 'configs/m1-evidence-roles.json')
    assert response['metadata']['finish_reason'] == 'stop'
    hits = []

    class FixedM1(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            if (hits or self.path != '/chat/completions'
                    or self.headers['Authorization'] != 'Bearer fixture-without-provider-credentials'
                    or raw != expected_wire):
                self.send_error(409)
                return
            hits.append(m1.sha(raw))
            output = json.dumps({
                'id': 'local-m1',
                'model': MODEL,
                'choices': [{'message': {'content': response['content']}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 23, 'completion_tokens': 11, 'total_tokens': 34},
            }).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(output)))
            self.end_headers()
            self.wfile.write(output)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), FixedM1) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            args = Namespace(out=root, packet_sha256=digest,
                             fixture_origin=f'http://127.0.0.1:{server.server_port}')
            assert m1.run(args, config, packet.read_bytes()) == 0
        finally:
            server.shutdown()
            worker.join()
    assert len(hits) == 1
    assert load(root / 'result.json')['status'] == 'MECHANICALLY_USABLE'
    return root / 'handoff.json'


def profiles(out, previous_profile, handoff, record):
    profile = load(previous_profile)
    assert profile['case']['id'] == CASE
    assert profile['case']['dataset_main'] == record['dataset_main']
    assert profile['case']['source_sha256'] == record['qualification_case']['broken_sha256']
    assert profile['case']['task_manifest_sha256'] == record['qualification_case']['manifest_sha256']
    assert profile['model']['id'] == MODEL and profile['initial_retrieval'] is True
    assert profile['m2_prefer'] is True
    assert not set(profile) & {'supplied_source', 'm2_usage_task', 'ordinary_batch'}
    profile['pricing']['usage_kind'] = 'SYNTHETIC_LOCAL'
    for key in ('action_budget_diagnostic',):
        profile.pop(key, None)
    baseline = deepcopy(profile)
    for key in ('research', 'm2', 'initial_retrieval', 'm2_prefer'):
        del baseline[key]
    baseline_reference = load(BASE)
    assert baseline['case']['dataset_main'] == baseline_reference['case']['dataset_main']
    baseline_path = out / 'ordinary.json'
    m1.save(baseline_path, baseline)

    research_path = out / 'registered-research-qualification.json'
    registered = profile['research']
    assert registered['editing'] == 'native-shell'
    asset_dir = previous_profile.parent / 'live-research-5940'
    new_dir = out / asset_dir.name
    new_dir.mkdir(mode=0o700)
    m1_ref = registered['m1']
    check_ref = registered['m4']
    assert m1_ref['sha256'] == record['qualification_case']['m1_handoff_sha256']
    assert check_ref['sha256'] == record['qualification_case']['m4_check_sha256']
    check_file(handoff, m1_ref['sha256'])
    shutil.copyfile(handoff, out / m1_ref['file'])
    shutil.copyfile(check_file(previous_profile.parent / check_ref['file'], check_ref['sha256']),
                    out / check_ref['file'])
    for name, digest in check_ref['fixture_files'].items():
        relative = Path(check_ref['fixture_root']) / name
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(check_file(previous_profile.parent / relative, digest), target)
    m1.save(research_path, profile)
    return baseline_path, research_path


def latest(body):
    return body['messages'][-1]['content']


def tagged(message, tag):
    return message.split(f'<{tag}>\n', 1)[1].split(f'</{tag}>', 1)[0]


def retrieve(question, options):
    return payload('ce-m2 ' + json.dumps(options, separators=(',', ':'))).replace(
        'THOUGHT: fixed transport fixture.', 'THOUGHT: ' + question, 1)


def neutral_edit(path, marker, *, early=False):
    edit = f"printf '\\n// {marker}\\n' >> {shlex.quote(path)}"
    if early:
        return payload(edit).replace('THOUGHT: fixed transport fixture.', 'THOUGHT: EDIT neutral wiring fixture.', 1)
    return payload(edit)


def run_live(args, baseline, research, handoff, public_requirement):
    facts = {}

    def read_declaration(body):
        found = json.loads(tagged(latest(body), 'output'))
        assert found['status'] == 'FOUND'
        material = found['material']
        assert material['path'] == TARGET
        facts['m2_find'] = {'source': found['source'], 'path': material['path'],
                            'start_line': material['start_line'], 'end_line': material['end_line'],
                            'received_in_request': 2}
        return retrieve('Can I confirm the declaration at the reported source position?', {
            'op': 'read', 'path': material['path'], 'start': material['start_line'],
            'end': min(material['end_line'], material['start_line'] + 2),
        })

    def first_edit(body):
        read = json.loads(tagged(latest(body), 'output'))
        assert read['source'] == facts['m2_find']['source'] and read['path'] == TARGET
        assert 'type KustTarget struct' in read['text']
        facts['m2_read'] = {k: read[k] for k in ('source', 'path', 'start_line', 'end_line', 'content_sha256')}
        facts['m2_read']['received_in_request'] = 3
        return neutral_edit(read['path'], 'Research assembly fixture one.', early=True)

    def receive_check(body, request):
        message = next(msg['content'] for msg in reversed(body['messages'])
                       if '<public_candidate_check>' in msg['content'])
        feedback = json.loads(tagged(message, 'public_candidate_check'))
        observed = feedback['result']
        assert observed['status'] == 'OBSERVED_ASSERTION_FAIL'
        assert observed['production_exit'] == 0 and observed['assertion_observations']
        assert all(feedback[k] for k in ('check_id', 'behavior', 'condition', 'basis'))
        facts[f'received_check_{request}'] = feedback
        return observed['source_sha256']

    def second_edit(body):
        # The second fixture action is conditional on actually receiving the
        # first candidate's production observation. It does not fix the case.
        assert receive_check(body, 4) != facts['m2_read']['source']
        assert any(m['content'] == m2.INITIAL_RETRIEVAL_HANDOFF for m in body['messages'])
        return neutral_edit(facts['m2_read']['path'], 'Research assembly fixture two.')

    def submit(body):
        assert receive_check(body, 5) != facts['received_check_4']['result']['source_sha256']
        return payload(SUBMIT)

    _, plain = case(args, 'ordinary', [payload(SUBMIT)], profile_path=baseline)
    run, captured = case(args, 'registered-research', [
        retrieve('Where is the written declaration for this public package user of the target object?', {
            'op': 'find', 'path': TARGET, 'symbol': 'KustTarget'}),
        read_declaration, first_edit, second_edit, submit,
    ], research=True, profile_path=research, m2_parser=args.parser, duplicate=True)
    plain_user, research_user = [rows[0]['messages'][1]['content'] for rows in (plain, captured)]
    assert plain[0]['messages'][0] == captured[0]['messages'][0]
    assert public_requirement in plain_user and public_requirement in research_user
    assert 'ce-m2' not in plain_user and 'Offline B-prime' not in plain_user
    assert 'ce-m2' in research_user and 'Offline B-prime' in research_user
    assert json.dumps(load(handoff), ensure_ascii=False) in research_user
    checks = [row for row in records(run / 'candidate-checks/actions.jsonl') if row['status'] == 'EXECUTED']
    assert [row['action'] for row in checks] == [3, 4]
    for row, observed_request in zip(checks, (4, 5)):
        feedback = facts[f'received_check_{observed_request}']
        folder = run / 'candidate-checks' / row['receipt']
        receipt = load(folder / 'execution/RESULT.json')
        assert receipt['source_sha256'] == row['source_sha256'] == feedback['result']['source_sha256']
        assert receipt['assertion_observations'] == feedback['result']['assertion_observations']
        assert receipt['binary_sha256'] and receipt['build']['returncode'] == receipt['run']['returncode'] == 0
        assert source_tree_sha(folder / 'source') == receipt['source_sha256']
    delivery = load(run / 'delivery.json')
    assert delivery['status'] == 'SEALED' and delivery['behavior_scoring'] == 'NOT_RUN'
    assert delivery['baseline_tree'] == '6ce7280bd290745cbd764d584beb6b20c7769a9a'
    assert delivery['candidate_tree'] == delivery['replay_tree'] != delivery['baseline_tree']
    assert delivery['paths'] == [TARGET] and b'Research assembly fixture two.' in (run / 'candidate.patch').read_bytes()
    return facts


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--assembly', required=True, type=Path)
    cli.add_argument('--out', required=True, type=Path)
    cli.add_argument('--reuse-m1', type=Path)
    args = cli.parse_args()
    args.assembly = args.assembly.resolve(strict=True)
    args.out = args.out.resolve()
    record = load(args.assembly)
    locked_case = record['qualification_case']
    reports = args.assembly.parent.parent
    previous = check_file(reports / locked_case['prior_fixture_freeze'], locked_case['prior_fixture_freeze_sha256'])
    frozen = load(previous)
    assets = frozen['assets']
    args.dataset = Path(assets['public']).parent
    args.modules = Path(assets['modules'])
    args.helm = Path(assets['helm'])
    args.parser = check_file(Path(assets['m2_go_parser']),
                             frozen['asset_digests']['parser']['sha256'])
    assert args.dataset / 'tools' == Path(assets['tools'])
    packet = check_file(reports / locked_case['m1_packet'], locked_case['m1_packet_sha256'])
    raw = check_file(reports / locked_case['m1_response'], locked_case['m1_response_sha256'])
    request = check_file(raw.with_name('request.body'),
                         'd5b6ab3081fade305b6371c26d2cd49ce04b8c977cedf299084627b0f7f8b0f1')
    public_task = args.dataset / 'public' / 'R3' / 'tasks' / CASE
    public_manifest = check_file(public_task / 'manifest.json', locked_case['manifest_sha256'])
    check_file(public_task / 'source.tar.gz', locked_case['broken_sha256'])
    import yaml
    required = yaml.safe_load((public_task / 'task.yaml').read_text())['requirement_file']
    requirement = check_file(public_task / required, locked_case['task_sha256']).read_text().strip()
    assert load(public_manifest)['file_sha256'][required] == locked_case['task_sha256']

    args.out.mkdir(mode=0o700, exist_ok=False)
    if args.reuse_m1:
        prior = args.reuse_m1.resolve(strict=True)
        status = load(prior / 'result.json')
        assert status['status'] == 'MECHANICALLY_USABLE' and status['usage_origin'] == 'SYNTHETIC'
        assert status['packet_sha256'] == locked_case['m1_packet_sha256']
        assert (prior / 'request.body').read_bytes() == request.read_bytes()
        assert load(prior / 'response.json')['content'] == load(raw)['content']
        generated = check_file(prior / 'handoff.json', locked_case['m1_handoff_sha256'])
    else:
        generated = run_m1(args.out / 'm1', packet, locked_case['m1_packet_sha256'],
                           load(raw), request.read_bytes())
    baseline, research = profiles(args.out, previous.with_name('PROFILE.json'), generated, record)
    facts = run_live(args, baseline, research, generated, requirement)
    m1.save(args.out / 'handoffs.json', facts)


if __name__ == '__main__':
    main()
