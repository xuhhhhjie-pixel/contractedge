"""The first-score exception requires the exact failed launcher with no scorer."""
import json
from pathlib import Path
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]/'scripts'


@pytest.mark.parametrize('failure',[None,'extra','scored','wrong-source','wrong-claim','wrong-tree','replaced-stop'])
def test_first_score_stop_gate(monkeypatch,tmp_path,failure):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import recovery_score_gate as gate
    import supplemental_score_launch as launch
    unit=tmp_path/'unit'
    batch=unit/'batch'
    stage=batch/'pending-score-bindings'/'case'/'FREEZE.json'
    stage.parent.mkdir(parents=True)
    score=batch/'original-score'
    score.mkdir()
    (unit/'logs').mkdir()
    lock=unit/'EXECUTION_LOCK.json'
    source=tmp_path/'user.txt'
    auth=tmp_path/'AUTHORIZATION.json'
    for p,body in ((lock,{}),(source,{'opaque':'user bytes'}),(unit/'logs/BATCH_TERMINAL.json',{'state':'STOPPED'}),
                   (stage,{}),(score/'CLAIM.json',{'owner':'good'}),(score/'RESULT.json',
                    {'status':'PREFLIGHT_FAILED','scorer_invocations':0,'exit_code':1}),
                   (score/'preflight.stdout',{}),(score/'preflight.stderr',{})):
        p.write_text(json.dumps(body))
    def old_plan(f,a):
        return {'output':str(score),'patch_sha256':'patch','candidate_tree':'tree'},{'owner':'good'}
    monkeypatch.setattr(launch,'validated_approval',old_plan)
    plan={'slot':'case','patch_sha256':'patch','candidate_tree':'tree','adapter_sha256':'adapter',
          'original_execution_lock_sha256':launch.digest(lock),'historical_score_plan_sha256':launch.digest(stage),
          'user_approval_source':str(source),'user_approval_sha256':launch.digest(source),
          'authorization_path':str(auth),'historical_preflight_receipts':{f.name:launch.digest(f) for f in score.iterdir()}}
    if failure=='extra':
        (score/'INVOCATION.json').touch()
    if failure in ('scored','wrong-claim'):
        f=score/('RESULT.json' if failure=='scored' else 'CLAIM.json')
        value=json.loads(f.read_text())
        value.update({'scorer_invocations':1} if failure=='scored' else {'owner':'bad'})
        f.write_text(json.dumps(value))
        plan['historical_preflight_receipts'][f.name]=launch.digest(f)
    if failure=='wrong-source':
        source.write_text('changed')
    if failure=='wrong-tree':
        plan['candidate_tree']='different'
    if failure=='replaced-stop':
        (unit/'logs/BATCH_TERMINAL.json').write_text('{"state":"COMPLETED"}')
    row={'score_assets':{'adapter_sha256':'adapter'}}
    if failure is None:
        gate.verify_stopped_preflight(plan,row,score,batch)
    else:
        with pytest.raises(ValueError):
            gate.verify_stopped_preflight(plan,row,score,batch)


def test_continuation_preserves_slot_boundary_and_seed(monkeypatch):
    release=Path(__file__).resolve().parents[1]/'release'
    monkeypatch.syspath_prepend(str(release))
    from baseline_first_batch_continuation import expected_tail
    original={'units':[]}
    selection={'units':[]}
    for i in range(1,26):
        rows=[{'case':f'{i}.{j}','arm':'BASELINE'} for j in range(2)]
        original['units'].append({'number':i,'slots':rows})
        selection['units'].append({'planning_unit':i,'planning_seed_only':900+i,
                                   'case_order':[r['case'] for r in rows],'arm_order':rows})
    got=expected_tail(original,selection)
    assert len(got)==25 and sum(len(u['case_order']) for u in got)==49
    assert got[0]=={'planning_unit':1,'planning_seed_only':901,
                    'case_order':['1.1'],'arm_order':[{'case':'1.1','arm':'BASELINE'}]}
    assert got[1:]==selection['units'][1:]
    selection['units'][22]['case_order'].reverse()
    with pytest.raises(ValueError):
        expected_tail(original,selection)
