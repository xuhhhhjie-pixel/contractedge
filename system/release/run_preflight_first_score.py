"""Prepare or execute one registered score after a fully proved preflight stop."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from live import HERE, SYSTEM, source_id
from contractedge.execution import frozen_scratch
from contractedge.graph_repair.harness import ordinary_batch
from review_preflight_score_recovery import prove

sys.path.insert(0,str(SYSTEM/'scripts'))
import recovery_score_gate as gate
import supplemental_score_launch as launch


def head():
    return subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True,timeout=10).strip()


def prepare(args):
    original = args.original.resolve(strict=True)
    evidence = args.evidence.resolve(strict=True)
    approved = args.user_approval.resolve(strict=True)
    out = args.output.absolute()
    scope = launch.read(gate.SCOPE)[args.slot]
    plan_identity = {'slot':args.slot, 'original_round_sha256':scope['round_sha256'],
        'reference_live_run':scope['original_live_id'], 'qualification_receipt_sha256':launch.digest(evidence),
        **{k:v for k,v in scope.items() if k not in ('round_sha256','original_live_id','qualification_receipt_sha256')}}
    gate.registered(plan_identity)
    if launch.digest(approved) != args.user_approval_sha256 or approved.is_symlink():
        raise ValueError('The operator approval source does not match the asserted user bytes')
    proof = prove(original,scope['round_sha256'],1,scope['original_unit_sha256'],
                  scope['original_execution_lock_sha256'],args.slot,scope['patch_sha256'],
                  scope['candidate_tree'],args.audit_checkout.resolve(strict=True))
    prior = launch.read(evidence)
    if prior != json.loads(json.dumps(proof)):
        raise ValueError('The original independent proof has changed')
    if out.resolve() != out or out.is_relative_to(original) or out.exists():
        raise ValueError('Recovery requires a new canonical private work location')
    gate.private_root(out.parent)
    out.mkdir(mode=0o700)
    for name in ('scores','scratch'):
        (out/name).mkdir(mode=0o700)
    frozen_scratch.bind(out/'scratch')
    batch = original/'unit-01'/'batch'
    stage = batch/'pending-score-bindings'/args.slot/'FREEZE.json'
    old = launch.read(stage)
    slot = launch.read(batch/'freeze.json')['slots'][args.slot]['slot']
    registry = original.parent/'recovery-first-score-claims'
    registry.mkdir(mode=0o700,exist_ok=True)
    gate.private_root(registry)
    path = gate.claim_path(registry,plan_identity)
    if path.exists() or path.is_symlink():
        raise ValueError('This original score identity has already been claimed for recovery')
    current = head()
    if source_id() != proof['implementation_sha256']:
        raise ValueError('Recovery changed the common generation implementation')
    for src,name in ((Path(old['sealed_candidate_source']),'candidate'),
                     (Path(old['baseline_git_objects']).parent.parent,'replay')):
        shutil.copytree(src,out/name,symlinks=True)
    patch = out/'candidate.patch'
    shutil.copy2(old['patch']['path'],patch)
    approved_copy = out/'APPROVAL_SOURCE.txt'
    approved_copy.write_bytes(approved.read_bytes())
    approved_copy.chmod(0o600)
    run_id = proof['proposed_recovery_id']
    score = out/'scores'/run_id
    delivery = out/'DELIVERY_RECEIPT.json'
    argv = old['argv'][:]
    argv[0],argv[-3],argv[-1]=sys.executable,str(patch),str(score/'independent-score')
    available, topology = ordinary_batch.measure(ordinary_batch.system_locations(out/'not-claimed'))
    phases = slot['phases']
    floors = {dev:ordinary_batch.add(value,phases['score_start_margin'].get(dev,ordinary_batch.EMPTY))
              for dev,value in phases['score_required_free'].items()}
    if set(floors) != set(available) or ordinary_batch.shortfalls(floors,available):
        raise ValueError('The original score resource floor cannot be met')
    plan = {**old, **plan_identity, 'status':gate.FREEZE_STATUS, 'implementation_sha256':source_id(),
            'system_commit':current,'run_id':run_id,'original_score_path':old['output'],
            'historical_score_plan_sha256':launch.digest(stage),
            'historical_preflight_receipts':proof['original_score_receipts'],
            'user_approval_source':str(approved_copy),'user_approval_sha256':args.user_approval_sha256,
            'registry':str(registry),'authorization_path':str(out/'AUTHORIZATION.json'),
            'delivery_receipt':str(delivery),'sealed_candidate_source':str(out/'candidate'),
            'baseline_git_objects':str(out/'replay'/'.git'/'objects'),'patch':{'path':str(patch),'sha256':old['patch_sha256']},
            'argv':argv,'output':str(score),'scratch_root':str(out/'scratch'),'frozen_scratch':True,
            'permission_probe':str(HERE/'score_permission_probe.py'),'permission_tools':str(HERE/'score_permission_tools.py'),
            'frozen_topology':topology,'recovery_resources':floors,
            'free_space_minimum_by_path':{value['path']:floors[value['device']]['bytes']
                                         for value in topology.values()}}
    keys=('slot','original_score_id','reference_live_run','original_round_sha256','original_unit_sha256',
          'qualification_receipt_sha256','patch_sha256','system_commit','implementation_sha256')
    launch.write_once(delivery,{**launch.read(Path(old['delivery_receipt'])),
                                'recovery_identity':{key:plan[key] for key in keys}})
    plan['files']={**old['files'],**proof['original_evidence']}
    for file in (stage,approved_copy,evidence,delivery,patch,Path(__file__),gate.SCOPE,Path(gate.__file__),
                 Path(launch.__file__),HERE/'score_permission_probe.py',HERE/'score_permission_tools.py',
                 SYSTEM/'scripts'/'supplemental_score_preflight.py',SYSTEM/'scripts'/'supplemental_baseline.py'):
        plan['files'][str(file)]=launch.digest(file)
    freeze = out/'FREEZE.json'
    launch.verify_resources(plan)
    launch.write_once(freeze,plan)
    gate.verify(plan,freeze)
    print(freeze)


def register(freeze):
    plan=launch.read(freeze)
    if head()!=plan['system_commit'] or source_id()!=plan['implementation_sha256']:
        raise ValueError('Execution checkout differs from the reviewed freeze')
    gate.verify(plan,freeze)
    check=launch.read(freeze.parent/'CHECK'/'CHECK.json')
    if (check['status']!='READY_FOR_EXPLICIT_AUTHORIZATION'
            or check['freeze_sha256']!=launch.digest(freeze) or check['scorer_invocations']!=0):
        raise ValueError('Formal permission check is absent or mismatched')
    approval=launch.authorization_path(freeze)
    launch.write_once(approval,{**launch.approval_binding(plan,launch.digest(freeze)),
                               'source':'sha256:'+plan['user_approval_sha256']})
    launch.validated_approval(freeze,approval,recovery=True)
    launch.write_once(freeze.with_name('EXECUTION_LOCK.json'),{
        'freeze_sha256':launch.digest(freeze),'approval_sha256':launch.digest(approval),
        'check_sha256':launch.digest(freeze.parent/'CHECK'/'CHECK.json'),'system_commit':head(),
        'run_id':plan['run_id'],'max_score_invocations':1,'max_model_calls':0,'max_model_micro_cny':0})


    directory = os.open(freeze.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def execute(freeze, lock_sha):
    plan=launch.read(freeze)
    lock=freeze.with_name('EXECUTION_LOCK.json')
    approval=launch.authorization_path(freeze)
    check=freeze.parent/'CHECK'/'CHECK.json'
    if lock.is_symlink() or launch.digest(lock)!=lock_sha or launch.read(lock)!={
        'freeze_sha256':launch.digest(freeze),'approval_sha256':launch.digest(approval),
        'check_sha256':launch.digest(check),'system_commit':head(),'run_id':plan['run_id'],
        'max_score_invocations':1,'max_model_calls':0,'max_model_micro_cny':0}:
        raise ValueError('Recovery execution lock does not bind the exact approved freeze')
    began = time.monotonic()
    def containers():
        return set(subprocess.check_output(
            ['docker','ps','-aq','--no-trunc'],text=True,timeout=20).splitlines())
    launch.wait_for_score_resources(plan,freeze,'before-recovery-supervision')
    before = containers()
    code = launch.execute(freeze,approval,recovery=True)
    score = Path(plan['output'])
    result = launch.read(score/'RESULT.json')
    process = launch.read(score/'SCORER_STARTED.json') if (score/'SCORER_STARTED.json').is_file() else None
    after = containers()
    patch = Path(plan['patch']['path'])
    terminated = process is not None and not Path(f"/proc/{process['pid']}").exists()
    result_closed = (type(result['scorer_invocations']) is int and result['scorer_invocations']==1
                    and result.get('patch_sha256')==plan['patch_sha256']
                    and launch.digest(patch)==plan['patch_sha256']
                    and launch.PAIR_EXITS.get((result.get('status'),result.get('reason')))==code==result['exit_code'])
    clean = result_closed and terminated and not after.difference(before)
    launch.write_once(freeze.with_name('RECOVERY_CLOSURE.json'),{
        'status':'CLOSED' if clean else 'STOPPED','run_id':plan['run_id'],
        'freeze_sha256':launch.digest(freeze),'approval_sha256':launch.digest(approval),
        'lock_sha256':lock_sha,'score_result_sha256':launch.digest(score/'RESULT.json'),
        'candidate_tree':plan['candidate_tree'],'patch_sha256':plan['patch_sha256'],
        'original_round_sha256':plan['original_round_sha256'],'scorer_invocations':result['scorer_invocations'],
        'score_status':result['status'],'exit_code':code,'score_process_gone':terminated,
        'new_containers_after_score':sorted(after.difference(before)),'elapsed_seconds':time.monotonic()-began})
    return code if clean else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_subparsers(dest='action',required=True)
    make=actions.add_parser('prepare')
    for key in ('original','evidence','user-approval','output','audit-checkout'):
        make.add_argument('--'+key,required=True,type=Path)
    for key in ('slot','user-approval-sha256'):
        make.add_argument('--'+key,required=True)
    actions.add_parser('register').add_argument('freeze',type=Path)
    runner=actions.add_parser('execute')
    runner.add_argument('freeze',type=Path)
    runner.add_argument('--lock-sha256',required=True)
    args=parser.parse_args()
    if args.action=='prepare':
        return prepare(args)
    if args.action=='register':
        return register(args.freeze.resolve(strict=True))
    freeze=args.freeze.resolve(strict=True)
    if launch.read(freeze).get('resource_wait_policy'):
        from host_admission import exclusive_heavy_slot
        with exclusive_heavy_slot():
            return execute(freeze,args.lock_sha256)
    return execute(freeze,args.lock_sha256)


if __name__=='__main__':
    raise SystemExit(main())
