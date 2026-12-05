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


def verified_copy(qa, receipt, live, output, row):
    evidence = receipt.parent
    patch_name = 'candidate.patch' if qa['historical_delivery']=='SEALED_SCORE_BIND_REFUSED' else 'candidate.pending.patch'
    original_patch = live/patch_name
    qualified_patch = evidence/'candidate.patch'
    if (original_patch.stat().st_size!=qa['original_patch_bytes']
            or launch.digest(original_patch)!=qa['patch_sha256'] or launch.digest(qualified_patch)!=qa['patch_sha256']):
        raise ValueError('Original or recovered patch drifted')
    archived = launch.read(live/'result.json')['delivery']
    if patch_name == 'candidate.patch':
        if (archived!=launch.read(live/'delivery.json') or archived['candidate_tree']!=qa['candidate_tree']
                or archived['patch_sha256']!=qa['patch_sha256']):
            raise ValueError('Original sealed delivery differs')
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
    candidate=evidence/'candidate-copy'
    replay=Path(launch.read(evidence/'clean-broken/workspace.json')['source_root'])
    if not replay.resolve(strict=True).is_relative_to(evidence):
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


def prepare(receipt, output):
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
    gate.registered(plan)
    if (launch.digest(original_round)!=plan['original_round_sha256'] or launch.digest(unit)!=plan['original_unit_sha256']
            or not any(u['freeze_sha256']==plan['original_unit_sha256'] and
                any(a['slot']==slot and a['live_id']==plan['reference_live_run'] and a['score_id']==historical.name
                    for a in u['slots']) for u in launch.read(original_round)['units'])):
        raise ValueError('Historical round and unit mapping differ')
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
    for path in (receipt, Path(qa['artifacts']['receipt']),unit,original_round,binding_path,original_patch,patch,delivery,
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
