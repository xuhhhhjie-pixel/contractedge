"""No real score case or evaluator is used in these tests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import supplemental_score_launch as launch
import recovery_score_gate as gate


def test_distinct_authorization_and_ordinary_entry_refuses(tmp_path):
    freeze = tmp_path / 'FREEZE.json'
    plan = {'status': gate.FREEZE_STATUS, 'run_id': 'recovery-test', 'patch_sha256': 'fixture-patch',
            'slot': 'CE-LOCAL-SCORE-FIXTURE.BASELINE'}
    freeze.write_text(json.dumps(plan))
    approval = freeze.with_name('AUTHORIZATION.json')
    identity = hashlib.sha256(freeze.read_bytes()).hexdigest()
    approval.write_text(json.dumps({**launch.approval_binding(plan, identity), 'source': 'synthetic'}))
    assert launch.validated_approval(freeze, approval, recovery=True)[0] == plan
    with pytest.raises(ValueError, match='Wrong supplemental freeze'):
        launch.validated_approval(freeze, approval)
    wrong = json.loads(approval.read_bytes())
    wrong['patch_sha256'] = 'foreign'
    approval.write_text(json.dumps(wrong))
    with pytest.raises(ValueError, match='explicit approval'):
        launch.validated_approval(freeze, approval, recovery=True)


def test_exclusive_original_claim_survives_interruption_and_new_id(tmp_path):
    registry = tmp_path / 'registry'
    registry.mkdir(mode=0o700)
    base = {'original_score_id': 'score-original', 'original_round_sha256': 'a'*64}
    def claim(i):
        try:
            gate.claim_once(registry, {**base, 'run_id': f'recovery-{i}'}, {'freeze_sha256': str(i)})
        except FileExistsError:
            return False
        return True
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(claim, range(8))) == 1
    assert not claim(20)
    stored = list(registry.iterdir())
    assert len(stored) == 1 and json.loads(stored[0].read_bytes())['original_score_id'] == 'score-original'


@pytest.mark.parametrize('state', ['CLAIM.json','INVOCATION.json','SCORER_STARTED.json','RESULT.json'])
def test_original_score_directory_fails_closed(tmp_path, state):
    batch = tmp_path/'unit'/'batch'
    batch.mkdir(parents=True)
    score = batch/'score-original'
    score.mkdir()
    (score/state).write_text('{}')
    with pytest.raises(ValueError, match='Original score'):
        gate.no_original_score(batch, 'case.BASELINE', score, None)


def test_cross_candidate_and_tampered_receipt_are_outside_scope():
    scopes = gate.read(gate.SCOPE)
    assert set(scopes) == {'R3-KUBESPAWNER-654.BASELINE', 'R3-YTT-550.BASELINE', 'RW-CAND-067.BASELINE'}
    for slot, first in scopes.items():
        plan = {**first,'slot':slot,'original_round_sha256':first['round_sha256'],
                'reference_live_run':first['original_live_id']}
        assert gate.registered(plan)==first
        for other, second in scopes.items():
            if other == slot:
                continue
            for change in ('patch_sha256','qualification_receipt_sha256','candidate_tree','original_score_id'):
                with pytest.raises(ValueError,match='outside'):
                    gate.registered({**plan,change:second[change]})



@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    """Exercise the real launch and journal against a local JSON-only scorer."""
    freeze=tmp_path/'FREEZE.json'
    score=tmp_path/'scores'/'score-recovery'
    score.parent.mkdir(mode=0o700)
    scratch=tmp_path/'scratch'
    scratch.mkdir(mode=0o700)
    registry=tmp_path/'registry'
    registry.mkdir(mode=0o700)
    substitute=tmp_path/'substitute.py'
    substitute.write_text("""
import json
from pathlib import Path
import sys
status, reason, code, path = sys.argv[1:]
out = Path(path)
out.mkdir()
(out/'score.json').write_text(json.dumps(dict(status=status,reason_code=reason,patch_sha256='test-patch',
                                            case_id='SYNTHETIC-RECOVERY')))
