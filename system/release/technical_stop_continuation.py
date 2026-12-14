"""Prove a new BASELINE suffix after a closed stop without repeating the retired arm.

The Docker outage, first score, build failure, deadline and explicit-route receipts
have distinct checks. Each original predecessor remains stopped.
No proof grants model requests, a retry, a score or a behavior label.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from baseline_first_batch_continuation import bound, read, verify as verify_first_score
from contractedge.dataset.benchmark import file_sha
from contractedge.execution.live_supervision import require_successful_exit
from contractedge.execution.process_receipt import process_state

KEY = 'technical_stop_continuation'
POLICY = 'technical-stop-continuation-v1'
HEX = re.compile(r'[0-9a-f]{64}')
DROPPED_PROFILE_KEYS = {'round_unit', 'scratch_root'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path, 'Evidence paths must be canonical')
    return path


def pending(unit, old_slot):
    batch = unit/'batch'
    paths = [Path(old_slot[k]) for k in ('live_out','score_out')]
    slot = f"{old_slot['id']}.{old_slot['arm']}"
    paths += [batch/'live-supervision'/slot, batch/'pending-score-bindings'/slot,
              unit/'approvals'/f'{slot}.live.json', unit/'logs'/f'{slot}.live.started.json',
              unit/'logs'/f'{slot}.score.started.json']
    require(not any(p.exists() or p.is_symlink() for p in paths), f'Originally planned arm was already used: {slot}')


def absence(pid):
    require(type(pid) is int and pid > 1 and not Path(f'/proc/{pid}').exists(),
            'Original scoring PID is still present or unverified')


def verify_incident(events, started, ended):
    def event_time(event):
        return datetime.fromtimestamp(int(event['__REALTIME_TIMESTAMP'])/1_000_000, timezone.utc)
    def docker_event(event):
        return event.get('USER_UNIT', event.get('_SYSTEMD_USER_UNIT')) == 'docker.service'
    require(started < ended, 'Invalid scoring time interval')
    kills = [event for event in events if docker_event(event) and
             re.fullmatch(r'docker.service: systemd-oomd killed [1-9][0-9]* process\(es\) in this unit\.',
                          event.get('MESSAGE','')) and started <= event_time(event) <= ended]
    require(len(kills) == 1, 'Missing unique Docker oomd event during the score')
    restores = [event for event in events if docker_event(event) and
                event.get('MESSAGE') == 'Started Docker Application Container Engine (Rootless).' and
                event_time(event) > ended]
    require(restores and bool(kills[0].get('_BOOT_ID')) and
            any(e.get('_BOOT_ID') == kills[0]['_BOOT_ID'] for e in restores),
            'No later daemon restart from the same boot')
    return event_time(kills[0]).isoformat()


def verified_journal(path):
    events=read(path)
    for event in events:
        cursor=event['__CURSOR']
        require(isinstance(cursor,str) and 0<len(cursor)<500,'Missing journal cursor')
        payload=subprocess.check_output(['journalctl','--user','-u','docker.service','--cursor',cursor,
                                          '--no-pager','-o','json','--lines=+1'],text=True,timeout=15)
        actual=json.loads(payload.splitlines()[0])
        require(all(actual.get(key)==v for key,v in event.items()),'Local journal does not corroborate the incident record')
    return events

def checked_paths(paths):
    for path in paths:
        canonical(path)
        require(path.is_file(), f'Missing regular stop evidence: {path.name}')
    return {str(path):file_sha(path) for path in paths}


def validate_accounting(generation, writers, money):
    calls=money['calls']
    require(generation['closed'] is True and generation['run_status'] in ('Submitted','BudgetStop')
            and writers['dispatch_closed'] is True and writers['remaining']==[]
            and writers['status']=='CONFIRMED'
            and len(calls)==generation['model_calls']==generation['transport_entries']
            and len({row['id'] for row in calls})==len(calls)
            and all(row['status']=='SETTLED' and type(row['charged_micro_cny']) is int
                    and 0 <= row['charged_micro_cny'] <= row['reserved_micro_cny'] for row in calls),
            'Generation, writers or settlement is unknown or open')
    return {'calls':len(calls),'charged_micro_cny':sum(row['charged_micro_cny'] for row in calls)}

def replay_tree_read_only(replay):
    # write-tree may update the index cache and object database. Point both
    # writes into a disposable directory while reading the original objects.
    env={key:value for key,value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',GIT_OPTIONAL_LOCKS='0')
    argv=['git','-C',str(replay)]
    git_dir=Path(subprocess.check_output([*argv,'rev-parse','--absolute-git-dir'],
                                       env=env,text=True,timeout=15).strip())
    require(git_dir.resolve(strict=True)==replay/'.git','Replay worktree has unexpected Git storage')
    with TemporaryDirectory(prefix='continuation-replay-proof-') as sandbox:
        work=Path(sandbox)
        index=work/'index'
        objects=work/'objects'
        objects.mkdir()
        shutil.copyfile(git_dir/'index',index)
        env.update(GIT_INDEX_FILE=str(index), GIT_OBJECT_DIRECTORY=str(objects),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(git_dir/'objects'))
        return subprocess.check_output([*argv,'write-tree'],env=env,text=True,timeout=60).strip()

def ensure_no_score_workers(live, score, retired):
    mounted=subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True,timeout=15).splitlines()
    require(not set(retired).intersection(mounted),'Original generation container remains present')
    for container in mounted:
        mounts=json.loads(subprocess.check_output(['docker','inspect','--format','{{json .Mounts}}',container],
                                                    text=True,timeout=15))
        for item in mounts:
            require(not any(Path(item.get('Source','/')).is_relative_to(base) for base in (live,score)),
                    'A Docker container is still attached to the stopped arm')
    commands=subprocess.check_output(['ps','-u',str(os.getuid()),'-o','args='],text=True,timeout=10)
    for line in commands.splitlines():
        if any(mark in line for mark in ('supplemental_score_launch.py','score_case.py','native_file_envelope.py')):
            require(str(score) not in line and str(live) not in line,'A scorer still refers to the stopped arm')


BUILD_POLICY = 'scored-build-stop-v1'


def is_build_stop(cfg):
    return cfg.get('policy') == BUILD_POLICY


def one(value):
    return type(value) is int and value == 1


def build_outcome(raw, record, *, case, patch, adapter, contract):
    """Only a known candidate build result is eligible. Never turn it into a behavior label."""
    require(raw.get('status') == record.get('status') == 'BUILD_FAIL'
            and raw.get('case_id') == case and raw.get('patch_sha256') == record.get('patch_sha256') == patch
            and one(record.get('scorer_invocations')) and one(record.get('exit_code')),
            'Not a single, bound, failed candidate build')
    if contract is not None:
        from contractedge.graph_repair.harness import native_score_result
        verdict = native_score_result.interpret(raw, contract=contract, case_id=case,
                                              patch_sha256=patch, adapter_sha256=adapter)
        require(verdict['exit_code'] == 1 and verdict['reason_code'] == record.get('reason') == 'NATIVE_BUILD_FAIL',
                'Native failure does not match the original receipt')
    else:
        reason = raw.get('reason_code')
        require(raw.get('adapter_sha256') == adapter and record.get('reason') == reason and
                reason in ('CANDIDATE_BRIDGE_BUILD_FAILED', 'CANDIDATE_BUILD_FAILED', 'NATIVE_BUILD_FAIL'),
                'Unknown build reason, adapter or launcher output')
        if reason == 'NATIVE_BUILD_FAIL':
            require(bool(HEX.fullmatch(str(raw.get('native_score_sha256', ''))))
                    and bool(HEX.fullmatch(str(raw.get('native_adapter_sha256', ''))))
                    and type(raw.get('native_exit_code')) is int,
                    'Missing native release result binding')
        else:
            require(raw.get('cells') == [], 'Unexpected partial cells in build result')
    return record['reason']


NULL_POLICY = 'scored-explicit-route-stop-v1'
NULL_DETAIL = "'NoneType' object has no attribute 'get'"
# The old launcher validated the score before handing the nullable slot to
# ordinary_batch.require_predecessor. Do not generalize a Python exception.
NULL_LAUNCHER = '44bba46f3dfbc3a51f0a2bd474c09ad3e6d66cc900f9143e19de8bad5a66c049'


def closed_route_outcome(slot, detail, status, reason, launched, recorded, calls):
    from contractedge.graph_repair.harness.ordinary_batch import SCORE_OUTCOMES
    require(slot == 'R3-KUSTOMIZE-5940.BASELINE' and detail == NULL_DETAIL
            and type(launched) is int and type(recorded) is int and one(calls)
            and (status,reason) in SCORE_OUTCOMES and launched == recorded == (0 if status == 'PASS' else 1),
            'Not a completed independent score at the legacy null-route handoff')
    return status


def explicit_evidence(item, slot, ledger, plan, result, terminal, logs, raw):
    from round_guard import terminal_case
    from contractedge.graph_repair.harness import ordinary_batch
    view = terminal_case(item)
    launchers = [k for k in ledger if Path(k).name == 'run_pair.py']
    profile = canonical(item['profile'])
    require(view is not item and len(launchers) == 1 and ledger[launchers[0]] == NULL_LAUNCHER
            and plan['files'][str(profile)] == file_sha(profile) and not item['score_assets'].get('result_contract')
            and raw['status'] == result['status'] and raw['reason_code'] == result['reason']
            and raw['adapter_sha256'] == item['score_assets']['adapter_sha256'],
            'Different release, profile or native score')
    closed_route_outcome(slot,terminal['slots'][slot]['detail'],result['status'],result['reason'],
                         read(logs/f'{slot}.score.exit.json')['exit_code'],result['exit_code'],result['scorer_invocations'])
    ordinary_batch.require_predecessor(view,file_sha(canonical(plan['resources'])),bind_run=True,fusion=True)
    return view


DEADLINE_POLICY = 'closed-score-deadline-v1'
# This launcher writes the single-use claim before start, then returns 124
# with a null scorer exit on its default 900-second wait expiring.
DEADLINE_LAUNCHER = '338f81c7e3515b6afa7dce9597529c8c70d39ed9184b141ddf4f90ce6942b2dc'


def deadline_outcome(*, events, images, started, ended, active, invoked, status,
                     reason, launcher_exit, scorer_exit):
    """Accept a closed default-deadline attempt, without inferring behavior."""
    require(one(invoked) and status == 'NOT_SCORED' and reason == 'SCORER_TIMEOUT'
            and type(launcher_exit) is int and launcher_exit == 124 and scorer_exit is None
            and ended - started >= 900 * 10**9,
            'Not a single consumed scorer deadline')
    require(len(events) in (11, 12) and
            all(e['Type'] == 'container' and type(e['timeNano']) is int for e in events)
            and all(a['timeNano'] < b['timeNano'] for a,b in zip(events,events[1:])),
            'Ambiguous Docker history at scorer deadline')
    probe, run = events[:5], events[5:]
    require(probe[0]['id'] != run[0]['id']
            and probe[-1]['timeNano'] < started < run[0]['timeNano']
            and run[2]['timeNano'] < ended <= run[3]['timeNano']
            and probe[-2]['exitCode'] == '0' and run[-2]['exitCode'] != '0',
            'Wrong probe, score interval or terminal state')
    for group, kills in ((probe,0),(run,len(run)-5)):
        first = group[0]
        digest = first['image'].rpartition('@')[2]
        require([e['Action'] for e in group] ==
                ['create','attach','start'] + ['kill'] * kills + ['die','destroy']
                and re.fullmatch(r'sha256:[0-9a-f]{64}', digest) and images.get(digest) == digest
                and HEX.fullmatch(first['id']) and first['id'] not in active and first['name']
                and all((e['id'],e['name'],e['image']) == (first['id'],first['name'],first['image'])
                        and (bool(re.fullmatch(r'[0-9]+', str(e['exitCode']))) if e['Action']=='die'
                             else e['exitCode'] is None) for e in group),
                'Incomplete or mismatched runtime closure')
    return 'UNKNOWN'


def empty_deadline_output(output):
    require(canonical(output).is_dir() and not any(output.iterdir()),
            'Scorer left a result or partial output')


def deadline_evidence(cfg, ledger, logs, score, score_plan, result):
    slot = cfg['stopped_slot']
    argv = read(logs/f'{slot}.score.started.json')['argv']
    launcher = canonical(argv[1])
    end = read(logs/f'{slot}.score.exit.json')
    require(len(argv) == 6 and launcher.name == 'supplemental_score_launch.py'
            and ledger[str(launcher)] == DEADLINE_LAUNCHER
            and score_plan.get('score_timeout_seconds',900) == 900
            and score_plan.get('result_contract') is None
            and score_plan['resource_wait_policy'] == 'resource-admission-wait-v1'
            and score_plan['docker_host'] == os.environ.get('DOCKER_HOST')
            and not os.environ.get('DOCKER_CONTEXT')
            and score_plan['launcher_uid_gid'] == [os.getuid(),os.getgid()]
            and set(result) == {'scorer_invocations','exit_code','patch_sha256','status','reason'}
            and end['elapsed_seconds'] >= 900,
            'Mismatch in the original scorer timeout or launcher binding')
    empty_deadline_output(score/'independent-score')
    empty = [canonical(score/name) for name in ('score.stderr','score.stdout','preflight.stderr')]
    require(all(p.is_file() and p.stat().st_size == 0 for p in empty)
            and {p.name for p in score.iterdir()} == {
                'independent-score','preflight.stdout','preflight.stderr','CLAIM.json','RESULT.json',
                'SCORER_STARTED.json','INVOCATION.json','score.stdout','score.stderr'},
            'Unexpected output from the retired scorer')
    trace = canonical(cfg['events_path'])
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    start = (score/'SCORER_STARTED.json').stat().st_mtime_ns
    finish = (score/'RESULT.json').stat().st_mtime_ns
    begin = read(logs/f'{slot}.score.process.json')
    require(events and int(datetime.fromisoformat(begin['utc']).timestamp()*10**9) < events[0]['timeNano']
            and finish <= int(datetime.fromisoformat(end['utc']).timestamp()*10**9) < events[-1]['timeNano']
            and events[-1]['timeNano'] <= trace.stat().st_mtime_ns,
            'Timeout evidence outside the recorded observation interval')
    active = set(subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True,timeout=15).splitlines())
    deadline_outcome(events=events, images=score_plan['images'], started=start, ended=finish,
                     active=active, invoked=result['scorer_invocations'], status=result['status'],
                     reason=result['reason'], launcher_exit=end['exit_code'], scorer_exit=result['exit_code'])
    return [trace,launcher,*empty]


def scored_evidence(root, old, cfg, unit, plan, item, score_plan, approval, invocation, raw, result, delivery):
    """Cross-check the stop against the original authority, assets, score exit and ledger."""
    from round_guard import APPROVAL, CLAIM, verify_approval
    from contractedge.graph_repair.harness import ordinary_batch
    slot = cfg['stopped_slot']
    batch = unit/'batch'
    freeze = batch/'freeze.json'
    logs = unit/'logs'
    idx = old['units'][cfg['original_unit']-1]
    expected = idx['freeze_sha256']
    source = unit/'APPROVAL_SOURCE.txt'
    claim = read(unit/CLAIM)
    lock_path = unit/'EXECUTION_LOCK.json'
    lock = bound(lock_path, claim['lock_sha256'])
    ledger = lock['files']
    approved = verify_approval(root, old, cfg['original_round_sha256'], source.read_text().strip())
    require(old['mode'] == plan['mode'] == 'baseline' and item['arm'] == 'BASELINE'
            and not old.get('delivery_policy') and not plan.get('qualification_only')
            and not score_plan.get('qualification_only') and score_plan['single_use'] is True
            and lock['system_commit'] == old['system_commit']
            and old['implementation_sha256'] == lock['implementation_sha256'] == plan['implementation_sha256']
            and old['dataset'] == plan['dataset']
            and claim['freeze_sha256'] == lock['batch_freeze_sha256'] == expected
            and ledger[str(root/'ROUND.json')] == cfg['original_round_sha256']
            and ledger[str(root/'SELECTION.json')] == old['selection_sha256']
            and ledger[str(root/APPROVAL)] == approved and ledger[str(freeze)] == expected
            and ledger[str(source)] == file_sha(source) and ledger[str(unit/'HISTORY.json')] == file_sha(unit/'HISTORY.json'),
            'Stopped arm was not authorized for its original BASELINE freeze')
    live, score = (Path(item[k]) for k in ('live_out','score_out'))
    terminal = read(logs/'BATCH_TERMINAL.json')
    actual = read(logs/'BATCH_STARTED.json')
    names = plan['order']
    at = names.index(slot)
    explicit = cfg['policy'] == NULL_POLICY
    deadline = cfg['policy'] == DEADLINE_POLICY
    stopped_exit = 124 if deadline else 1
    detail = NULL_DETAIL if explicit else f'{slot} scoring did not return a recognized behavior result (exit {stopped_exit})'
    require(actual['lock_sha256'] == claim['lock_sha256'] and actual['batch_freeze_sha256'] == expected
            and actual['pid'] == claim['owner']['pid'] and actual['order'] == names
            and set(terminal['slots']) == set(names)
            and all(terminal['slots'][s]['status'] == 'COMPLETED' for s in names[:at])
            and all(terminal['slots'][s]['status'] == 'NOT_STARTED' for s in names[at+1:])
            and terminal['slots'][slot]['detail'] == detail
            and not (logs/f'{slot}.completion.json').exists() and not (logs/'BATCH_RESOURCE_PAUSE.json').exists(),
            'The original terminal did not stop solely at the reported score exit')
    live_approval = unit/'approvals'/f'{slot}.live.json'
    live_record = read(live_approval)
    paid = read(live/'paid_claim.json')
    preflight = read(live/'batch_preflight.json')
    resource = canonical(plan['resources'])
    require(paid['run_id'] == live_record['run_id'] == preflight['run_id'] == live.name
            and live_record['case_id'] == preflight['case_id'] == item['id']
            and preflight['status'] == 'PASS'
            and preflight['batch_manifest_sha256'] == plan['files'][str(resource)] == file_sha(resource)
            and paid['authorization_sha256'] == file_sha(live_approval)
            and live_record['status'] == 'AUTHORIZED' and live_record['arm'] == 'BASELINE'
            and live_record['comparison_freeze_sha256'] == expected
            and paid['initial_request_sha256'] == file_sha(canonical(plan['slots'][slot]['body']))
            and not paid.get('qualification_only') and live_record['max_calls'] == 24
            and len(read(live/'money.json')['calls']) <= 24
            and paid['cap_micro_cny'] == live_record['cap_micro_cny'] == 7_200_000,
            'Build stop Live, quota, or profile mismatch')
    assets = item['score_assets']
    contract = assets.get('result_contract')
    extra = []
    if deadline:
        extra = deadline_evidence(cfg,ledger,logs,score,score_plan,result)
    elif explicit:
        item = explicit_evidence(item,slot,ledger,plan,result,terminal,logs,raw)
    else:
        build_outcome(raw, result, case=item['id'], patch=delivery['patch_sha256'],
                      adapter=assets['adapter_sha256'], contract=contract)
    sidecar = logs/f'{slot}.score-approval-receipt.json'
    score_auth = read(sidecar)
    binding = batch/'pending-score-bindings'/slot
    auth_path = binding/'AUTHORIZATION.json'
    receipt = binding/'FREEZE.json'
    require(score_auth['score_freeze'] == str(receipt) and score_auth['authorization'] == str(auth_path)
            and score_auth['batch_freeze_sha256'] == expected and score_auth['slot'] == slot
            and score_auth['score_freeze_sha256'] == approval['freeze_sha256']
            and score_auth['authorization_sha256'] == approval['approval_sha256']
            and score_auth['live_id'] == live.name and score_auth['score_id'] == score.name
            and score_auth['patch_sha256'] == delivery['patch_sha256']
            and score_plan.get('result_contract') == contract
            and score_plan['adapter_sha256'] == assets['adapter_sha256']
            and score_plan['images'] == assets['images']
            and score_plan['patch'] == {'path':str(live/'candidate.patch'), 'sha256':delivery['patch_sha256']}
            and score_plan['source_sha256_with_permissions'] == delivery['final_source_sha256']
            and score_plan['argv'] == invocation['argv']
            and invocation['argv'][-4:] == ['--patch',str(live/'candidate.patch'),'--output',str(score/'independent-score')]
            and invocation['umask'] == '022' and one(invocation['max_calls'])
            and invocation['preflight_sha256'] == file_sha(score/'preflight.stdout')
            and one(read(score/'SCORER_STARTED.json')['scorer_invocations'])
            and read(logs/f'{slot}.score.exit.json')['exit_code'] == (124 if deadline else result['exit_code'])
            and type(read(logs/f'{slot}.score.exit.json')['exit_code']) is int
            and read(logs/f'{slot}.score.process.json')['ppid'] == claim['owner']['pid']
            and read(logs/f'{slot}.score.started.json')['argv'][-4:] == [
                '--freeze',str(receipt),'--authorization',str(auth_path)]
            and all(score_plan['files'].get(k) == v for k,v in assets['files'].items()),
            'Invalid independent score handoff')
    for inputs in (ledger,plan['files'],score_plan['files']):
        require(all(HEX.fullmatch(digest) and file_sha(canonical(k)) == digest for k,digest in inputs.items()),
                'Immutable score stop input drift')
    calls = read(live/'money.json')['calls']
    require(all(row['reserved_micro_cny'] <= 300_000 for row in calls)
            and sum(row['charged_micro_cny'] for row in calls) <= 7_200_000,
            'Stopped arm exceeded its original limits')
    ordinary_batch.require_post_edit_closure(live,item)
    paths = [source,root/APPROVAL,root/'ROUND.json',root/'SELECTION.json',unit/'HISTORY.json',live_approval,
             live/'paid_claim.json',live/'batch_preflight.json',live/'result.json',logs/'BATCH_STARTED.json',
             logs/f'{slot}.score.started.json',sidecar,score/'preflight.stdout']
    exit_paths = [logs/f'{slot}.{stage}.exit.json' for stage in ('preflight','draft','live','score-bind')]
    require(all(read(path)['exit_code'] == 0 for path in exit_paths),'Incomplete earlier stage')
    for path in (live/'public-checks').glob('*/observation.json'):
        require(read(path)['status'] in ('EXECUTION_PASS','EXECUTION_FAILED'),'Public check not closed')
        paths.append(path)
    actions = live/'candidate-checks/actions.jsonl'
    if actions.exists():
        allowed = ordinary_batch.FUSION_PUBLIC_OUTCOMES
        if item.get('shared_public',{}).get('kind') == 'published-build':
            allowed = {'EXECUTION_PASS','EXECUTION_FAILED'}
        for line in actions.read_text().splitlines():
            row = json.loads(line)
            require(row.get('status') == 'UNCHANGED' or row.get('observation',{}).get('status') in allowed,
                    'Unrecognized public action at score stop')
        paths.append(actions)
    return paths + exit_paths + extra



def verify_stop(root, old, cfg):
    """Read original protected outputs, never start a scorer."""
    from round_guard import check_completed, check_prior_unit, slot_identities, unit_batch
    from score_admin import inventory, require_identity, source_tree_sha
    from supplemental_score_launch import authorization_path, validated_approval

    ordinal = cfg['original_unit']
    slot = cfg['stopped_slot']
    require(type(ordinal) is int and 1 <= ordinal <= len(old['units']), 'Invalid stopped unit')
    for prev in old['units'][:ordinal-1]:
        check_prior_unit(unit_batch(root,prev['number']),prev,cfg['original_round_sha256'],
                         qualification=False,completed_only=True)
    before = old['units'][ordinal-1]
    batch = unit_batch(root,ordinal)
    unit, logs = batch.parent, batch.parent/'logs'
    freeze = batch/'freeze.json'
    plan = bound(freeze,before['freeze_sha256'])
    require(slot_identities(plan)==before['slots'] and slot in plan['order'], 'Original unit slot identity changed')
    earlier = plan['order'].index(slot)
    if earlier:
        check_completed(batch,before,round_digest=cfg['original_round_sha256'],prefix=earlier)
    terminal_path = logs/'BATCH_TERMINAL.json'
    terminal = read(terminal_path)
    claim_path = unit/'ROUND_UNIT_CLAIM.json'
    claim = read(claim_path)
    unit_lock = unit/'EXECUTION_LOCK.json'
    lock = bound(unit_lock,claim['lock_sha256'])
    require(terminal['state']=='STOPPED' and terminal['slots'][slot]['status']=='EXCEPTION_STOP'
            and claim['round_sha256']==cfg['original_round_sha256'] and claim['freeze_sha256']==before['freeze_sha256']
            and lock['round_sha256']==cfg['original_round_sha256']
            and lock['order']==plan['order'] and process_state(claim['owner'])=='GONE',
            'Original stop, execution lock or supervisor closure is invalid')
    item = plan['slots'][slot]['slot']
    live, score = (canonical(item[k]) for k in ('live_out','score_out'))
    require(live.parent==batch==score.parent, 'Original score or Live escaped its unit')
    require_successful_exit(live,batch/'live-supervision'/slot,slot=slot,freeze=before['freeze_sha256'])
    generation, writers, money, delivery = (
        read(live/f'{name}.json') for name in ('generation_closed','writer_closure','money','delivery'))
    patch = live/'candidate.patch'
    accounting = validate_accounting(generation,writers,money)
    require(not (live/'provider_stop.json').exists(),'Failed or uncertain provider transport')
    require(delivery['status'] in ('SEALED','EMPTY_PATCH') and read(live/'result.json')['delivery']==delivery
            and delivery['sealed_at_monotonic']>=writers['confirmed_at_monotonic']
            and file_sha(patch)==delivery['patch_sha256'] and patch.stat().st_size==delivery['patch_bytes']
            and delivery['candidate_tree']==delivery['replay_tree'], 'Sealed candidate or patch changed')
    candidate,replay = (canonical(read(live/name/'workspace.json')['source_root']) for name in ('candidate','clean-broken'))
    require(candidate!=replay and all(p.is_relative_to(live) for p in (candidate,replay)), 'Invalid workspace scope')
    require(source_tree_sha(candidate)==source_tree_sha(replay)==delivery['final_source_sha256']
            and replay_tree_read_only(replay)==delivery['candidate_tree'], 'Sealed source or replay changed')
    require_identity(inventory(candidate),inventory(replay),'stopped arm vs clean replay')
    score_plan_path = batch/'pending-score-bindings'/slot/'FREEZE.json'
    score_approval = authorization_path(score_plan_path)
    score_plan, approval = validated_approval(score_plan_path,score_approval)
    scorer = read(score/'SCORER_STARTED.json')
    invocation = read(score/'INVOCATION.json')
    result = read(score/'RESULT.json')
    raw_path = score/'independent-score/score.json'
    deadline = cfg['policy'] == DEADLINE_POLICY
    raw = None if deadline else bound(raw_path,result['score_sha256'])
    require(score_plan['slot']==slot and score_plan['case_id']==item['id']
            and score_plan['run_id']==score.name and score_plan['output']==str(score)
            and score_plan['reference_live_run']==live.name and score_plan['candidate_tree']==delivery['candidate_tree']
            and score_plan['live_freeze_sha256']==before['freeze_sha256']
            and read(score/'CLAIM.json')==approval and invocation['max_calls']==1
            and score_plan['patch_sha256']==invocation['patch_sha256']==result['patch_sha256']==delivery['patch_sha256']
            and scorer['scorer_invocations']==result['scorer_invocations']==1
            and (deadline or (raw['case_id']==item['id'] and raw['patch_sha256']==delivery['patch_sha256'])),
            'Score is not from the sealed candidate and original launcher')
    build = is_build_stop(cfg)
    explicit = cfg['policy'] == NULL_POLICY
    if build or explicit or deadline:
        extra_paths = scored_evidence(root,old,cfg,unit,plan,item,score_plan,approval,invocation,raw,result,delivery)
    else:
        require(cfg.get('policy') == POLICY and raw['adapter_sha256']==score_plan['adapter_sha256']
                and (result['status'],result['reason'],result['exit_code'])==('EXECUTION_FAIL','CANDIDATE_PROCESS_FAILED',1)
                and raw['status']=='EXECUTION_FAIL' and raw['reason_code']=='CANDIDATE_PROCESS_FAILED'
                and not raw['cells'], 'Score is unknown, uncalled, complete, or not an eligible infrastructure stop')
    process = logs/f'{slot}.score.process.json'
    score_exit = logs/f'{slot}.score.exit.json'
    start,end = read(process),read(score_exit)
    absence(scorer['pid'])
    absence(start['pid'])
    ensure_no_score_workers(live,score,writers['removed'])
    require(end['exit_code']==(result['exit_code'] if explicit else 124 if deadline else 1),
            'Missing original scorer exit')
    paths = [freeze,unit_lock,terminal_path,claim_path,patch,live/'generation_closed.json',
             live/'writer_closure.json',live/'money.json',live/'delivery.json',score_plan_path,score_approval,
             score/'CLAIM.json',score/'SCORER_STARTED.json',score/'INVOCATION.json',score/'RESULT.json',
             process,score_exit]
    if not deadline:
        paths.append(raw_path)
    common = {'slot':slot, 'unit':ordinal, 'behavior':'UNKNOWN', 'score_status':result['status'],
              'score_reason':result['reason'], 'score_invocations':1, **accounting,
              'patch_sha256':delivery['patch_sha256'], 'candidate_tree':delivery['candidate_tree']}
    if deadline:
        return {**common, 'state':'CLOSED_SCORE_DEADLINE_STOP', 'evidence':checked_paths(paths+extra_paths)}
    if explicit:
        return {**common, 'state':'CLOSED_EXPLICIT_ROUTE_STOP', 'behavior':result['status'],
                'evidence':checked_paths(paths+extra_paths)}
    if build:
        return {**common, 'state':'CLOSED_CANDIDATE_BUILD_STOP', 'evidence':checked_paths(paths+extra_paths)}
    error = canonical(cfg['docker_error_path'])
    require(error.is_relative_to(raw_path.parent) and error.suffix=='.stderr'
            and 'Cannot connect to the Docker daemon' in error.read_text(errors='replace'),
            'Missing same-scorer Docker transport error')
    journal = canonical(cfg['journal_path'])
    event = verify_incident(verified_journal(journal), datetime.fromisoformat(start['utc']),datetime.fromisoformat(end['utc']))
    return {**common, 'state':'CLOSED_INFRASTRUCTURE_STOP', 'docker_killed_at':event,
            'evidence':checked_paths(paths+[error,journal])}


def suffix(original, index, cfg):
    start = cfg['original_unit']
    selected = []
    seen = False
    for previous, old_unit in zip(original['units'],index['units'],strict=True):
        number = previous['planning_unit']
        slots = [{key: row[key] for key in ('case','arm')} for row in old_unit['slots']]
        require(number==old_unit['number'] and slots==previous['arm_order']
                and [row['case'] for row in slots]==previous['case_order'],'Original selection drift')
        if number < start:
            continue
        if number == start:
            names = [row['slot'] for row in old_unit['slots']]
            require(cfg['stopped_slot'] in names,'Stop not in its claimed unit')
            slots = slots[names.index(cfg['stopped_slot'])+1:]
            seen = True
        if slots:
            selected.append({'planning_unit':len(selected)+1,'original_unit':number,
                             'planning_seed_only':previous['planning_seed_only'],
                             'case_order':[row['case'] for row in slots],'arm_order':slots})
    require(seen and selected,'No never-started suffix')
    return selected


RESOURCE_POLICY = 'technical-stop-first-score-closure-v1'
TIMEOUT_POLICY = 'tool-timeout-first-score-closure-v1'
ENVELOPE_POLICY = 'envelope-map-first-score-closure-v1'


def verify_recovered_score(cfg, witness):
    from recovery_score import gate, launch
    closure_path=canonical(cfg['closure_path'])
    close=bound(closure_path,cfg['closure_sha256'])
    root=closure_path.parent
    freeze=root/'FREEZE.json'
    approval=launch.authorization_path(freeze)
    plan,claim=launch.accepted_freeze(freeze,approval,recovery=True)
    output=canonical(plan['output'])
    receipt=bound(output/'RESULT.json',close['score_result_sha256'])
    raw=bound(output/'independent-score'/'score.json',receipt['score_sha256'])
    owner=read(output/'SCORER_STARTED.json')
    exclusive=read(gate.claim_path(Path(plan['registry']),plan))
    lock=bound(root/'EXECUTION_LOCK.json',close['lock_sha256'])
    require(plan['resource_stop_receipt']==cfg['stop_path']
            and plan['qualification_receipt_sha256']==cfg['stop_sha256']
            and plan['slot']==witness['slot']==cfg['stopped_slot']
            and plan['original_round_sha256']==cfg['original_round_sha256']==close['original_round_sha256']
            and plan['original_score_id']==witness['original_score_id']
            and plan['reference_live_run']==witness['original_live_id']
            and plan['candidate_tree']==witness['candidate_tree']==close['candidate_tree']
            and plan['patch_sha256']==witness['patch_sha256']==close['patch_sha256']==receipt['patch_sha256']==raw['patch_sha256']
            and plan['case_id']==raw['case_id'] and plan['run_id']==close['run_id']==lock['run_id']==output.name
            and read(output/'CLAIM.json')==claim and exclusive=={**claim,'original_score_id':plan['original_score_id'],
                'original_round_sha256':plan['original_round_sha256'],'run_id':plan['run_id']}
            and close['freeze_sha256']==lock['freeze_sha256']==claim['freeze_sha256']
            and close['approval_sha256']==lock['approval_sha256']==claim['approval_sha256']
            and lock['max_model_calls']==lock['max_model_micro_cny']==0
            and close['status']=='CLOSED' and close['score_process_gone'] is True and close['new_containers_after_score']==[]
            and close['scorer_invocations']==receipt['scorer_invocations']==owner['scorer_invocations']==1
            and close['score_status']==receipt['status']==raw['status']
            and launch.PAIR_EXITS.get((receipt['status'],receipt['reason']))==receipt['exit_code']==close['exit_code'],
            'First-score recovery is not a real legal closure')
    return close

def old_context(cfg):
    common={'policy','original_root','original_round_sha256','original_unit','stopped_slot','stop_sha256','stop_path'}
    variants={POLICY:{'docker_error_path','journal_path'}, RESOURCE_POLICY:{'closure_path','closure_sha256'},
              TIMEOUT_POLICY:{'closure_path','closure_sha256'}, ENVELOPE_POLICY:{'closure_path','closure_sha256'},
              BUILD_POLICY:set(),NULL_POLICY:set(),DEADLINE_POLICY:{'events_path'}}
    require(cfg.get('policy') in variants and set(cfg)==common|variants[cfg['policy']],
            'Invalid technical continuation configuration')
    root = canonical(cfg['original_root'])
    index = bound(root/'ROUND.json',cfg['original_round_sha256'])
    selection = bound(root/'SELECTION.json',index['selection_sha256'])
    require(index.get('mode')=='baseline','Continuation v1 requires a serial BASELINE round')
    return root,index,selection


def method_profile(plan, row):
    """Compare method fields while separately authenticating new round paths."""
    resource=canonical(plan['resources'])
    expected=plan['files'][str(resource)]
    profile=read(canonical(row['slot']['profile']))
    fusion=dict(profile['fusion_pair'])
    require(row['inputs']['fusion_pair']==str(resource)
            and file_sha(resource)==fusion.pop('sha256')==expected
            and fusion.get('manifest')==resource.name,'Ordered resource binding changed')
    profile['fusion_pair']=fusion
    return {k:v for k,v in profile.items() if k not in DROPPED_PROFILE_KEYS}

def verify(index, selection, root, *, predecessor):
    cfg = selection.get(KEY)
    if cfg is None: return
    original, prior, picked = old_context(cfg)
    stop = bound(canonical(cfg['stop_path']),cfg['stop_sha256'])
    require(original!=root,'Continuation cannot use itself as predecessor')
    bound_stop=cfg['policy'] in (TIMEOUT_POLICY,ENVELOPE_POLICY)
    recovered=bound_stop or cfg['policy']==RESOURCE_POLICY
    build=is_build_stop(cfg)
    explicit=cfg['policy']==NULL_POLICY
    deadline=cfg['policy']==DEADLINE_POLICY
    if recovered:
        evidence=stop['original_evidence']
        require(stop['original_unit']==cfg['original_unit'] and stop['slot']==cfg['stopped_slot']
                and stop['score_state']['state']=='NEVER_STARTED'
                and selection.get('resource_wait_policy')=='resource-admission-wait-v1',
                'Invalid resource-stopped suffix selection')
        from recovery_score import TOOL_STOP, ENVELOPE_STOP, RESOURCE_STOP
        kind = {TIMEOUT_POLICY:TOOL_STOP, ENVELOPE_POLICY:ENVELOPE_STOP, RESOURCE_POLICY:RESOURCE_STOP}[cfg['policy']]
        if bound_stop:
            require(stop['historical_delivery']==kind and stop['first_score_authorized'] is False
                    and prior.get('resource_wait_policy')==index.get('resource_wait_policy')=='resource-admission-wait-v1',
                    'Different score binding or resource policy')
        else:
            require(stop['historical_delivery']==kind, 'Wrong original resource policy')
        receipt = verify_recovered_score(cfg,stop)
        if cfg['policy'] == ENVELOPE_POLICY:
            require(receipt['score_status'] in ('PASS','SEMANTIC_FAIL'),
                    'Incomplete first score for the extended envelope')
    elif deadline:
        evidence=stop['evidence']
        require(stop['state']=='CLOSED_SCORE_DEADLINE_STOP' and stop['unit']==cfg['original_unit']
                and stop['slot']==cfg['stopped_slot'] and stop['behavior']=='UNKNOWN'
                and one(stop['score_invocations']) and stop['score_status']=='NOT_SCORED'
                and stop['score_reason']=='SCORER_TIMEOUT' and cfg['events_path'] in evidence
                and prior.get('resource_wait_policy')==index.get('resource_wait_policy')=='resource-admission-wait-v1',
                'Inconsistent deadline closure')
    elif explicit:
        evidence=stop['evidence']
        require(stop['state']=='CLOSED_EXPLICIT_ROUTE_STOP' and stop['unit']==cfg['original_unit']
                and stop['slot']==cfg['stopped_slot']=='R3-KUSTOMIZE-5940.BASELINE'
                and stop['behavior']==stop['score_status'] and one(stop['score_invocations'])
                and (stop['behavior'],stop['score_reason']) in {
                    ('PASS','ALL_EXPECTED_CELLS_MATCH'),('SEMANTIC_FAIL','REQUIRED_BEHAVIOR_FAILED')}
                and prior.get('resource_wait_policy')==index.get('resource_wait_policy')=='resource-admission-wait-v1',
                'Inconsistent explicit-only closure')
    else:
        evidence=stop['evidence']
        state = 'CLOSED_CANDIDATE_BUILD_STOP' if build else 'CLOSED_INFRASTRUCTURE_STOP'
        if build:
            require(stop['score_status']=='BUILD_FAIL' and one(stop['score_invocations'])
                    and prior.get('resource_wait_policy')=='resource-admission-wait-v1'
                    and index.get('resource_wait_policy')==prior['resource_wait_policy'],
                    'Missing scored build result or resource admission')
        require(stop['state']==state and stop['slot']==cfg['stopped_slot']
                and stop['unit']==cfg['original_unit'] and stop['behavior']=='UNKNOWN'
                and stop['score_invocations']==1, 'Invalid closed stop receipt')
    require(evidence and all(HEX.fullmatch(v) and file_sha(canonical(k))==v for k,v in evidence.items()),
            'Original stop evidence changed')
    expected = suffix(picked,prior,cfg)
    identity={'mode':'baseline',KEY:cfg,'units':expected}
    if recovered or build or explicit or deadline:
        identity['resource_wait_policy']='resource-admission-wait-v1'
    require(selection==identity and index['mode']=='baseline'
            and all(index[k]==prior[k] for k in ('dataset','implementation_sha256'))
            and len(index['units'])==len(expected),'Continuation configuration changed')
    if predecessor:
        verify(prior,picked,original,predecessor=True)
        verify_first_score(prior,picked)
        from round_guard import baseline_series, require_baseline_predecessors
        require_baseline_predecessors(original,prior,baseline_series(picked,prior['mode']),qualification=False)
        if recovered:
            from recovery_score import unscored_proof
            require(unscored_proof(original,cfg['original_unit'],cfg['original_round_sha256'],
                                   stop['terminal_sha256'],cfg['stopped_slot'],kind)==stop,
                    'Held candidate no longer closes as declared')
        else:
            require(verify_stop(original,prior,cfg)==stop,'Source evidence no longer closes as declared')
    old_ids = {x[field] for unit in prior['units'] for x in unit['slots'] for field in ('live_id','score_id')}
    for want,unit in zip(expected,index['units'],strict=True):
        old_root = original/f"unit-{want['original_unit']:02d}"
        old = bound(old_root/'batch/freeze.json',prior['units'][want['original_unit']-1]['freeze_sha256'])
        new = bound(root/f"unit-{unit['number']:02d}"/'batch/freeze.json',unit['freeze_sha256'])
        if (build or bound_stop or explicit or deadline) and want['original_unit'] != cfg['original_unit']:
            for name in ('EXECUTION_LOCK.json','APPROVAL_SOURCE.txt','HISTORY.json','logs/BATCH_STARTED.json',
                         'logs/BATCH_TERMINAL.json','logs/BATCH_RESOURCE_PAUSE.json'):
                require(not (old_root/name).exists() and not (old_root/name).is_symlink(),
                        'Original successor has already been bound or started')
        if want['original_unit']!=cfg['original_unit']:
            require(not (old_root/'ROUND_UNIT_CLAIM.json').exists() and not (old_root/'ROUND_UNIT_CLAIM.json').is_symlink(),
                    'Original successor unit already claimed')
        require([row['case'] for row in unit['slots']]==want['case_order']
                and new['seed']==old['seed']==want['planning_seed_only'],'Order or seed changed')
        for row in unit['slots']:
            require(not old_ids.intersection({row['live_id'],row['score_id']}),'Reused one-shot identity')
            old_ids.update((row['live_id'],row['score_id']))
            a,b = (x['slots'][row['slot']] for x in (old,new))
            pending(old_root,a['slot'])
            require(all(a['slot'][key]==b['slot'][key] for key in ('case_binding','shared_public','score_assets','phases'))
                    and file_sha(Path(a['body']))==file_sha(Path(b['body'])),
                    'Public/scoring identity, request bytes or stage resources changed')
            if build or bound_stop or explicit or deadline:
                require(a['slot']['score_binding']==b['slot']['score_binding']
                        and old['files'][a['slot']['score_binding']]==new['files'][b['slot']['score_binding']]
                        and old['files'][a['slot']['profile']]==file_sha(canonical(a['slot']['profile']))
                        and new['files'][b['slot']['profile']]==file_sha(canonical(b['slot']['profile']))
                        and a['quote']['sha256']==b['quote']['sha256']==file_sha(canonical(b['body'])),
                        'Original registration, profile or wire identity changed')
            require(method_profile(old,a)==method_profile(new,b),'Method profile changed')
    n = sum(len(unit['slots']) for unit in index['units'])
    require(index['limits']=={'calls_per_arm':24,'reservation_micro_cny':300000,'arm_micro_cny':7200000,
                              'total_calls':24*n,'total_micro_cny':7200000*n,'scores':n},
            'Suffix limits changed')


def validate_series_reference(ref):
    require(isinstance(ref,dict) and set(ref)=={'policy','root','round_sha256'} and ref['policy']==POLICY
            and isinstance(ref['root'],str) and Path(ref['root']).is_absolute()
            and isinstance(ref['round_sha256'],str) and HEX.fullmatch(ref['round_sha256']),
            'Invalid technical predecessor reference')


def closed_series_predecessor(original, digest, ref, *, qualification):
    """Read a complete exact successor without rewriting its strict predecessor."""
    from baseline_first_batch_continuation import KEY as FIRST_SCORE_TAIL
    from round_guard import BaselinePredecessorPending, CLAIM, check_prior_unit, unit_batch

    validate_series_reference(ref)
    require(not qualification,'Formal continuation proof is not a qualification predecessor')
    child = canonical(ref['root'])
    child_index = bound(child/'ROUND.json',ref['round_sha256'])
    selection = bound(child/'SELECTION.json',child_index['selection_sha256'])
    cfg = selection[KEY]
    parent, _, parent_selection = old_context(cfg)
    # The existing first-score bridge covers the original first arm.
    # Otherwise the technical source must be the exact series predecessor.
    origin_parent=parent
    origin_digest=cfg['original_round_sha256']
    visited={str(child)}
    while KEY in parent_selection:
        require(str(origin_parent) not in visited,'Technical predecessor cycle')
        visited.add(str(origin_parent))
        prior_cfg=parent_selection[KEY]
        origin_parent,_,parent_selection=old_context(prior_cfg)
        origin_digest=prior_cfg['original_round_sha256']
    first = parent_selection.get(FIRST_SCORE_TAIL)
    if first is None:
        require(origin_parent==original and origin_digest==digest,
                'Technical suffix is unrelated to this series predecessor')
    else:
        require(Path(first['original_root'])==original and first['original_round_sha256']==digest,
                'First-score tail belongs to another series predecessor')
    verify(child_index,selection,child,predecessor=True)
    accepted = read(parent.parent.parent/'technical-stop-continuation-claims'/f"{cfg['original_round_sha256']}.json")
    require(accepted=={'root':str(child),'round_sha256':ref['round_sha256'],'stop_sha256':cfg['stop_sha256']},
            'Technical suffix lacks its original exclusive claim')
    ids=set()
    for unit in child_index['units']:
        batch=unit_batch(child,unit['number'])
        if not (batch.parent/CLAIM).exists() and not (batch.parent/CLAIM).is_symlink():
            raise BaselinePredecessorPending(f'Baseline batch predecessor 1 is awaiting unit {unit["number"]}')
        check_prior_unit(batch,unit,ref['round_sha256'],qualification=False,completed_only=True)
        ids.update(row[k] for row in unit['slots'] for k in ('live_id','score_id'))
    return child_index['system_commit'],ids

def claim_continuation(cfg, root, digest, unit, write_exact):
    """A second round cannot consume the same stopped predecessor."""
    registry = canonical(cfg['original_root']).parent.parent/'technical-stop-continuation-claims'
    registry.mkdir(mode=0o700,exist_ok=True)
    require(not registry.is_symlink() and registry.stat().st_uid==os.getuid()
            and registry.stat().st_mode & 0o077==0, 'Unsafe continuation claim registry')
    path = registry/f"{cfg['original_round_sha256']}.json"
    expected = {'root':str(root), 'round_sha256':digest, 'stop_sha256':cfg['stop_sha256']}
    if unit==1:
        # Keep this claim on interruption. Only the original child's later
        # units, with their ordinary real predecessors, can use it.
        write_exact(path,expected)
    else:
        require(read(path)==expected,'Another round owns the technical continuation')



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('original-root','out'):
        parser.add_argument('--'+flag,type=Path,required=True)
    for flag in ('journal-path','docker-error-path'):
        parser.add_argument('--'+flag,type=Path)
    scored = parser.add_mutually_exclusive_group()
    scored.add_argument('--scored-explicit-route', action='store_true',
                        help='Check the legacy explicit-only profile after a recorded behavior result')
    scored.add_argument('--scorer-timeout-events', type=Path, dest='events_path',
                        help='Retire an attempted score after verified default deadline and runtime closure')
    scored.add_argument('--scored-build', action='store_true',
                        help='Witness a closed, already scored candidate build failure')
    for flag in ('original-round-sha256','stopped-slot'):
        parser.add_argument('--'+flag,required=True)
    parser.add_argument('--original-unit',type=int,required=True)
    args = parser.parse_args()
    incident=(args.journal_path, args.docker_error_path)
    scored_stop = args.scored_build or args.scored_explicit_route or args.events_path is not None
    if scored_stop and any(incident):
        parser.error('A closed score result cannot use Docker incident evidence')
    if not scored_stop and not all(incident):
        parser.error('Docker incident needs both --journal-path and --docker-error-path')
    from run_pair import write_exact
    policy = (DEADLINE_POLICY if args.events_path else BUILD_POLICY if args.scored_build
              else NULL_POLICY if args.scored_explicit_route else POLICY)
    cfg={'policy':policy,
         **{k:str(canonical(v)) if isinstance(v,Path) else v
            for k,v in vars(args).items() if k not in ('out','scored_build','scored_explicit_route') and v is not None}}
    stop_path=args.out.with_suffix('.stop.json').absolute()
    cfg.update(stop_path=str(stop_path),stop_sha256='')
    root,index,selection = old_context(cfg)
    stop = verify_stop(root,index,cfg)
    picked = {'mode':'baseline',KEY:cfg,'units':suffix(selection,index,cfg)}
    if scored_stop:
        picked['resource_wait_policy']='resource-admission-wait-v1'
    write_exact(stop_path,stop)
    cfg['stop_sha256']=file_sha(stop_path)
    write_exact(args.out,picked)


if __name__=='__main__':
    main()
