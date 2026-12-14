"""Release checks for explicit public commands without a shared bridge."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import round_guard
import technical_stop_continuation as tc

CASE = 'R3-KUSTOMIZE-5940'
SLOT = CASE+'.BASELINE'


@pytest.fixture
def row(tmp_path):
    profile = tmp_path/'profile.json'
    identity = {'id': CASE, 'source_sha256': '1'*64}
    profile.write_text(json.dumps({'case': identity, 'fusion_pair': {'arm': 'BASELINE'}}))
    return dict(id=CASE, arm='BASELINE', profile=str(profile), case_binding=identity, shared_public=None)


def test_projection_is_local_and_preserves_original(row):
    before = json.dumps(row)
    view = round_guard.terminal_case(row)
    assert 'shared_public' not in view
    assert view == {k:v for k,v in row.items() if k != 'shared_public'}
    assert json.dumps(row) == before


@pytest.mark.parametrize('route', [{'kind':'published-build'},{'kind':'published-bridge'}])
def test_published_checks_are_still_required(row, route):
    row['shared_public'] = route
    assert round_guard.terminal_case(row) is row
    del row['shared_public']
    assert round_guard.terminal_case(row) is row


@pytest.mark.parametrize('change', [
    {'id':'C'}, {'case_binding':{'id':CASE}}, {'arm':'RESEARCH'},
    {'bridge_pair':{}}, {'shared_public':False}, {'shared_public':[]},
    {'shared_public':''}])
def test_other_modes_cannot_borrow_null_route(row, change):
    row.update(change)
    with pytest.raises(ValueError):
        round_guard.terminal_case(row)


@pytest.mark.parametrize('change', [
    {'shared_public':None}, {'shared_public':{'kind':'published-build'}},
    {'fusion_pair':{'arm':'RESEARCH'}}, {'research':{}}, {'case':{'id':'C'}}])
def test_frozen_profile_must_have_explicit_only_shape(row, change):
    profile = Path(row['profile'])
    profile.write_text(json.dumps({**json.loads(profile.read_text()),**change}))
    with pytest.raises(ValueError):
        round_guard.terminal_case(row)


def test_existing_record_needs_precise_launch_and_reason():
    assert tc.closed_route_outcome(SLOT, "'NoneType' object has no attribute 'get'", 'SEMANTIC_FAIL',
            'REQUIRED_BEHAVIOR_FAILED',1,1,1) == 'SEMANTIC_FAIL'
    assert tc.closed_route_outcome(SLOT, "'NoneType' object has no attribute 'get'", 'PASS',
            'ALL_EXPECTED_CELLS_MATCH',0,0,1) == 'PASS'


@pytest.mark.parametrize('n,change', [(0,'C.BASELINE'),(1,'timeout'),(2,'UNKNOWN'),(2,'BUILD_FAIL'),
    (2,'EXECUTION_FAIL'),(2,'PASS'),(3,'NATIVE_BUILD_FAIL'),(4,0),(5,0),(5,True),(4,True),
    (6,0),(6,2),(6,True)])
def test_unproven_votes_rejected(n, change):
    values=[SLOT, "'NoneType' object has no attribute 'get'", 'SEMANTIC_FAIL',
            'REQUIRED_BEHAVIOR_FAILED',1,1,1]
    values[n]=change
    with pytest.raises(ValueError):
        tc.closed_route_outcome(*values)


def test_no_empty_successor_and_no_reward_for_a_stop():
    cfg={'stopped_slot':SLOT, 'original_unit':1}
    expected=[{'case':CASE,'arm':'BASELINE'}]
    plan={'units':[dict(planning_unit=1,planning_seed_only=123,case_order=[CASE],arm_order=expected)]}
    index={'units':[dict(number=1,slots=[{**expected[0],'slot':SLOT}])]}
    with pytest.raises(ValueError,match='No never-started'):
        tc.suffix(plan,index,cfg)
    assert tc.NULL_POLICY != tc.POLICY
    assert not tc.is_build_stop({'policy':tc.NULL_POLICY})


@pytest.mark.parametrize('defect', ['launcher','profile','adapter','status','calls','terminal','other_exit','route'])
def test_proof_failure_prevents_recognizing_a_closed_score(tmp_path, row, defect, monkeypatch):
    profile = Path(row['profile'])
    row['score_assets'] = {'adapter_sha256': '1'*64}
    plan = {'files':{str(profile):tc.file_sha(profile)}, 'resources':str(profile)}
    ledger = {str(tmp_path/'run_pair.py'): tc.NULL_LAUNCHER}
    vote = dict(status='SEMANTIC_FAIL', reason='REQUIRED_BEHAVIOR_FAILED', exit_code=1, scorer_invocations=1)
    terminal = {'slots':{SLOT:{'detail':tc.NULL_DETAIL}}}
    raw = dict(status=vote['status'], reason_code=vote['reason'],adapter_sha256='1'*64)
    exit_path = tmp_path/(SLOT+'.score.exit.json')
    exit_path.write_text(json.dumps({'exit_code':1}))
    from contractedge.graph_repair.harness import ordinary_batch
    seen = []
    monkeypatch.setattr(ordinary_batch, 'require_predecessor', lambda *a,**kw: seen.append((a,kw)))
    def verify():
        return tc.explicit_evidence(row, SLOT, ledger, plan, vote, terminal, tmp_path, raw)
    assert verify() == round_guard.terminal_case(row)
    assert len(seen) == 1 and 'shared_public' not in seen[0][0][0]
    assert seen[0][1] == {'bind_run':True, 'fusion':True}
    if defect == 'launcher':
        ledger.clear()
    elif defect == 'profile':
        profile.write_text(profile.read_text()+' ')
    elif defect == 'adapter':
        raw['adapter_sha256'] = '2'*64
    elif defect == 'status':
        raw['status'] = 'PASS'
    elif defect == 'calls':
        vote['scorer_invocations'] = 2
    elif defect == 'terminal':
        terminal['slots'][SLOT]['detail'] = 'other cause'
    elif defect == 'other_exit':
        exit_path.write_text(json.dumps({'exit_code':0}))
    else:
        row['shared_public'] = {'kind':'published-build'}
    with pytest.raises(ValueError):
        verify()
    assert len(seen) == 1