raise SystemExit(int(code))
""")
    plan={'status':gate.FREEZE_STATUS,'run_id':score.name,'slot':'SYNTHETIC-RECOVERY.BASELINE',
          'case_id':'SYNTHETIC-RECOVERY','patch_sha256':'test-patch','registry':str(registry),
          'original_score_id':'score-original','original_round_sha256':'a'*64,
          'scratch_root':str(scratch),'output':str(score),'files':{}}
    def install_outcome(status, reason, code):
        plan['argv']=[sys.executable,str(substitute),status,reason,str(code),str(score/'independent-score')]
        freeze.write_text(json.dumps(plan))
        approval=freeze.with_name('AUTHORIZATION.json')
        approval.write_text(json.dumps({**launch.approval_binding(plan,launch.digest(freeze)),
                                        'source':'synthetic test authority'}))
        return approval
    def identity(_plan, _freeze, *, claimed=None):
        path=gate.claim_path(registry,plan)
        if claimed is None and path.exists():
            raise FileExistsError('Original recovery already claimed')
        if claimed is not None:
            assert json.loads(path.read_bytes())['freeze_sha256']==claimed['freeze_sha256']
    def permission(_plan, _freeze, evidence):
        (evidence/'preflight.stdout').write_text('synthetic permission verified\n')
        (evidence/'preflight.stderr').touch()
    monkeypatch.setattr(gate,'verify',identity)
    monkeypatch.setattr(launch,'verify_resources',lambda plan:None)
    monkeypatch.setattr(launch,'recovery_permission_check',permission)
    return freeze, plan, install_outcome


@pytest.mark.parametrize(('status','reason','exit_code'), [
    ('PASS','ALL_EXPECTED_CELLS_MATCH',0),('SEMANTIC_FAIL','REQUIRED_BEHAVIOR_FAILED',1),
    ('BUILD_FAIL','CANDIDATE_BRIDGE_BUILD_FAILED',1),
])
def test_synthetic_result_is_preserved_and_cannot_repeat(synthetic,status,reason,exit_code):
    freeze,plan,install=synthetic
    approval=install(status,reason,exit_code)
    assert launch.execute(freeze,approval,recovery=True)==exit_code
    score=Path(plan['output'])
    result=json.loads((score/'RESULT.json').read_bytes())
    assert (result['status'],result['reason'],result['scorer_invocations'])==(status,reason,1)
    assert (score/'SCORER_STARTED.json').is_file()
    with pytest.raises(FileExistsError):
        launch.execute(freeze,approval,recovery=True)


def test_permission_failure_leaves_both_claims_empty(synthetic, monkeypatch):
    freeze,plan,install=synthetic
    approval=install('PASS','ALL_EXPECTED_CELLS_MATCH',0)
    def denied(*args):
        raise ValueError('permission denied')
    monkeypatch.setattr(launch,'recovery_permission_check',denied)
    with pytest.raises(ValueError,match='permission denied'):
        launch.execute(freeze,approval,recovery=True)
    assert not Path(plan['output']).exists() and not list(Path(plan['registry']).iterdir())


def test_interruption_after_claim_leaves_manual_investigation_only(synthetic, monkeypatch):
    freeze,plan,install=synthetic
    approval=install('PASS','ALL_EXPECTED_CELLS_MATCH',0)
    def interrupted(*args):
        raise KeyboardInterrupt()
    monkeypatch.setattr(launch,'invoke_scorer',interrupted)
    with pytest.raises(KeyboardInterrupt):
        launch.execute(freeze,approval,recovery=True)
    assert (Path(plan['output'])/'CLAIM.json').is_file()
    assert not (Path(plan['output'])/'RESULT.json').exists()
    with pytest.raises(FileExistsError):
        launch.execute(freeze,approval,recovery=True)
