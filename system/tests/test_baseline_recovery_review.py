"""Engineering-only witnesses for a stopped-round continuation proposal."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

RELEASE = Path(__file__).resolve().parents[1] / 'release'


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(RELEASE))
    spec = importlib.util.spec_from_file_location('review', RELEASE/'baseline_recovery_review.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def witness(review):
    plan = {'batches': []}
    for b in range(3):
        plan['batches'].append({'batch': b+1, 'units': [
            {'original_unit': u+1, 'batch_unit': u%25+1, 'seed': 800+u,
             'case_order': [f'C{i:03d}' for i in (u*2,u*2+1)]} for u in range(b*25, b*25+25)]})
    original = {'implementation_sha256': 'fixed', 'units': []}
    selection = {'units': []}
    for item in plan['batches'][0]['units']:
        cases = item['case_order']
        original['units'].append({'number':item['original_unit'],'slots':[
            {'case':c,'arm':'BASELINE','live_id':'original-live-'+c,'score_id':'original-score-'+c}
            for c in cases]})
        selection['units'].append({'planning_unit':item['original_unit'], 'planning_seed_only':item['seed'],
                                    'case_order':cases, 'arm_order':[{'case':c,'arm':'BASELINE'} for c in cases]})
    identity = {'case':'C000','score_id':'original-score-C000','patch_sha256':'original-patch'}
    recovery = {'original_identity': identity.copy(),'original_score_invocations':0,'invocations':1,
                'score_id':'first-independent-C000','status':'SEMANTIC_FAIL','reason':'REQUIRED_BEHAVIOR_FAILED',
                'unknown_reservations_micro_cny':0,'receipt_sha256':'a'*64}
    tail = review.design_continuation(original,selection,plan)
    legs = []
    previous = recovery['receipt_sha256']
    for b in range(3):
        mapping = tail if b==0 else [{'original_unit': row['original_unit'], 'seed': row['seed'], 'cases':row['case_order']}
                                     for row in plan['batches'][b]['units']]
        leg = {'batch':b+1,'predecessor_sha256':previous,'receipt_sha256':str(b)*64,
               'implementation_sha256':'fixed','system_commit':'valid-successor','verified':True,'units':[
                   dict(unit, closed=True, slots=[
                       {'case':c,'run_id':'new-live-'+c,'score_id':'new-score-'+c,
                        'status':'PASS','reason':'ALL_EXPECTED_CELLS_MATCH','unknown_reservations_micro_cny':0}
                       for c in unit['cases']]) for unit in mapping]}
        legs.append(leg)
        previous = leg['receipt_sha256']
    return original,identity,plan,tail,recovery,legs


def run_review(review, witness, *, recovery_is_real=True):
    return review.review_series(*witness, verify_recovery=lambda _: recovery_is_real,
                                verify_unit=lambda u: u['closed'],
                                verify_boundary=lambda leg,_: leg['verified'] and leg['system_commit']=='valid-successor')


def test_preserves_one_case_then_pairs_and_150_rows(review,witness):
    original,identity,plan,tail,_,legs = witness
    assert tail[0] == {'original_unit':1,'seed':800,'cases':['C001']}
    assert len(tail)==25 and all(len(u['cases'])==2 for u in tail[1:])
    assert len(run_review(review,witness))==399   # 100 old IDs, 1 recovery score, 298 new IDs
    originals = {slot['case']:{'calls':0,'micro_cny':0,'status':'UNSTARTED'}
                 for u in original['units'] for slot in u['slots']}
    originals['C000']={'calls':18,'micro_cny':260020,'status':'STOPPED'}
    observed={slot['case']:{'calls':0,'micro_cny':0} for leg in legs for unit in leg['units'] for slot in unit['slots']}
    output = review.review_view(plan,observed,original_rows=originals,recovered={'case':'C000','calls':0,'micro_cny':0})
    assert len(output)==150 and len(originals)==50
    assert output[0]['original']['status']=='STOPPED'
    assert sum(row['calls'] for row in output)==18
    assert sum(row['micro_cny'] for row in output)==260020


@pytest.mark.parametrize('problem',[
    'wrong_patch','already_scored','recovered_twice','original_id_reuse','duplicate_new_id',
    'false_predecessor','incorrect_commit','interrupted','unknown_reservation','build_fail',
    'wrong_seed','missing_unit','leg_2_unverified','authority_missing','changed_implementation','duplicate_receipt'])
def test_rejects_unproven_recovery_and_continuation(review,witness,problem):
    original,identity,plan,tail,recovery,legs = deepcopy(witness)
    head = legs[0]['units'][0]['slots'][0]
    if problem=='wrong_patch': recovery['original_identity']['patch_sha256']='altered'
    if problem=='already_scored': recovery['original_score_invocations']=1
    if problem=='recovered_twice': recovery['invocations']=2
    if problem=='original_id_reuse': head['run_id']='original-live-C001'
    if problem=='duplicate_new_id': head['run_id']=legs[0]['units'][1]['slots'][0]['run_id']
    if problem=='false_predecessor': legs[2]['predecessor_sha256']='invented'
    if problem=='incorrect_commit': legs[1]['system_commit']='altered'
    if problem=='changed_implementation': legs[1]['implementation_sha256']='altered'
    if problem=='duplicate_receipt': legs[2]['receipt_sha256']=legs[0]['receipt_sha256']
    if problem=='interrupted': legs[0]['units'][0]['closed']=False
    if problem=='unknown_reservation': head['unknown_reservations_micro_cny']=1
    if problem=='build_fail': recovery['status']='BUILD_FAIL'
    if problem=='wrong_seed': legs[0]['units'][0]['seed']=0
    if problem=='missing_unit': legs[0]['units'].pop()
    if problem=='leg_2_unverified': legs[1]['verified']=False
    with pytest.raises(ValueError):
        run_review(review,(original,identity,plan,tail,recovery,legs),recovery_is_real=problem!='authority_missing')
