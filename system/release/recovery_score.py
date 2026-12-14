"""Prepare or execute the explicitly registered first recovery scores."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import uuid

from contractedge.dataset.benchmark import editable_policy, execution_contract, public_task
from contractedge.execution import frozen_scratch, live_supervision
from contractedge.graph_repair.harness import common_entry, delivery_isolation, ordinary_batch
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from live import HERE, SYSTEM, source_id
from score_admin import git, inventory, require_identity

sys.path.insert(0,str(SYSTEM/'scripts'))
import recovery_score_gate as gate
import supplemental_score_launch as launch


def closed_original(batch, slot, original, seal_state):
    """Bind terminal generation, settled transport and absent score intent."""
    live = Path(original['live_out'])
    supervision = batch/'live-supervision'/slot
    frozen_sha = launch.digest(batch/'freeze.json')
    state = live_supervision.inspect(live,supervision)
    intent, end = state['intent'], state['exit']
    generation, writers, money = (launch.read(live/name) for name in
                                   ('generation_closed.json','writer_closure.json','money.json'))
    expected_exit = 0 if seal_state=='SEALED_SCORE_BIND_REFUSED' else 2
    if (intent['binding']['slot']!=slot or intent['binding']['freeze_sha256']!=frozen_sha
            or intent['run_path']!=str(live) or end['exit_code']!=expected_exit
            or any(end[k] is not None for k in ('signal','supervisor_received_signal','launch_error'))
            or state['controller_process_state']!='GONE' or state['supervisor_process_state']!='GONE'
            or not generation['closed'] or not writers['dispatch_closed']
            or writers['status']!='CONFIRMED' or writers['remaining']
            or len(money['calls'])!=generation['model_calls'] or not money['calls']
            or any(c['status']!='SETTLED' for c in money['calls']) or (live/'provider_stop.json').exists()
            or any(x['process_state']!='GONE' or not x['collected'] for x in state['observed']['public_launchers'])):
        raise ValueError('Historical writer, supervision or settlement is unconfirmed')
    running = subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True,timeout=20).splitlines()
    if set(running)&set(writers['removed']):
        raise ValueError('A historical writer still exists')
    delivery_isolation._transport(live,money['calls'],False)
    stages = {}
    if expected_exit == 0:
        logs = batch.parent/'logs'
        prefix = slot+'.score-bind'
        failure = logs/(prefix+'.stderr')
        if ('Physical and Git replay differ from the sealed candidate' not in failure.read_text()
                or launch.read(logs/(prefix+'.exit.json'))['exit_code']==0):
            raise ValueError('YTT does not have the archived pre-score refusal')
        stages = {str(p):launch.digest(p) for p in logs.glob(prefix+'.*')}
    gate.no_original_score(batch,slot,Path(original['score_out']),stages)
    return live, supervision, stages


RESOURCE_STOP = 'SEALED_RESOURCE_ADMISSION_REFUSED_ZERO_SCORE'
PRESSURE_REASON = 'Host or Docker ancestor is under memory pressure'


def require_resource_stop(terminal, slot, score):
    if (terminal.get('state')!='STOPPED' or
            terminal.get('slots',{}).get(slot)!={'status':'EXCEPTION_STOP','detail':PRESSURE_REASON}
            or score.exists() or score.is_symlink()):
        raise ValueError('The pre-score resource stop or zero score state cannot be established')


TOOL_STOP = 'SEALED_SHELL_TIMEOUT_BIND_REFUSED_ZERO_SCORE'


ENVELOPE_STOP = 'SEALED_ENVELOPE_FILE_MAP_REFUSED_ZERO_SCORE'
BIND_STOPS = (TOOL_STOP, ENVELOPE_STOP)
# These identify the affected public binding and launch modules, never a score or a candidate.
PRIOR_SCORE_ADMIN_SHA = '1ab57ff416c4421d5be1edeb698875726b7ce3b4fde63e98630546ca83c5fb4a'
PRIOR_SCORE_LAUNCH_SHA = '338f81c7e3515b6afa7dce9597529c8c70d39ed9184b141ddf4f90ce6942b2dc'


def require_envelope_trace(trace, admin, locked):
    """Only accept the original pre-stage failure in a verified release pair."""
    launcher = admin.parents[1]/'scripts'/'supplemental_score_launch.py'
    if (admin.name != 'score_admin.py' or admin.parent.name != 'release'
            or locked.get(str(admin)) != PRIOR_SCORE_ADMIN_SHA
            or locked.get(str(launcher)) != PRIOR_SCORE_LAUNCH_SHA
            or trace != f"""Traceback (most recent call last):
  File "{admin}", line 176, in <module>
    main()
  File "{admin}", line 163, in main
    verify_resources(plan)
  File "{launcher}", line 130, in verify_resources
    score_timeout(freeze)
  File "{launcher}", line 125, in score_timeout
    freeze['files'], freeze['images'])
