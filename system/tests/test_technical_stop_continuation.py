from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'release'))
from host_admission import GIB, enforce
from technical_stop_continuation import claim_continuation, pending, suffix, verify_incident


def fixture_plan():
    units = []
    originals = []
    for n, cases in enumerate((('A','B'), ('C','D'), ('E','F')),1):
        arms = [{'case':case,'arm':'BASELINE'} for case in cases]
        units.append({'planning_unit':n,'planning_seed_only':40+n,'case_order':list(cases),'arm_order':arms})
        originals.append({'number':n,'slots':[{**arm,'slot':arm['case']+'.BASELINE'} for arm in arms]})
    return {'units':units},{'units':originals}


def test_suffix_only_preserves_original_unit_seed_and_relative_order():
    selection, index = fixture_plan()
    result = suffix(selection,index,{'original_unit':2,'stopped_slot':'C.BASELINE'})
    assert [(u['planning_unit'],u['original_unit'],u['planning_seed_only'],u['case_order']) for u in result] == [
        (1,2,42,['D']), (2,3,43,['E','F'])]
    with pytest.raises(ValueError,match='Stop not in'):
        suffix(selection,index,{'original_unit':2,'stopped_slot':'B.BASELINE'})


@pytest.mark.parametrize('artifact',('live','score','score_marker','live_marker','approval'))
def test_old_claim_dispatch_or_score_refuses_suffix(tmp_path, artifact):
    unit = tmp_path/'old'
    row = {'id':'D','arm':'BASELINE','live_out':str(unit/'batch/live'),'score_out':str(unit/'batch/score')}
    pending(unit,row)
    witness = {
        'live':'batch/live','score':'batch/score','score_marker':'logs/D.BASELINE.score.started.json',
        'live_marker':'logs/D.BASELINE.live.started.json','approval':'approvals/D.BASELINE.live.json'
    }[artifact]
    path = unit/witness
    path.parent.mkdir(parents=True)
    path.touch()
    with pytest.raises(ValueError,match='already used'):
        pending(unit,row)


def test_exclusive_claim_rejects_duplicate_and_allows_owner_later_unit(tmp_path):
    origin = tmp_path/'old'/'TAIL'
    origin.mkdir(parents=True)
    cfg = {'original_root':str(origin),'original_round_sha256':'a'*64,'stop_sha256':'b'*64}
    from run_pair import write_exact
    child = tmp_path/'child'
    claim_continuation(cfg,child,'c'*64,1,write_exact)
    claim_continuation(cfg,child,'c'*64,2,write_exact)
    with pytest.raises(FileExistsError):
        claim_continuation(cfg,tmp_path/'second','d'*64,1,write_exact)
    with pytest.raises(ValueError,match='Another round'):
        claim_continuation(cfg,tmp_path/'second','d'*64,2,write_exact)


def event(t, message, unit='docker.service', boot='boot'):
    return {'__REALTIME_TIMESTAMP':str(int(t.timestamp()*1_000_000)), 'USER_UNIT':unit,
            'MESSAGE':message,'_BOOT_ID':boot}


@pytest.mark.parametrize('variant',('valid','wrong_unit','late','wrong_boot','multiple'))
def test_oom_stop_requires_docker_and_matching_interval(variant):
    now = datetime(2026,12,13,tzinfo=timezone.utc)
    second = timedelta(seconds=1)
    kill = event(now+second,'docker.service: systemd-oomd killed 101 process(es) in this unit.',
                 unit='other.service' if variant=='wrong_unit' else 'docker.service')
    if variant=='late':
        kill['__REALTIME_TIMESTAMP']=str(int((now+8*second).timestamp()*1_000_000))
    restore=event(now+5*second,'Started Docker Application Container Engine (Rootless).',
                  boot='other' if variant=='wrong_boot' else 'boot')
    evidence=[kill,restore]+([kill] if variant=='multiple' else [])
    if variant=='valid':
        assert verify_incident(evidence,now,now+2*second)==(now+second).isoformat()
    else:
        with pytest.raises(ValueError):
            verify_incident(evidence,now,now+2*second)


