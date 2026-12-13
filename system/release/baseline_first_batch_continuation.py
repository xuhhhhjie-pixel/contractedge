"""Bind the original BASELINE tail to a real, user-approved first-score closure."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha

KEY = 'baseline_recovery_tail_v1'
ORDERS = 25


def read(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f'Missing regular continuation evidence: {path.name}')
    return json.loads(path.read_bytes())


def bound(path, expected):
    data = read(path)
    if file_sha(path) != expected:
        raise ValueError(f'Continuation digest changed: {path.name}')
    return data


def closure_data(cfg):
    origin = Path(cfg['original_root'])
    if not origin.is_absolute() or origin.resolve(strict=True)!=origin:
        raise ValueError('The historical round root must be canonical')
    old = bound(origin/'ROUND.json', cfg['original_round_sha256'])
    selection = bound(origin/'SELECTION.json',old['selection_sha256'])
    if old['mode']!='baseline' or len(old['units'])!=ORDERS or len(selection['units'])!=ORDERS:
        raise ValueError('The historical BASELINE round has the wrong scope')
    path = Path(cfg['closure_path'])
    if not path.is_absolute() or path.resolve(strict=True)!=path:
        raise ValueError('Recovery closure must be canonical')
    close=bound(path,cfg['closure_sha256'])
    base=path.parent
    plan=bound(base/'FREEZE.json',close['freeze_sha256'])
    lock=bound(base/'EXECUTION_LOCK.json',close['lock_sha256'])
    approval=bound(base/'AUTHORIZATION.json',close['approval_sha256'])
    source=Path(plan['user_approval_source'])
    if source!=base/'APPROVAL_SOURCE.txt' or source.is_symlink() or file_sha(source)!=cfg['approval_source_sha256']:
        raise ValueError('Tail authorization does not match the approved first-score source')
    score_dir=Path(plan['output'])
    if score_dir!=base/'scores'/plan['run_id']:
        raise ValueError('The recovered score directory is not owned by this execution')
    result=bound(score_dir/'RESULT.json',close['score_result_sha256'])
    if (not Path(plan['patch']['path']).is_file()
            or file_sha(Path(plan['patch']['path']))!=plan['patch_sha256']
            or not isinstance(result.get('score_sha256'),str)):
        raise ValueError('The full recovery candidate and scorer receipt are required')
    artifact=bound(score_dir/'independent-score'/'score.json',result['score_sha256'])
    if artifact.get('patch_sha256')!=plan['patch_sha256'] or artifact.get('case_id')!=plan['case_id']:
        raise ValueError('The recovered raw score is for another candidate or case')
    key=sha256(plan['original_score_id'].encode()).hexdigest()+'.json'
    registry=origin.parent/'recovery-first-score-claims'
    exclusive=read(registry/key)
    if (plan['registry']!=str(registry)
            or exclusive!={'freeze_sha256':close['freeze_sha256'],'approval_sha256':close['approval_sha256'],
                           'max_score_invocations':1,'original_score_id':plan['original_score_id'],
                           'original_round_sha256':cfg['original_round_sha256'],'run_id':plan['run_id']}):
        raise ValueError('The exclusive first-score claim is absent or does not belong to this recovery')
    first=old['units'][0]['slots'][0]
    valid={'PASS':('ALL_EXPECTED_CELLS_MATCH',0),'SEMANTIC_FAIL':('REQUIRED_BEHAVIOR_FAILED',1)}
    claim=read(score_dir/'CLAIM.json')
    one=lambda value: type(value) is int and value==1
    if (close['status']!='CLOSED' or close['score_process_gone'] is not True or close['new_containers_after_score']
            or close['original_round_sha256']!=cfg['original_round_sha256']
            or plan['original_round_sha256']!=cfg['original_round_sha256'] or plan['slot']!=first['slot']
            or plan['original_score_id']!=first['score_id'] or plan['reference_live_run']!=first['live_id']
            or close['candidate_tree']!=plan['candidate_tree'] or close['patch_sha256']!=plan['patch_sha256']
            or close['score_status']!=result['status'] or not one(result['scorer_invocations'])
            or not one(close['scorer_invocations']) or not one(read(score_dir/'SCORER_STARTED.json')['scorer_invocations'])
            or result['patch_sha256']!=plan['patch_sha256']
            or valid.get(result['status'])!=(result['reason'],result['exit_code'])
            or close['exit_code']!=result['exit_code']
            or claim!={'freeze_sha256':close['freeze_sha256'],'approval_sha256':close['approval_sha256'],
                       'max_score_invocations':1}
            or not (close['run_id']==lock['run_id']==plan['run_id']==approval['run_id'])
            or lock['approval_sha256']!=close['approval_sha256'] or lock['freeze_sha256']!=close['freeze_sha256']
            or approval['freeze_sha256']!=close['freeze_sha256']
            or approval['source']!='sha256:'+cfg['approval_source_sha256']):
        raise ValueError('Recovery was not closed after one authorized, recognized first score')
    return old,selection


def expected_tail(old, selection):
    output=[]
    for n,(frozen,picked) in enumerate(zip(old['units'],selection['units'],strict=True),1):
        cases=[row['case'] for row in frozen['slots']]
        arms=[{'case':cid,'arm':'BASELINE'} for cid in cases]
        if (n!=frozen['number'] or n!=picked['planning_unit'] or len(cases)!=2
                or cases!=picked['case_order'] or arms!=picked['arm_order']):
            raise ValueError('Historical unit or arm order changed')
        missing=1 if n==1 else 0
        output.append({'planning_unit':n,'planning_seed_only':picked['planning_seed_only'],
                       'case_order':cases[missing:],'arm_order':arms[missing:]})
    return output


def verify(index, selection):
    cfg=selection.get(KEY)
    if cfg is None:
        return
    old,original_selection=closure_data(cfg)
    units=expected_tail(old,original_selection)
    if (selection!={'mode':'baseline',KEY:cfg,'units':units}
            or old['dataset']!=index['dataset'] or old['implementation_sha256']!=index['implementation_sha256']
            or index['mode']!='baseline' or len(index['units'])!=ORDERS):
        raise ValueError('Tail mode, implementation, dataset or selection changed')
    old_ids={row[k] for unit in old['units'] for row in unit['slots'] for k in ('live_id','score_id')}
    for wanted,frozen,prior in zip(units,index['units'],old['units'],strict=True):
        if [row['case'] for row in frozen['slots']]!=wanted['case_order'] or frozen['number']!=wanted['planning_unit']:
            raise ValueError('Tail frozen cases do not match their original unit')
        old_unit=Path(cfg['original_root'])/f"unit-{prior['number']:02d}"/'batch'
        old_freeze=bound(old_unit/'freeze.json',prior['freeze_sha256'])
        for row in frozen['slots']:
            slot=old_freeze['slots'][row['slot']]['slot']
            if (row['arm']!='BASELINE' or row['live_id']==row['score_id']
                    or old_ids.intersection((row['live_id'],row['score_id']))
                    or any(Path(slot[key]).exists() or Path(slot[key]).is_symlink() for key in ('live_out','score_out'))):
                raise ValueError('Duplicate or previously used original tail identity')
            old_ids.update((row['live_id'],row['score_id']))
    limits={'calls_per_arm':24,'reservation_micro_cny':300000,'arm_micro_cny':7200000,
            'total_calls':1176,'total_micro_cny':352800000,'scores':49}
    if index['limits']!=limits:
        raise ValueError('Tail funding differs from the approved scope')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ('original-root','closure-path','out'):
        parser.add_argument('--'+flag,type=Path,required=True)
    for flag in ('original-round-sha256','closure-sha256','approval-source-sha256'):
        parser.add_argument('--'+flag,required=True)
    args=parser.parse_args()
    cfg={k:str(v.resolve(strict=True)) if isinstance(v,Path) else v
         for k,v in vars(args).items() if k!='out'}
    old, selection=closure_data(cfg)
    with args.out.open('x') as stream:
        json.dump({'mode':'baseline',KEY:cfg,'units':expected_tail(old,selection)},stream,indent=2)
        stream.write('\n')


if __name__=='__main__':
    main()
