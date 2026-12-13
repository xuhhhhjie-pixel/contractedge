"""A scored candidate build failure is terminal for that arm, never a behavioral vote."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import technical_stop_continuation as protocol
from contractedge.graph_repair.harness import ordinary_batch


def result():
    raw = dict(case_id='C', patch_sha256='1'*64, adapter_sha256='2'*64, cells=[],
               status='BUILD_FAIL', reason_code='CANDIDATE_BRIDGE_BUILD_FAILED')
    receipt = dict(status=raw['status'], reason=raw['reason_code'], exit_code=1,
                   scorer_invocations=1, patch_sha256=raw['patch_sha256'])
    return raw, receipt


def view(raw, record, contract=None):
    return protocol.build_outcome(raw, record, case='C', patch='1'*64,
                                  adapter='2'*64, contract=contract)


def test_explicit_closed_build_contract_does_not_change_old_admission():
    raw, record = result()
    assert view(raw, record) == 'CANDIDATE_BRIDGE_BUILD_FAILED'
    assert (raw['status'], raw['reason_code']) not in ordinary_batch.SCORE_OUTCOMES
    assert not protocol.is_build_stop({'policy': protocol.POLICY})
    assert not protocol.is_build_stop({'policy': protocol.RESOURCE_POLICY})
    assert protocol.is_build_stop({'policy': 'scored-build-stop-v1'})


@pytest.mark.parametrize('field,value', [
    ('case_id','D'), ('adapter_sha256','0'*64), ('patch_sha256','4'*64),
    ('status','SEMANTIC_FAIL'), ('status','PASS'), ('status','EXECUTION_FAIL'),
    ('reason_code','BUILD_LAUNCH_FAILED'), ('reason_code','CANDIDATE_PROCESS_FAILED'),
    ('reason_code','NATIVE_BUILD_FAIL'), ('reason_code','INFRA_ERROR'),
    ('cells',[{'status':'PASS'}])])
def test_incomplete_foreign_or_non_candidate_build_does_not_admit(field,value):
    raw, record = result()
    raw[field] = value
    if field == 'reason_code':
        record['reason'] = value
    with pytest.raises(ValueError):
        view(raw, record)


@pytest.mark.parametrize('field,value', [
    ('status','NOT_SCORED'), ('status','SEMANTIC_FAIL'), ('reason','CANDIDATE_BUILD_FAILED'),
    ('patch_sha256','3'*64), ('scorer_invocations',True), ('scorer_invocations',0),
    ('scorer_invocations',2), ('exit_code',True), ('exit_code',0), ('exit_code',124)])
def test_real_result_and_invocation_required(field,value):
    raw, record = result()
    record[field] = value
    with pytest.raises(ValueError):
        view(raw, record)


def test_native_score_needs_the_locked_native_contract_and_patch():
    from contractedge.graph_repair.harness import native_score_result as native
    raw, record = result()
    raw.update(schema_version=native.CONTRACT, submitted_patch_sha256=raw['patch_sha256'],
               protocol_binding={'adapter_sha256':'2'*64}, native_outcome='BUILD_FAIL', passed=False)
    del raw['adapter_sha256'], raw['reason_code']
    record['reason'] = 'NATIVE_BUILD_FAIL'
    assert view(raw, record, native.CONTRACT) == 'NATIVE_BUILD_FAIL'
    with pytest.raises(ValueError):
        view(raw, record)
    with pytest.raises(ValueError):
        view(dict(raw, submitted_patch_sha256='d'*64), record, native.CONTRACT)


def test_original_build_prefix_never_appears_in_the_suffix():
    prior = {'units':[]}
    sel = {'units':[]}
    for i, names in enumerate((['A', 'B'], ['C', 'D'], ['E','F']),1):
        arms = [{'case':name,'arm':'BASELINE'} for name in names]
        prior['units'].append(dict(number=i,slots=[dict(a,slot=a['case']+'.BASELINE') for a in arms]))
        sel['units'].append(dict(planning_unit=i,planning_seed_only=100+i,case_order=names,arm_order=arms))
    cfg = dict(policy=protocol.BUILD_POLICY,original_unit=1,stopped_slot='B.BASELINE')
    tail = protocol.suffix(sel, prior, cfg)
    assert [(u['case_order'],u['planning_seed_only']) for u in tail] == [(['C','D'],102),(['E','F'],103)]
    assert protocol.suffix(sel,prior,dict(cfg,stopped_slot='A.BASELINE'))[0]['case_order']==['B']
    with pytest.raises(ValueError,match='No never-started'):
        protocol.suffix(sel,prior,dict(cfg,original_unit=3,stopped_slot='F.BASELINE'))


def test_proof_cannot_pose_as_an_outage_or_a_score_recovery(tmp_path):
    from contractedge.dataset.benchmark import file_sha
    selection=tmp_path/'SELECTION.json'
    selection.write_text('{"mode":"baseline"}')
    old=tmp_path/'ROUND.json'
    old.write_text(json.dumps({'mode':'baseline','selection_sha256':file_sha(selection)}))
    cfg=dict(policy=protocol.BUILD_POLICY,original_root=str(tmp_path),original_round_sha256=file_sha(old),
             original_unit=1, stopped_slot='C.BASELINE', stop_path=str(tmp_path/'stop'),stop_sha256='d'*64)
    assert protocol.old_context(cfg)[0]==tmp_path
    for wrong in (dict(cfg,policy=protocol.POLICY),dict(cfg,policy=protocol.RESOURCE_POLICY),
                  dict(cfg,closure_path='x'),dict(cfg,journal_path='y'),dict(cfg,policy='anything')):
        with pytest.raises(ValueError,match='configuration'):
            protocol.old_context(wrong)




def test_dry_selection_build_needs_no_docker_incident(tmp_path, monkeypatch):
    import sys
    import run_pair
    emitted={}
    monkeypatch.setattr(run_pair,'write_exact',lambda p,r: (p.write_text(json.dumps(r)),emitted.update({p:r})))
    monkeypatch.setattr(protocol,'old_context',lambda cfg:(tmp_path,{},{}))
    monkeypatch.setattr(protocol,'verify_stop',lambda *args:{'state':'CLOSED_CANDIDATE_BUILD_STOP'})
    monkeypatch.setattr(protocol,'suffix',lambda *args:['only-the-pending-slots'])
    out=tmp_path/'fresh.json'
    argv=['prepare','--original-root',str(tmp_path),'--original-unit','1',
          '--original-round-sha256','a'*64,'--stopped-slot','B.BASELINE','--out',str(out)]
    monkeypatch.setattr(sys,'argv',argv+['--scored-build'])
    protocol.main()
    sel=emitted[out]
    assert sel['resource_wait_policy']=='resource-admission-wait-v1'
    assert sel['units']==['only-the-pending-slots']
    cfg=sel[protocol.KEY]
    assert cfg['policy']==protocol.BUILD_POLICY
    assert set(cfg)=={'policy','stop_path','stop_sha256','stopped_slot','original_unit',
                      'original_root','original_round_sha256'}
    for extra in ([], ['--scored-build','--journal-path',str(tmp_path)],
                  ['--scored-build','--docker-error-path',str(tmp_path)]):
        monkeypatch.setattr(sys,'argv',argv+extra)
        with pytest.raises(SystemExit):
            protocol.main()
