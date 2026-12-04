"""No-fee acceptance using the formal common Live CLI and a loopback fixture."""
import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from threading import Thread
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.state import append_jsonl, write_json

SYSTEM = Path(__file__).resolve().parents[1]
YAML = SYSTEM / 'tests/graph_repair/livesweagent.fixture.yaml'
BASE = SYSTEM / 'configs/common-live-local-20261127.json'
RESEARCH = SYSTEM / 'configs/common-live-research-5940.json'
M1_BASE = SYSTEM / 'configs/m1-live-baseline.json'
MODEL = 'deepseek-flash'
SUBMIT = 'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'
KUBE_EDIT = "printf '\\n# common-live engineering fixture\\n' >> kubespawner/spawner.py"
KUSTOMIZE_EDIT = "printf '\\n// common-live engineering fixture\\n' >> api/internal/target/kusttarget.go"
FENCE = chr(96) * 3


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def load(path):
    return json.loads(path.read_text())


def payload(action):
    return f'THOUGHT: fixed transport fixture.\n\n{FENCE}bash\n{action}\n{FENCE}'


def case(args, name, responses, *, research=False, mutation=None, missing_usage=False, duplicate=False,
         profile_path=None, m2_parser=None, public_root=None, tools_root=None, supervised_argv=None):
    dest = args.out / name
    dest.mkdir(mode=0o700)
    run = dest / 'run'
    base = profile_path or (RESEARCH if research else BASE)
    if mutation:
        config = load(base)
        mutation(config)
        # Research assets are relative to the profile directory. Copy only the
        # registered public files for this temporary capacity counterexample.
        profile = dest / 'profile.json'
        if research:
            import shutil
            shutil.copytree(base.parent/'live-research-5940', dest/'live-research-5940')
        write_json(profile, config)
    else:
        profile = base
    if supervised_argv is not None and (load(profile)['pricing']['usage_kind'] != 'SYNTHETIC_LOCAL'
            or any(arg in supervised_argv for arg in ('--authorization', '--provider-config', '--endpoint'))
            or supervised_argv[:3] != [sys.executable, '-m', 'contractedge.graph_repair.harness.common_entry']
            or supervised_argv[supervised_argv.index('--profile')+1] != str(profile)):
        raise ValueError('The loopback supervisor requires a synthetic local profile and public entry argv')
    captured, errors = [], []

    class LocalResponses(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                assert self.path == '/v1/chat/completions'
                assert self.headers['Authorization'] == 'Bearer contractedge-local-only'
                body = self.rfile.read(int(self.headers['Content-Length']))
                index = len(captured)
                captured.append(json.loads(body))
                append_jsonl(dest/'received.jsonl', {'body':captured[-1],'bytes':len(body),
                                                   'sha256':hashlib.sha256(body).hexdigest()})
                assert index < len(responses), 'Unexpected additional request'
                response = responses[index]
                content = response(captured[-1]) if callable(response) else response
                reply = {'id':'local-fixture','model':MODEL,
                         'choices':[{'message':{'content':content},'finish_reason':'stop'}]}
                if not missing_usage:
                    reply['usage'] = {'prompt_tokens':23,'completion_tokens':11,'total_tokens':34}
                append_jsonl(dest/'fixture_responses.jsonl', reply)
                raw = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception as exc:
                errors.append(type(exc).__name__ + ': ' + str(exc))
                self.send_error(500)

        def log_message(self, *_):
            pass

    names = {'PATH','HOME','LANG','LC_ALL','DOCKER_HOST','PYTHONPATH'}
    if 'scratch_root' in load(profile):
        names.update(('TMPDIR', 'TMP', 'TEMP'))
    env = {name: value for name,value in os.environ.items() if name in names}
    env.update(MSWEA_SILENT_STARTUP='1', PYTHONDONTWRITEBYTECODE='1',
               MSWEA_GLOBAL_CONFIG_DIR=str(dest/'mini-config'))
    started = time.monotonic()
    with ThreadingHTTPServer(('127.0.0.1',0),LocalResponses) as server:
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            ordinary_wrapper = not research and not mutation and profile_path is None
            entry = 'contractedge.experiments.m1' if ordinary_wrapper else 'contractedge.graph_repair.harness.common_entry'
            profile_args = ['live','--config',str(M1_BASE)] if ordinary_wrapper else ['--profile',str(profile)]
            command = [sys.executable,'-m',entry,*profile_args,
                       '--public',str(public_root or args.dataset/'public'),
                       '--tools',str(tools_root or args.dataset/'tools'),
                       '--live-yaml',str(YAML),'--endpoint',f'http://127.0.0.1:{server.server_port}/v1',
                       '--out',str(run)]
            if research:
                command.extend(['--check-modules',str(args.modules),'--check-helm',str(args.helm)])
            if m2_parser is not None:
                command.extend(['--m2-go-parser',str(m2_parser),'--m2-go-parser-sha256',file_sha(m2_parser)])
            if supervised_argv is not None:
                from contractedge.execution import live_supervision

                command = supervised_argv + ['--endpoint',f'http://127.0.0.1:{server.server_port}/v1']
                run = Path(command[command.index('--out')+1])
                binding = {'slot':name, 'freeze_sha256':file_sha(profile), 'qualification_only':True}
                write_json(dest/'invocation.json',command)
                code = live_supervision.supervise(command, cwd=SYSTEM, env=env, out=run,
                                                  log=dest/'supervision', binding=binding)
                assert code == 0, (name,code,(dest/'supervision/controller.stderr').read_text())
                live_supervision.require_successful_exit(run,dest/'supervision',slot=name,freeze=file_sha(profile))
            else:
                write_json(dest/'invocation.json',command)
                completed = subprocess.run(command,env=env,capture_output=True,text=True,timeout=420)
                (dest/'cli.stdout').write_text(completed.stdout)
                (dest/'cli.stderr').write_text(completed.stderr)
                assert completed.returncode == 0, (name, completed.returncode,
                    load(run/'result.json') if (run/'result.json').is_file() else completed.stderr)
            if duplicate:
                before = file_sha(run/'money.json')
                count = len(captured)
                repeated = subprocess.run(command,env=env,capture_output=True,text=True,timeout=50)
                (dest/'duplicate.stderr').write_text(repeated.stderr)
                assert repeated.returncode != 0 and len(captured) == count and before == file_sha(run/'money.json')
        finally:
            server.shutdown()
            thread.join()
    assert not errors, errors
    assert len(captured) == len(responses), (name,len(captured),len(responses))
    result = load(run/'result.json')
    delivery = result['delivery']
    assert not result['real_provider_called']
    assert delivery['candidate_tree']==delivery['replay_tree']
    assert delivery['sealed_at_monotonic']>=delivery['writer_closure_at_monotonic']
    assert load(run/'writer_closure.json')['remaining']==[]
    receipt = {'case':name,'local_http_requests':len(captured),'run_status':result['run_status'],
               'delivery_status':delivery['status'],'elapsed_seconds':time.monotonic()-started}
    write_json(dest/'acceptance.json',receipt)
    print(receipt,flush=True)
    return run, captured


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('dataset','out','modules','helm','fixture-patch'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--only',choices=('all','research','ordinary','stops'),default='all')
    args=parser.parse_args()
    args.out=args.out.resolve()
    if not all(getattr(args,key).is_absolute() for key in ('dataset','modules','helm','fixture_patch')):
        raise ValueError('Data and fixture inputs must use absolute paths')
    assert file_sha(args.fixture_patch)=='855750742acc89135b37e2636ff4893973dca0328a1d8b7bc7d2ea973dc1cd70'
    args.out.mkdir(mode=0o700)
    if args.only in {'all','ordinary'}:
        run, captured = case(args,'ordinary',[
            'Engineering format counterexample without a command',
            payload('sed -i s/old/new/ no-such-input.txt'),
            payload('printf ordinary-tool-output'), payload(KUBE_EDIT), payload(SUBMIT)])
        assert load(run/'result.json')['run_status']=='Submitted'
        assert not (run/'candidate-checks').exists()
        wanted = [m['content'] for request in captured for m in request['messages']]
        assert any('EXACTLY ONE action' in m and 'found 0' in m for m in wanted)
        assert any('no-such-input.txt' in m and 'No such file' in m for m in wanted)
        assert any('ordinary-tool-output' in m and '<returncode>0' in m for m in wanted)
        assert all('<public_candidate_check>' not in m and 'Offline B-prime' not in m for m in wanted)
        assert (run/'candidate.patch').stat().st_size > 0
    if args.only in {'all','research'}:
        fixture = base64.b64encode(args.fixture_patch.read_bytes()).decode()
        command = f'printf %s {shlex.quote(fixture)} | base64 -d | git apply -'
        revert = command.removesuffix(' -') + ' -R -'
        run, captured = case(args,'research',[
            payload("sed -n '470,514p' api/internal/target/kusttarget.go"),
            payload(KUSTOMIZE_EDIT), payload(command), payload('printf read-after-edit'),
            payload(revert), payload(command), payload(SUBMIT)],
            research=True)
        assert load(run/'result.json')['run_status']=='Submitted'
        actions = records(run/'candidate-checks/actions.jsonl')
        assert [r['status'] for r in actions] == ['UNCHANGED','EXECUTED','EXECUTED','UNCHANGED',
                                                 'REUSED_IDENTICAL','REUSED_IDENTICAL','UNCHANGED']
        first, second = actions[1:3]
        assert first['key']!=second['key'] and first['source_sha256']!=second['source_sha256']
        before = load(run/'candidate-checks'/first['receipt']/'execution/RESULT.json')
        after = load(run/'candidate-checks'/second['receipt']/'execution/RESULT.json')
        assert before['binary_sha256']!=after['binary_sha256']
        for i, original, expected_status in ((4,first,'OBSERVED_ASSERTION_FAIL'),(5,second,'OBSERVED_ASSERTION_PASS')):
            reused = actions[i]
            assert reused['key']==original['key'] and reused['receipt']==original['receipt']
            assert reused['observation']==original['observation']
            assert expected_status in captured[i+1]['messages'][-1]['content']
        assert before['status']=='OBSERVED_ASSERTION_FAIL' and after['status']=='OBSERVED_ASSERTION_PASS'
        assert before['assertion_observations'][1]['actual']=='default'
        assert [a['actual'] for a in after['assertion_observations']]==['platform-prod','platform-prod']
        assert any('Offline B-prime' in i['content'] for i in captured[0]['messages'])
        for i, row in ((2,before),(3,after)):
            msg = captured[i]['messages'][-1]['content']
            assert '<public_candidate_check>' in msg and row['source_sha256'] in msg
            assert row['status'] in msg and 'rendered-release-namespace' in msg
            assert 'platform-prod' in msg and 'basis' in msg
            expected = KUSTOMIZE_EDIT if i==2 else command
            assert [m['content'] for m in captured[i]['messages'] if m['role']=='assistant'].count(payload(expected))==1
        caps = records(run/'capacity.jsonl')
        on_wire = records(args.out/'research/received.jsonl')
        assert [(c['body_sha256'],c['wire_bytes']) for c in caps] == [(x['sha256'],x['bytes']) for x in on_wire]
        assert all(not c['rejections'] for c in caps)
    if args.only in {'all','stops'}:
        run, _ = case(args,'timeout',[payload(KUBE_EDIT),
            payload("(sleep 5; printf '\\n# delayed-write-MUST-NOT-HAPPEN\\n' >> kubespawner/spawner.py) & wait")],
            mutation=lambda p:p['tools'].update(shell_seconds=2))
        assert load(run/'result.json')['run_status']=='ToolStop'
        patch = (run/'candidate.patch').read_bytes()
        assert b'common-live engineering fixture' in patch and b'delayed-write-MUST-NOT-HAPPEN' not in patch
        source = Path(load(run/'candidate/workspace.json')['source_root'])
        after_stop = file_sha(source/'kubespawner/spawner.py')
        time.sleep(5)
        assert file_sha(source/'kubespawner/spawner.py')==after_stop

        run, _ = case(args,'unknown_usage',[payload(KUBE_EDIT)],
            mutation=lambda p:None, missing_usage=True, duplicate=True)
        assert load(run/'result.json')['run_status']=='ProviderStop'
        assert load(run/'provider_stop.json')['reason']=='UNKNOWN_USAGE_RESERVATION_RETAINED'
        assert not (run/'tools.jsonl').exists()
        call, = load(run/'money.json')['calls']
        assert call['status']=='USAGE_UNKNOWN' and call['reserved_micro_cny']==call['charged_micro_cny']

        def narrow(profile):
            profile['request_capacity']={'wire_limit_bytes':5000,'context_limit':65536,'fee_limit_micro_cny':300000}

        run, _ = case(args,'oversized_continuation',
            [payload("python3 -c 'print(\"z\" * 6000)'")],mutation=narrow)
        assert load(run/'result.json')['run_status']=='BudgetStop'
        caps = records(run/'capacity.jsonl')
        assert len(caps)==2 and caps[0]['rejections']==[] and caps[-1]['rejections']==['WIRE_BYTE_LIMIT']
        assert caps[-1]['wire_bytes']>caps[-1]['wire_limit_bytes']
        assert load(run/'admission_stop.json')['state']=='not_sent'
        assert len(load(run/'money.json')['calls'])==1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