@pytest.mark.parametrize('condition',('healthy','host_pressure','cgroup_pressure','ram_short','cgroup_short'))
def test_host_gate_uses_ancestor_headroom_and_stricter_threshold_on_full_swap(condition):
    sample = {'swap_total':2*GIB,'swap_free':0,'available':24*GIB,
              'host_pressure':{'some':0.,'full':0.},
              'groups':[{'headroom':None,'pressure':{'some':0.,'full':0.}}]}
    if condition=='host_pressure': sample['host_pressure']['some']=5.
    if condition=='cgroup_pressure': sample['groups'][0]['pressure']['full']=1.
    if condition=='ram_short': sample['available']=16*GIB
    if condition=='cgroup_short': sample['groups'][0]['headroom']=16*GIB
    if condition=='healthy':
        assert enforce(sample,9*GIB)['required_available']==17*GIB
    else:
        with pytest.raises(ValueError):
            enforce(sample,9*GIB)


def test_aggregation_preserves_denominator_and_exact_failure():
    from technical_continuation_export import aggregate
    cases=[f'C{i}' for i in range(150)]
    start=lambda case,state,kind: {'identity':{'case_id':case,'arm':'BASELINE'},'state':{
        'execution':state,'score_status_raw':kind,'score_calls_confirmed':1}}
    failed=start(cases[10],'TECHNICAL_STOP','EXECUTION_FAIL')
    success=start(cases[11],'COMPLETED','PASS')
    got=aggregate(cases,[[failed],[success]])
    assert got['planned']==150 and got['score_calls_confirmed']==2
    assert got['score_status_counts']=={'EXECUTION_FAIL':1,'PASS':1}
    assert got['execution_status_counts']['UNSTARTED']==148
    assert got['rows'][10]==failed
    with pytest.raises(ValueError,match='Duplicate started case'):
        aggregate(cases,[[failed],[failed]])


@pytest.mark.parametrize('change',('none','unsettled','unknown_charge','active_writer','duplicate_id','transport_mismatch'))
def test_closed_stop_requires_settled_calls_and_no_writers(change):
    from technical_stop_continuation import validate_accounting
    gen={'closed':True,'run_status':'BudgetStop','model_calls':2,'transport_entries':2}
    writers={'dispatch_closed':True,'remaining':[],'status':'CONFIRMED'}
    money={'calls':[{'id':n,'status':'SETTLED','charged_micro_cny':20,'reserved_micro_cny':40} for n in (1,2)]}
    if change=='unsettled': money['calls'][0]['status']='RESERVED'
    if change=='unknown_charge': money['calls'][0]['charged_micro_cny']=None
    if change=='active_writer': writers['remaining']=['container']
    if change=='duplicate_id': money['calls'][1]['id']=1
    if change=='transport_mismatch': gen['transport_entries']=3
    if change=='none':
        assert validate_accounting(gen,writers,money)=={'calls':2,'charged_micro_cny':40}
    else:
        with pytest.raises(ValueError,match='unknown or open'):
            validate_accounting(gen,writers,money)


def test_reject_live_pid_and_tampered_stop(tmp_path):
    import os
    from technical_stop_continuation import absence
    from baseline_first_batch_continuation import bound
    with pytest.raises(ValueError,match='PID is still present'):
        absence(os.getpid())
    path=tmp_path/'stop.json'
    path.write_text('{"state":"COMPLETED"}')
    with pytest.raises(ValueError,match='digest changed'):
        bound(path,'0'*64)