KeyError: 'files'
"""):
        raise ValueError('Unrecognized asset-map failure or historical binder')


def require_envelope_stop(*, slot, terminal, generation, result, admission, profile, steps):
    from score_time_envelope import CASE
    reason = 'Global model calls budget exhausted: required=25, allowed=24, gap=1'
    counts = (generation.get('model_calls'), generation.get('transport_entries'),
              profile.get('budget', {}).get('calls'), steps)
    if (slot != CASE+'.BASELINE' or terminal.get('state') != 'STOPPED'
            or terminal.get('slots', {}).get(slot) != {
                'status':'EXCEPTION_STOP', 'detail':f'{slot} score-bind exited 1'}
            or generation.get('closed') is not True or generation.get('run_status') != 'BudgetStop'
            or any(type(n) is not int or n != 24 for n in counts)
            or admission.get('state') != 'not_sent' or admission.get('reason') != reason
            or result.get('run_status') != 'BudgetStop' or result.get('detail') != reason):
        raise ValueError('Unverified original call limit or score-bind stop')


def require_envelope_registration(row, binding):
    from score_time_envelope import validate_registration
    timeout = binding.get('score_timeout_seconds')
    assets = row['score_assets']
    if (type(timeout) is not int or timeout <= launch.MAX_SCORE_TIMEOUT_SECONDS
            or type(assets.get('score_timeout_seconds')) is not int
            or timeout != assets['score_timeout_seconds'] or row['id'] != binding['case_id']
            or assets.get('result_contract') != binding.get('result_contract')
            or assets['files'] != binding['files'] or assets['images'] != binding['images']
            or assets['adapter_sha256'] != binding['adapter_sha256']):
        raise ValueError('Extended score envelope disagrees with the original registration')
    validate_registration(row['id'], timeout, binding['adapter_path'], binding['adapter_sha256'],
                          binding['files'], binding['images'])


def require_tool_timeout(*,slot,terminal,generation,result,last,steps,seconds):
    """Exclude infrastructure, arbitrary ToolStop and provider failures."""
    if (terminal.get('state')!='STOPPED' or terminal.get('slots',{}).get(slot)!={
            'status':'EXCEPTION_STOP','detail':f'{slot} score-bind exited 1'}
            or generation.get('run_status')!='ToolStop' or result.get('run_status')!='ToolStop'
            or result.get('detail')!='Tool timed out and further dispatch was closed'
            or generation.get('closed') is not True
            or any(type(v) is not int or v<=0 for v in (steps,seconds,generation.get('model_calls'),
                    generation.get('transport_entries'),last.get('sequence')))
            or not 0<generation['model_calls']==generation['transport_entries']<=24
            or not steps==last['sequence']<=generation['model_calls']
            or last.get('status')!='TOOL_TIMEOUT'
            or not 0<last['start_monotonic']<last['deadline_monotonic']<=last['end_monotonic']<=generation['closed_at_monotonic']
            or last['deadline_monotonic']-last['start_monotonic']!=seconds):
        raise ValueError('Not a closed ordinary shell timeout at score binding')


def timeout_bind_files(logs,slot):
    observed=set(logs.glob(slot+'.score*'))
    expected={logs/(slot+'.score-bind.'+k) for k in ('exit.json','process.json','started.json','stderr','stdout')}
    if observed!=expected or any(p.is_symlink() or not p.is_file() for p in expected):
        raise ValueError('Expected only the five original score-binding receipts')
    return {str(p):launch.digest(p) for p in sorted(expected)}


def bind_evidence(root,index,batch,logs,slot,frozen,number,round_sha,kind):
    from technical_stop_continuation import canonical,checked_paths,pending,absence
    from round_guard import check_completed,check_prior_unit,unit_batch
    from host_admission import WAIT_POLICY
    old=frozen['slots'][slot]['slot']
    live,score=(canonical(old['live_out']),Path(old['score_out']))
    if (index.get('resource_wait_policy')!=WAIT_POLICY or old['arm']!='BASELINE'
            or old['id']+'.BASELINE'!=slot or live.parent!=batch or score.parent!=batch
            or frozen.get('delivery_policy') or 'bridge_pair' in old):
        raise ValueError('Not an ordinary frozen resource-admitted BASELINE')
    prefix=frozen['order'].index(slot)
    for prev in index['units'][:number-1]:
        check_prior_unit(unit_batch(root,prev['number']),prev,round_sha,qualification=False,completed_only=True)
    if prefix:
        check_completed(batch,index['units'][number-1],round_digest=round_sha,prefix=prefix)
    terminal=launch.read(logs/'BATCH_TERMINAL.json')
    if set(terminal['slots'])!=set(frozen['order']):
        raise ValueError('Original terminal slots changed')
    for name in frozen['order'][prefix+1:]:
        pending(batch.parent,frozen['slots'][name]['slot'])
        if terminal['slots'][name]['status']!='NOT_STARTED':
            raise ValueError('Original successor was started')
    records=timeout_bind_files(logs,slot)
    gate.no_original_score(batch,slot,score,records)
    failure=logs/(slot+'.score-bind.stderr')
    argv=launch.read(logs/(slot+'.score-bind.started.json'))['argv']
    proc=launch.read(logs/(slot+'.score-bind.process.json'))
    absence(proc['pid'])
    previous=launch.read(batch.parent/'EXECUTION_LOCK.json')
    unit_sha=index['units'][number-1]['freeze_sha256']
    if kind == ENVELOPE_STOP:
        require_envelope_trace(failure.read_bytes().decode(), canonical(argv[1]), previous['files'])
        if (frozen['files'].get(argv[1]) != PRIOR_SCORE_ADMIN_SHA or argv[0] != sys.executable
                or frozen['files'].get(old['score_binding']) != launch.digest(canonical(old['score_binding']))):
            raise ValueError('Historical extended binding identity changed')
        require_envelope_registration(old, launch.read(Path(old['score_binding'])))
    elif kind != TOOL_STOP or not failure.read_text().rstrip().endswith(
            'ValueError: Generation, writers or accounting not closed'):
        raise ValueError('Not the historical shell timeout rejection')
    if (launch.read(logs/(slot+'.score-bind.exit.json'))['exit_code']!=1
            or (logs/(slot+'.score-bind.stdout')).stat().st_size
            or proc['ppid']!=launch.read(logs/'BATCH_STARTED.json')['pid']
            or argv[2:]!=['--batch',str(batch),'--freeze',unit_sha,'--slot',slot]
            or Path(argv[1]).name!='score_admin.py' or argv[1] not in previous['files']
            or previous['files'][str(root/'ROUND.json')]!=round_sha
            or previous['files'][str(root/'SELECTION.json')]!=index['selection_sha256']
            or previous['files'][str(batch.parent/'HISTORY.json')]!=launch.digest(batch.parent/'HISTORY.json')
            or (logs/(slot+'.completion.json')).exists() or (logs/'BATCH_RESOURCE_PAUSE.json').exists()):
        raise ValueError('Not an unscored score-binding rejection')
    for manifest in (previous['files'],frozen['files']):
        if any(launch.digest(canonical(k))!=v for k,v in manifest.items()):
            raise ValueError('Historical lock or input changed')
    gen=launch.read(live/'generation_closed.json')
    writer=launch.read(live/'writer_closure.json')
    delivery=launch.read(live/'delivery.json')
    tools=live/'tools.jsonl'
    events=[json.loads(line) for line in tools.read_bytes().splitlines()]
    profile=canonical(old['profile'])
    if (not events or [t['sequence'] for t in events]!=list(range(1,len(events)+1))
            or any(t.get('status')=='TOOL_TIMEOUT' for t in events[:-1])
            or delivery['selection']!='CURRENT_AFTER_WRITER_CLOSURE'
            or delivery['sealed_at_monotonic']<writer['confirmed_at_monotonic']
            or writer['confirmed_at_monotonic']<gen['closed_at_monotonic']
            or launch.read(live/'identity.json')['profile_sha256']!=launch.digest(profile)
            or not isinstance(events[-1].get('command'),str)
            or not events[-1]['command'].strip()
            or (kind==TOOL_STOP and events[-1]['command'].strip().startswith('ce-public'))):
        raise ValueError('Unproven terminal action or writer seal')
    paths=[tools,profile,root/'SELECTION.json',batch.parent/'HISTORY.json',live/'identity.json',
           live/'batch_preflight.json',*[Path(k) for k in records]]
    if kind == ENVELOPE_STOP:
        admission = canonical(live/'admission_stop.json')
        approval = batch.parent/'approvals'/f'{slot}.score.json'
        if (approval.exists() or approval.is_symlink() or events[-1].get('status')=='TOOL_TIMEOUT'
                or delivery.get('status') != 'EMPTY_PATCH'):
            raise ValueError('Unexpected scoring authority or candidate state')
        require_envelope_stop(slot=slot, terminal=terminal, generation=gen, result=launch.read(live/'result.json'),
                              admission=launch.read(admission), profile=launch.read(profile), steps=len(events))
        paths.extend([admission, Path(argv[1]), Path(argv[1]).parents[1]/'scripts'/'supplemental_score_launch.py'])
    else:
        require_tool_timeout(slot=slot,terminal=terminal,generation=gen,result=launch.read(live/'result.json'),
                             last=events[-1],steps=len(events),seconds=launch.read(profile)['tools']['shell_seconds'])
    for stage in ('preflight','draft','live'):
        finish=logs/(slot+'.'+stage+'.exit.json')
        if launch.read(finish)['exit_code']!=0:
            raise ValueError('Original live stages did not close')
        paths.append(finish)
    for path in (live/'public-checks').glob('*/observation.json'):
        if launch.read(path)['status'] not in ('EXECUTION_PASS','EXECUTION_FAILED'):
            raise ValueError('Unresolved public tool')
        paths.append(path)
    ordinary_batch.require_post_edit_closure(live,old)
    checked_paths(paths)
    return paths


def resource_proof(original_round, unit_number, round_sha, terminal_sha, slot):
    return unscored_proof(original_round,unit_number,round_sha,terminal_sha,slot,RESOURCE_STOP)


def unscored_proof(original_round, unit_number, round_sha, terminal_sha, slot, kind):
    from review_preflight_score_recovery import verify_live, verify_plan_and_stage
    from technical_stop_continuation import canonical, ensure_no_score_workers

    root=canonical(original_round)
    index=launch.read(root/'ROUND.json')
    if type(unit_number) is not int or not 1<=unit_number<=len(index['units']):
        raise ValueError('Invalid original resource-stop unit')
    unit=root/f'unit-{unit_number:02d}'
    lock=unit/'EXECUTION_LOCK.json'
    term=unit/'logs/BATCH_TERMINAL.json'
    unit_sha=index['units'][unit_number-1]['freeze_sha256']
    _,frozen,batch,_,evidence=verify_plan_and_stage(
        root,round_sha,unit_number,slot,unit_sha,launch.digest(lock))
    if launch.digest(term)!=terminal_sha:
        raise ValueError('Original resource stop receipt changed')
    old=frozen['slots'][slot]['slot']
    live,score=(Path(old[k]) for k in ('live_out','score_out'))
    if kind in BIND_STOPS:
        evidence.extend(bind_evidence(root,index,batch,batch.parent/'logs',slot,frozen,unit_number,round_sha,kind))
    elif kind==RESOURCE_STOP:
        require_resource_stop(launch.read(term),slot,score)
        gate.no_original_score(batch,slot,score,{})
    else:
        raise ValueError('Unknown first-score policy')
    existing=gate.claim_path(root.parent/'recovery-first-score-claims',{'original_score_id':score.name})
    ensure_no_score_workers(live,score,launch.read(live/'writer_closure.json')['removed'])
    delivery=launch.read(live/'delivery.json')
    binding=launch.read(Path(old['score_binding']))
    ordinary_batch.verify_scoring_assets([old])
    if (binding['case_id']!=old['id'] or binding['broken']['sha256']!=old['case_binding']['source_sha256']
            or binding['files']!=old['score_assets']['files'] or binding['images']!=old['score_assets']['images']
            or binding['adapter_sha256']!=old['score_assets']['adapter_sha256']
            or binding['baseline_tree']!=delivery['baseline_tree']):
        raise ValueError('Original scorer, assets or Broken differs')
    candidate,replay=(canonical(launch.read(live/name/'workspace.json')['source_root'])
                      for name in ('candidate','clean-broken'))
    anchor={'patch':{'path':str(live/'candidate.patch')},
            'patch_sha256':delivery['patch_sha256'],'baseline_tree':binding['baseline_tree'],
            'candidate_tree':delivery['candidate_tree'],'sealed_candidate_source':str(candidate),
            'baseline_git_objects':str(replay/'.git/objects'),
            'source_sha256_with_permissions':delivery['final_source_sha256']}
    accounting,live_files=verify_live(batch,slot,unit_sha,old,anchor,allow_empty=kind in BIND_STOPS)
    return {'scope':'OFFLINE_ENGINEERING_QUALIFICATION_ONLY','status':'RECOVERED_UNSCORED',
            'first_score_authorized':False,'score_state':{'state':'NEVER_STARTED','score_directory':str(score)},
            'historical_delivery':kind,'slot':slot,'round_sha256':round_sha,
            'original_unit_sha256':unit_sha,'original_unit':unit_number,'original_score_id':score.name,
            'original_live_id':live.name,'terminal_sha256':terminal_sha,'registry_key':existing.name,
            'original_patch_bytes':delivery['patch_bytes'],'changed_paths':delivery['paths'],
            'baseline_tree':anchor['baseline_tree'],'candidate_tree':anchor['candidate_tree'],
            'patch_sha256':anchor['patch_sha256'],'source_sha256_with_permissions':anchor['source_sha256_with_permissions'],
            'historical_accounting':accounting,'implementation_sha256':index['implementation_sha256'],
            'original_evidence':{str(path):launch.digest(path) for path in
               (*evidence,*live_files,Path(old['score_binding']),live/'candidate/workspace.json',
                live/'clean-broken/workspace.json')}}


def verified_copy(qa, receipt, live, output, row):
    evidence = receipt.parent
    resource=qa['historical_delivery'] in (RESOURCE_STOP,*BIND_STOPS)
    patch_name = 'candidate.patch' if resource or qa['historical_delivery']=='SEALED_SCORE_BIND_REFUSED' else 'candidate.pending.patch'
    original_patch = live/patch_name
    qualified_patch = original_patch if resource else evidence/'candidate.patch'
    if (original_patch.stat().st_size!=qa['original_patch_bytes']
            or launch.digest(original_patch)!=qa['patch_sha256'] or launch.digest(qualified_patch)!=qa['patch_sha256']):
        raise ValueError('Original or recovered patch drifted')
    archived = launch.read(live/'result.json')['delivery']
    if patch_name == 'candidate.patch':
        if (archived!=launch.read(live/'delivery.json') or archived['candidate_tree']!=qa['candidate_tree']
                or archived['patch_sha256']!=qa['patch_sha256']):
            raise ValueError('Original sealed delivery differs')
        if not resource:
            common_entry.verify_quarantined_scratch(evidence,
                {'file':Path(qa['artifacts']['receipt']).name,'sha256':qa['artifacts']['sha256']})
    else:
        if ((live/'delivery.json').exists() or archived['status']!='UNCONFIRMED'
                or launch.read(live/'cleanup.json')['tree']!=qa['candidate_tree']):
            raise ValueError('Original pending delivery differs')
        classified=launch.read(Path(qa['artifacts']['receipt']))
        for rel,item in classified['files'].items():
            p = Path(qa['artifacts']['retained'])/rel
            if (p.is_symlink() or not p.is_file() or stat.S_IMODE(p.stat().st_mode)!=item['mode']
                    or launch.digest(p)!=qa['cache_compiler']['sha256'][rel] or launch.digest(p)!=item['sha256']):
                raise ValueError('Archived compiler artifact differs')
    provenance=live if resource else evidence
    candidate=(Path(launch.read(live/'candidate/workspace.json')['source_root']) if resource
               else evidence/'candidate-copy')
    replay=Path(launch.read(provenance/'clean-broken/workspace.json')['source_root'])
    if not all(p.resolve(strict=True).is_relative_to(provenance) for p in (candidate,replay)):
        raise ValueError('Qualified replay must be local to the original evidence')
    require_identity(inventory(candidate),inventory(replay),'qualified recovery vs replay')
    for original,dest in ((candidate,output/'candidate'),(replay,output/'replay')):
        if source_tree_sha(original)!=qa['source_sha256_with_permissions']:
            raise ValueError('Qualified recovery physical tree drifted')
        shutil.copytree(original,dest,symlinks=True)
        require_identity(inventory(original),inventory(dest),'formal recovery copy')
        if (source_tree_sha(dest)!=qa['source_sha256_with_permissions']
                or git(dest,'rev-parse','HEAD^{tree}')!=qa['baseline_tree']):
            raise ValueError('Recovery copy changed permissions or Broken tree')
    if git(output/'replay','write-tree')!=qa['candidate_tree']:
        raise ValueError('Recovery replay Git index differs')
    argv=row['argv']
    public,tools=(Path(argv[argv.index(key)+1]) for key in ('--public','--tools'))
    _,directory,task,manifest=public_task(public,row['slot']['id'])
    if manifest['source_sha256']!=row['slot']['case_binding']['source_sha256']:
        raise ValueError('Published Broken identity differs')
    policy=editable_policy(task,execution_contract(directory,task,manifest))
    verified=common_entry.validate_patch(original_patch.read_bytes(),tools,policy)
    if list(verified.changed_paths)!=qa['changed_paths'] or verified.sha256!=qa['patch_sha256']:
        raise ValueError('Recovery patch altered or outside the original edit scope')
    shutil.copy2(original_patch,output/'candidate.patch')
    return original_patch


def prepare(receipt, output, user_source=None, user_sha=None):
    receipt=receipt.resolve(strict=True)
    qa=launch.read(receipt)
    if (qa['scope']!='OFFLINE_ENGINEERING_QUALIFICATION_ONLY' or qa['status']!='RECOVERED_UNSCORED'
            or qa['first_score_authorized'] is not False or qa['score_state']['state']!='NEVER_STARTED'):
        raise ValueError('Recovery qualification differs')
    historical=Path(qa['score_state']['score_directory'])
    batch=historical.parent
    original_round=batch.parent.parent/'ROUND.json'
    unit=batch/'freeze.json'
    row=launch.read(unit)['slots'][qa['slot']]
    original=row['slot']
    source=source_id()
    head=subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True).strip()
    run_id='recovery-'+uuid.uuid4().hex+'-'+qa['slot']
    slot=qa['slot']
    plan={**{key:qa[key] for key in ('slot','original_unit_sha256','original_score_id','baseline_tree',
          'candidate_tree','patch_sha256','source_sha256_with_permissions','changed_paths','historical_delivery',
          'original_patch_bytes')},
          'original_round_sha256':qa['round_sha256'],'reference_live_run':qa['original_live_id'],
          'qualification_receipt_sha256':launch.digest(receipt),'original_score_path':str(historical),
          'system_commit':head,'implementation_sha256':source, 'run_id':run_id,
          'case_id':original['id'],'status':gate.FREEZE_STATUS,'single_use':True}
    resource=qa['historical_delivery'] in (RESOURCE_STOP,*BIND_STOPS)
    if resource:
        from host_admission import WAIT_POLICY
        if (user_source is None or user_source.is_symlink() or launch.digest(user_source)!=user_sha
                or not user_source.read_text().strip()
                or qa['implementation_sha256']!=source
                or qa!=unscored_proof(original_round.parent,qa['original_unit'],qa['round_sha256'],
                                       qa['terminal_sha256'],slot,qa['historical_delivery'])):
            raise ValueError('Resource recovery scope, original proof or approval source differs')
        plan.update(resource_wait_policy=WAIT_POLICY,resource_stop_receipt=str(receipt),
                    user_approval_sha256=user_sha,user_approval_source=str(output/'APPROVAL_SOURCE.txt'))
    else:
        gate.registered(plan)
    if (launch.digest(original_round)!=plan['original_round_sha256'] or launch.digest(unit)!=plan['original_unit_sha256']
            or not any(u['freeze_sha256']==plan['original_unit_sha256'] and
                any(a['slot']==slot and a['live_id']==plan['reference_live_run'] and a['score_id']==historical.name
                    for a in u['slots']) for u in launch.read(original_round)['units'])):
        raise ValueError('Historical round and unit mapping differ')
    if resource:
        live=Path(original['live_out'])
        supervision=batch/'live-supervision'/slot
        stages=(timeout_bind_files(batch.parent/'logs',slot) if qa['historical_delivery'] in BIND_STOPS else {})
    else:
        live,supervision,stages=closed_original(batch,slot,original,qa['historical_delivery'])
    binding_path=Path(original['score_binding'])
    binding=launch.read(binding_path)
    if (binding['case_id']!=original['id'] or binding['baseline_tree']!=qa['baseline_tree']
            or binding['broken']['sha256']!=original['case_binding']['source_sha256']
            or binding['files']!=original['score_assets']['files']
            or binding['images']!=original['score_assets']['images']
            or binding['adapter_sha256']!=original['score_assets']['adapter_sha256']):
        raise ValueError('Original official scorer binding differs')
    ordinary_batch.verify_scoring_assets([original])

    if output.resolve()!=output or output.is_relative_to(original_round.parent):
        raise ValueError('Recovery must be placed outside historical run data')
    gate.private_root(output.parent)
    registry=original_round.parent.parent/'recovery-first-score-claims'
    registry.mkdir(mode=0o700,exist_ok=True)
    gate.private_root(registry)
    claim=gate.claim_path(registry,plan)
    if claim.exists() or claim.is_symlink():
        raise FileExistsError('Original arm has a recovery score claim')
    output.mkdir(mode=0o700)
    (output/'scores').mkdir(mode=0o700)
    if resource:
        shutil.copyfile(user_source,output/'APPROVAL_SOURCE.txt')
        (output/'APPROVAL_SOURCE.txt').chmod(0o600)
    scratch=output/'scratch'
    scratch.mkdir(mode=0o700)
    frozen_scratch.bind(scratch)
    available,topology=ordinary_batch.measure(ordinary_batch.system_locations(output/'not-claimed'))
    phases=original['phases']
    floors={dev:ordinary_batch.add(need,phases['score_start_margin'].get(dev,ordinary_batch.EMPTY))
            for dev,need in phases['score_required_free'].items()}
    if set(floors)!=set(available) or ordinary_batch.shortfalls(floors,available):
        raise ValueError('Recovery cannot meet the original score resource floor')
    original_patch=verified_copy(qa,receipt,live,output,row)
    score=output/'scores'/run_id
    patch=output/'candidate.patch'
    argv=binding['argv_template'][:]
    if len(argv)!=10 or argv[5]!=original['id'] or argv[-4::2]!=['--patch','--output']:
        raise ValueError('Unexpected frozen scorer invocation')
    argv[0],argv[-3],argv[-1]=sys.executable,str(patch),str(score/'independent-score')
    runtime=binding['runtime']
    delivery=output/'DELIVERY_RECEIPT.json'
    identity={key:plan[key] for key in ('slot','original_score_id','reference_live_run','original_round_sha256',
              'original_unit_sha256','qualification_receipt_sha256','patch_sha256','system_commit','implementation_sha256')}
    launch.write_once(delivery,{'status':'RECOVERY_DELIVERY_VERIFIED','eligible_for_scoring':True,
        'recovery_identity':identity,'source_sha256':[qa['source_sha256_with_permissions']]*2,
        'replay_index_tree':qa['candidate_tree'],'original_score_state':'NEVER_STARTED',
        'delivery':{key:qa[key] for key in ('baseline_tree','candidate_tree','patch_sha256')}})
    files=binding['files'].copy()
    extra=((output/'APPROVAL_SOURCE.txt',HERE/'host_admission.py',*map(Path,qa['original_evidence']))
           if resource else (Path(qa['artifacts']['receipt']),))
    for path in (receipt,*extra,unit,original_round,binding_path,original_patch,patch,delivery,
                 live/'result.json',live/'money.json',live/'writer_closure.json',live/'generation_closed.json',
                 *(supervision/name for name in ('supervisor-started.json','controller-started.json','controller-exit.json')),
                 *map(Path,stages),gate.SCOPE,Path(__file__),Path(gate.__file__),Path(launch.__file__),
                 HERE/'VERSION.json',HERE/'score_permission_probe.py',HERE/'score_permission_tools.py',
                 SYSTEM/'scripts/supplemental_score_preflight.py',SYSTEM/'scripts/supplemental_baseline.py'):
        files[str(path)]=launch.digest(path)
    plan.update(registry=str(registry), original_bind_rejection=stages, files=files,
                authorization_path=str(output/'AUTHORIZATION.json'),delivery_receipt=str(delivery),
                sealed_candidate_source=str(output/'candidate'),baseline_git_objects=str(output/'replay/.git/objects'),
                patch={'path':str(patch),'sha256':qa['patch_sha256']}, argv=argv, output=str(score),
                docker_host=os.environ['DOCKER_HOST'], launcher_uid_gid=runtime['non_root_uid_gid'],
                scratch_root=str(scratch),frozen_scratch=True,resources=runtime['runtime_resources'],
                source_mount_mode=runtime['source_mount_mode'],adapter_path=binding['adapter_path'],
                adapter_sha256=binding['adapter_sha256'],images=binding['images'],broken=binding['broken'],
                broken_source_sha256_with_permissions=binding['broken_source_sha256_with_permissions'],
                permission_probe=str(HERE/'score_permission_probe.py'),permission_tools=str(HERE/'score_permission_tools.py'),
                free_space_minimum_by_path={v['path']:floors[v['device']]['bytes'] for v in topology.values()},
                frozen_topology=topology,recovery_resources=floors)
    if qa['historical_delivery'] in BIND_STOPS:
        if qa['historical_delivery'] == ENVELOPE_STOP:
            helper = HERE/'score_time_envelope.py'
            files[str(helper)] = launch.digest(helper)
        for path in (HERE/'review_preflight_score_recovery.py',HERE/'run_preflight_first_score.py',
                     HERE/'technical_stop_continuation.py'):
            files[str(path)]=launch.digest(path)
        if not qa['changed_paths']:
            sample=binding['sample']
            c,r=(output/k/sample for k in ('candidate','replay'))
            if (not c.resolve(strict=True).is_relative_to(output/'candidate')
                    or not r.resolve(strict=True).is_relative_to(output/'replay')
                    or launch.digest(c)!=launch.digest(r)):
                raise ValueError('Empty sealed delivery changed its registered read sample')
            plan['empty_patch_read_sample']={'path':sample,'sha256':launch.digest(c)}
    if 'result_contract' in binding:
        plan['result_contract']=binding['result_contract']
    if 'score_timeout_seconds' in binding:
        plan['score_timeout_seconds']=binding['score_timeout_seconds']
    freeze=output/'FREEZE.json'
    launch.verify_resources(plan)
    launch.write_once(freeze,plan)
    return freeze


def check(freeze, evidence):
    plan=launch.read(freeze)
    frozen_scratch.bind(plan['scratch_root'])
    gate.verify(plan,freeze)
    if not all(launch.digest(Path(k))==v for k,v in plan['files'].items()):
        raise ValueError('A frozen recovery file changed')
    launch.verify_resources(plan)
    evidence.mkdir(mode=0o700)
    launch.recovery_permission_check(plan,freeze,evidence)
    gate.verify(plan,freeze)
    launch.write_once(evidence/'CHECK.json',{'status':'READY_FOR_EXPLICIT_AUTHORIZATION',
        'freeze_sha256':launch.digest(freeze),'run_id':plan['run_id'],'patch_sha256':plan['patch_sha256'],
        'formal_claims':0,'scorer_invocations':0})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    for command,fields in (('prepare',('receipt','output')),('check',('freeze','evidence')),
                           ('execute',('freeze','authorization'))):
        child=commands.add_parser(command)
        for field in fields:
            child.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    if args.command=='prepare':
        print(prepare(args.receipt,args.output))
    else:
        freeze=args.freeze.resolve(strict=True)
        if args.command=='check':
            check(freeze,args.evidence)
        else:
            if source_id()!=launch.read(freeze)['implementation_sha256']:
                raise ValueError('Recovery runtime implementation differs')
            return launch.execute(freeze,args.authorization,recovery=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
