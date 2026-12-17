"""Prepare an independent-score binding for only an actually sealed live slot."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from contractedge.dataset.benchmark import file_sha
from contractedge.execution.live_supervision import require_successful_exit
from contractedge.graph_repair.harness import ordinary_batch
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.graph_repair.harness.common_entry import verify_quarantined_scratch
from assets import HERE, read
from live import private, SYSTEM, verified_plan

SCRIPTS = SYSTEM/'scripts'
sys.path.insert(0,str(SCRIPTS))
from supplemental_baseline import inventory, require_identity
from supplemental_score_launch import QUALIFICATION_CASE, authorization_path, verify_resources, write_once

def git(root, *args):
    env={key:value for key,value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',GIT_OPTIONAL_LOCKS='0')
    return subprocess.check_output(['git','-C',str(root),*args],text=True,env=env,timeout=60).strip()


def write_binding(stage, plan, files, delivery, physical):
    """Validate the complete asset inventory before creating any score stage."""
    plan = {**plan, 'files': files.copy()}
    verify_resources(plan)
    stage.mkdir(mode=0o700, parents=True, exist_ok=False)
    receipt = stage/'DELIVERY_RECEIPT.json'
    write_once(receipt, {'eligible_for_scoring':True, 'source_sha256':[physical, physical],
                         'replay_index_tree':delivery['replay_tree'], 'delivery':delivery})
    plan['files'][str(receipt)] = file_sha(receipt)
    write_once(stage/'FREEZE.json', plan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch',type=Path,required=True)
    parser.add_argument('--slot',required=True)
    parser.add_argument('--freeze',required=True)
    parser.add_argument('--describe',action='store_true')
    parser.add_argument('--qualification',action='store_true')
    args = parser.parse_args()
    batch = private(args.batch)
    expected=args.freeze
    frozen,entry=verified_plan(batch,expected,args.slot, qualification=args.qualification)
    if 'scratch_root' in frozen:
        from contractedge.execution import frozen_scratch
        frozen_scratch.bind(frozen['scratch_root'])
    case = entry['slot']
    cid = case['id']
    if (cid == QUALIFICATION_CASE) != args.qualification:
        raise ValueError('Qualification only supports the synthetic fixture')
    manifest_path=Path(frozen['resources'])
    manifest=read(manifest_path)
    binding=read(Path(case['score_binding']))
    if (binding['case_id']!=cid or binding['broken']['sha256']!=case['case_binding']['source_sha256']
            or binding['adapter_sha256']!=case['score_assets']['adapter_sha256']
            or binding.get('result_contract')!=case['score_assets'].get('result_contract')
            or binding.get('score_timeout_seconds')!=case['score_assets'].get('score_timeout_seconds')):
        raise ValueError('Score binding belongs to a different case, source or release')
    ordinary_batch.verify_scoring_assets([case])
    if args.describe:
        print(json.dumps({'case':cid,'slot':args.slot,'asset_count':len(binding['files']),
                          'adapter_sha256':binding['adapter_sha256'],'score_invocations':0}))
        return
    live,out = (Path(case[k]) for k in ('live_out','score_out'))
    if out.exists() or not live.is_dir():
        raise ValueError('A closed Live and fresh separate score slot are required')
    gate = read(live/'batch_preflight.json')
    claim = read(live/'paid_claim.json')
    if (gate['status']!='PASS' or gate.get('run_id',live.name)!=live.name or gate['case_id']!=cid
            or gate['batch_manifest_sha256']!=file_sha(manifest_path) or claim['run_id']!=live.name
            or read(live/'identity.json')['profile_sha256']!=file_sha(Path(case['profile']))):
        raise ValueError('Live is not the frozen slot')
    closed = read(live/'generation_closed.json')
    supervision = batch/'live-supervision'/args.slot
    require_successful_exit(live, supervision, slot=args.slot, freeze=expected)
    writers = read(live/'writer_closure.json')
    calls = read(live/'money.json')['calls']
    current = subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True,timeout=15).splitlines()
    if (not closed['closed'] or not ordinary_batch.scoreable_stop(live, case, closed, writers)
            or not writers['dispatch_closed'] or writers['remaining'] or set(writers['removed'])&set(current)
            or len(calls)!=closed['model_calls'] or any(r['status']!='SETTLED' for r in calls)
            or (live/'provider_stop.json').exists()):
        raise ValueError('Generation, writers or accounting not closed')
    if 'bridge_pair' in case:
        ordinary_batch.require_bridge_public_closure(live, case)
    ordinary_batch.require_post_edit_closure(live, case)
    delivery = read(live/'delivery.json')
    patch = live/'candidate.patch'
    if (delivery['status'] not in ('SEALED','EMPTY_PATCH') or read(live/'result.json')['delivery']!=delivery
            or delivery['sealed_at_monotonic']<writers['confirmed_at_monotonic']
            or delivery['candidate_tree']!=delivery['replay_tree']
            or delivery['baseline_tree']!=binding['baseline_tree']
            or file_sha(patch)!=delivery['patch_sha256'] or patch.stat().st_size!=delivery['patch_bytes']):
        raise ValueError('Missing or changed sealed delivery')
    candidate,replay = (Path(read(live/name/'workspace.json')['source_root']).resolve(strict=True)
                        for name in ('candidate','clean-broken'))
    if candidate==replay or not all(p.is_relative_to(live) for p in (candidate,replay)):
        raise ValueError('Candidate and replay must be separate sealed worktrees')
    physical = source_tree_sha(candidate)
    if physical!=source_tree_sha(replay) or git(replay,'write-tree')!=delivery['candidate_tree']:
        raise ValueError('Physical and Git replay differ from the sealed candidate')
    require_identity(inventory(candidate),inventory(replay),'sealed candidate vs clean replay')
    if any(git(root,'rev-parse','HEAD^{tree}')!=binding['baseline_tree'] for root in (candidate,replay)):
        raise ValueError('Broken Git baseline identity changed')
    available,topology = ordinary_batch.measure(ordinary_batch.system_locations(live))
    if topology!=manifest['topology']:
        raise ValueError('Scoring device topology changed')
    phases = case['phases']
    floors = {device:ordinary_batch.add(value,phases['score_start_margin'].get(device,ordinary_batch.EMPTY))
              for device,value in phases['score_required_free'].items()}
    if ordinary_batch.shortfalls(floors,available):
        raise ValueError('Score stages fail the frozen byte or inode gate after seal')
    argv = binding['argv_template'][:]
    if argv[5]!=cid or argv[-4::2]!=['--patch','--output']:
        raise ValueError('Restricted scorer invocation does not bind this case')
    argv[0] = sys.executable
    argv[-3],argv[-1] = str(patch),str(out/'independent-score')
    stage = batch/'pending-score-bindings'/args.slot
    receipt = stage/'DELIVERY_RECEIPT.json'
    runtime = binding['runtime']
    files = binding['files'].copy()
    for name in ('batch_preflight.json','paid_claim.json','generation_closed.json','writer_closure.json',
                 'identity.json','delivery.json','result.json','money.json','candidate.patch'):
        files[str(live/name)] = file_sha(live/name)
    if closed['run_status'] == 'ToolStop':
        for path in (live/'tools.jsonl', Path(case['profile'])):
            files[str(path)] = file_sha(path)
    for name in ('supervisor-started.json','controller-started.json','controller-exit.json'):
        files[str(supervision/name)] = file_sha(supervision/name)
    native_module = (HERE.parents[0]/'src/contractedge/graph_repair/harness/native_score_result.py',) \
        if 'result_contract' in binding else ()
    for path in (*native_module,batch/'freeze.json',manifest_path,Path(case['score_binding']),
                 HERE/'score_permission_probe.py',HERE/'score_permission_tools.py',
                 SCRIPTS/'supplemental_score_launch.py',SCRIPTS/'supplemental_score_preflight.py',
                 SCRIPTS/'supplemental_baseline.py'):
        files[str(path)] = file_sha(path)
    if 'quarantined_scratch' in delivery:
        scratch = verify_quarantined_scratch(live, delivery['quarantined_scratch'])
        files[str(scratch)] = file_sha(scratch)
    plan = {'status':'PREPARED_NOT_AUTHORIZED','case_id':cid,'slot':args.slot,
        'authorization_path':str(authorization_path(stage/'FREEZE.json')),'adapter_sha256':binding['adapter_sha256'],'run_id':out.name,'reference_live_run':live.name,
        'live_freeze_sha256':expected,'argv':argv,'output':str(out),'changed_paths':delivery['paths'],
        'patch':{'path':str(patch),'sha256':file_sha(patch)},'patch_sha256':file_sha(patch),
        'adapter_path':binding['adapter_path'],'images':binding['images'],'broken':binding['broken'],
        'baseline_tree':binding['baseline_tree'],'candidate_tree':delivery['candidate_tree'],
        'sealed_candidate_source':str(candidate),'baseline_git_objects':str(replay/'.git/objects'),
        'broken_source_sha256_with_permissions':binding['broken_source_sha256_with_permissions'],
        'source_sha256_with_permissions':physical,'delivery_receipt':str(receipt),
        'docker_host':os.environ['DOCKER_HOST'],'launcher_uid_gid':runtime['non_root_uid_gid'],
        'scratch_root':topology['scratch']['path'],
        **({'frozen_scratch': True} if 'scratch_root' in frozen else {}),'source_mount_mode':runtime['source_mount_mode'],
        'resources':runtime['runtime_resources'],
        'permission_probe':str(HERE/'score_permission_probe.py'),
        'permission_tools':str(HERE/'score_permission_tools.py'),
        'free_space_minimum_by_path':{v['path']:floors[v['device']]['bytes'] for v in topology.values()
                                     if v['device'] in floors},'single_use':True,
        **({'result_contract':binding['result_contract']} if 'result_contract' in binding else {}),
        **({'score_timeout_seconds':binding['score_timeout_seconds']} if 'score_timeout_seconds' in binding else {})}
    from host_admission import WAIT_POLICY
    unit=frozen.get('round_unit')
    if unit and read(Path(unit['root'])/'ROUND.json').get('resource_wait_policy')==WAIT_POLICY:
        plan.update(resource_wait_policy=WAIT_POLICY,recovery_resources=floors,frozen_topology=topology)
        files[str(HERE/'host_admission.py')]=file_sha(HERE/'host_admission.py')
    if args.qualification:
        plan['qualification_only'] = True
    if not delivery['paths']:
        sample = binding['sample']
        if file_sha(candidate/sample)!=file_sha(replay/sample):
            raise ValueError('Empty-patch readability sample changed')
        plan['empty_patch_read_sample'] = {'path':sample,'sha256':file_sha(candidate/sample)}
    write_binding(stage, plan, files, delivery, physical)
    print(stage/'FREEZE.json')
    print(json.dumps({'run_id':out.name,'freeze_sha256':file_sha(stage/'FREEZE.json'),
                      'patch_sha256':file_sha(patch),'max_calls':1,'status':'PREPARED_NOT_AUTHORIZED'}))


if __name__=='__main__':
    main()