def test_cross_batch_requires_real_closed_child(tmp_path, monkeypatch):
    import technical_stop_continuation as protocol
    import round_guard
    import json
    from contractedge.dataset.benchmark import file_sha
    parent=tmp_path/'parent'/'TAIL'
    parent.mkdir(parents=True)
    child=tmp_path/'child'
    child.mkdir()
    original=tmp_path/'strict'
    original.mkdir()
    plan={'units':[{'number':1,'slots':[{'live_id':'live','score_id':'score'}]}]}
    fields={'original_round_sha256':'a'*64,'stop_sha256':'b'*64}
    selection=child/'SELECTION.json'
    selection.write_text(json.dumps({protocol.KEY:fields}))
    round_file=child/'ROUND.json'
    round_file.write_text(json.dumps({**plan,'selection_sha256':file_sha(selection),'system_commit':'e'*40}))
    ref={'policy':protocol.POLICY,'root':str(child),'round_sha256':file_sha(round_file)}
    first={'original_root':str(original),'original_round_sha256':'f'*64}
    monkeypatch.setattr(protocol,'old_context',lambda cfg:(parent,plan,{'baseline_recovery_tail_v1':first}))
    monkeypatch.setattr(protocol,'verify',lambda *a,**k:None)
    from run_pair import write_exact
    protocol.claim_continuation({**fields,'original_root':str(parent)},child,ref['round_sha256'],1,write_exact)
    with pytest.raises(ValueError,match='another series predecessor'):
        protocol.closed_series_predecessor(original,'g'*64,ref,qualification=False)
    with pytest.raises(round_guard.BaselinePredecessorPending):
        protocol.closed_series_predecessor(original,'f'*64,ref,qualification=False)
    unit=child/'unit-01'
    unit.mkdir()
    (unit/round_guard.CLAIM).touch()
    def stop(*args,**kwargs):
        assert kwargs['completed_only']
        raise ValueError('Predecessor supervisor did not complete normally')
    monkeypatch.setattr(round_guard,'check_prior_unit',stop)
    with pytest.raises(ValueError,match='did not complete'):
        protocol.closed_series_predecessor(original,'f'*64,ref,qualification=False)
    monkeypatch.setattr(round_guard,'check_prior_unit',lambda *a,**k:None)
    assert protocol.closed_series_predecessor(original,'f'*64,ref,qualification=False)==('e'*40,{'live','score'})


def test_new_round_manifest_digest_is_validated_but_not_a_method_change(tmp_path):
    import json
    from contractedge.dataset.benchmark import file_sha
    from technical_stop_continuation import method_profile
    def freeze(dirname,payload):
        root=tmp_path/dirname
        root.mkdir()
        resource=root/'resources.json'
        resource.write_text(json.dumps(payload))
        digest=file_sha(resource)
        profile=root/'profile.json'
        profile.write_text(json.dumps({'round_unit':str(root),'scratch_root':str(root),
                           'model':{'id':'fixed'},'fusion_pair':{'arm':'BASELINE','manifest':'resources.json',
                                                               'sha256':digest}}))
        return {'resources':str(resource),'files':{str(resource):digest}}, {
            'slot':{'profile':str(profile)},'inputs':{'fusion_pair':str(resource)}}
    old=freeze('old',{'unit':6})
    new=freeze('new',{'unit':1})
    assert method_profile(*old)==method_profile(*new)
    (tmp_path/'new/resources.json').write_text('{}')
    with pytest.raises(ValueError,match='resource binding'):
        method_profile(*new)


def test_read_only_replay_does_not_change_archived_index_or_objects(tmp_path):
    import subprocess
    from contractedge.dataset.benchmark import file_sha
    from technical_stop_continuation import replay_tree_read_only
    subprocess.run(['git','-C',str(tmp_path),'init','-q'],check=True)
    (tmp_path/'file').write_text('candidate\n')
    subprocess.run(['git','-C',str(tmp_path),'add','file'],check=True)
    path=tmp_path/'.git/index'
    before=file_sha(path)
    objects=list((tmp_path/'.git/objects').rglob('*'))
    tree=replay_tree_read_only(tmp_path)
    assert len(tree)==40 and file_sha(path)==before
    assert list((tmp_path/'.git/objects').rglob('*'))==objects
