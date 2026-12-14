"""Scoring a sealed shell timeout never allows generation to resume."""
from pathlib import Path

import pytest

import recovery_score as recovery
import technical_stop_continuation as protocol


def args():
    return dict(slot='A.BASELINE',
        terminal={'state':'STOPPED','slots':{'A.BASELINE':{'status':'EXCEPTION_STOP',
                  'detail':'A.BASELINE score-bind exited 1'}}},
        generation={'closed':True,'run_status':'ToolStop','transport_entries':2,'model_calls':2,
                    'closed_at_monotonic':131.0},
        result={'run_status':'ToolStop','detail':'Tool timed out and further dispatch was closed'},
        last={'status':'TOOL_TIMEOUT','sequence':2,'start_monotonic':10.0,'deadline_monotonic':130.0,
              'end_monotonic':130.01}, steps=2, seconds=120)


def test_tool_timeout_is_an_explicit_policy():
    recovery.require_tool_timeout(**args())
    assert protocol.TIMEOUT_POLICY not in (protocol.POLICY,protocol.BUILD_POLICY,protocol.RESOURCE_POLICY)
    assert recovery.TOOL_STOP != recovery.RESOURCE_STOP


@pytest.mark.parametrize('section,key,value',[
    ('generation','closed',False),('generation','run_status','Submitted'),
    ('generation','run_status','ProviderStop'),('generation','model_calls',3),
    ('generation','closed_at_monotonic',120),('generation','transport_entries',True),
    ('terminal','state','COMPLETED'),('terminal','slots',{}),
    ('last','sequence',0),('last','status','OK'),('last','end_monotonic',70.0),
    ('last','deadline_monotonic',131.0),('last','end_monotonic',float('nan')),
    ('result','detail','Candidate check writer closure is unconfirmed'),
    ('result','run_status','Submitted')])
def test_damaged_or_different_timeout_rejected(section,key,value):
    data=args()
    data[section][key]=value
    with pytest.raises(ValueError):
        recovery.require_tool_timeout(**data)


def empty():
    return {'status':'EMPTY_PATCH','patch_bytes':0,'paths':[],
            'candidate_tree':'1'*40,'replay_tree':'1'*40,'baseline_tree':'1'*40,
            'patch_sha256':'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'}


def test_empty_seal_only_with_original_baseline_and_explicit_opt_in():
    import review_preflight_score_recovery as review
    assert review.closed_patch(empty(),allow_empty=True)
    assert not review.closed_patch(empty())
    assert review.closed_patch(dict(empty(),status='SEALED',patch_bytes=70,paths=['a']))
    for change in ({'patch_bytes':1},{'patch_bytes':False},{'paths':['a']},{'patch_sha256':'c'*64},
                   {'candidate_tree':'e'*40},{'replay_tree':'e'*40},{'status':'UNCONFIRMED'}):
        assert not review.closed_patch(dict(empty(),**change),allow_empty=True)


def test_binding_log_is_exact_and_cannot_cover_a_scorer(tmp_path):
    logs=tmp_path/'logs'
    logs.mkdir()
    slot='A.BASELINE'
    for ext in ('exit.json','started.json','process.json','stdout','stderr'):
        (logs/f'{slot}.score-bind.{ext}').write_text('expected')
    files=recovery.timeout_bind_files(logs,slot)
    assert len(files)==5 and all(len(v)==64 for v in files.values())
    for other in ('score.started.json','score.exit.json','score-bind.other','score-approval-receipt.json'):
        p=logs/f'{slot}.{other}'
        p.touch()
        with pytest.raises(ValueError):
            recovery.timeout_bind_files(logs,slot)
        p.unlink()
    (logs/f'{slot}.score-bind.stdout').unlink()
    with pytest.raises(ValueError):
        recovery.timeout_bind_files(logs,slot)
