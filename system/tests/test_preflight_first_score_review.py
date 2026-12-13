"""Engineering proof for a preflight stage with a prior claim and zero scorer starts."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import review_preflight_score_recovery as review


def write(path, data):
    path.write_text(json.dumps(data))


@pytest.fixture
def terminal_score(tmp_path):
    claim = {'freeze_sha256':'a'*64,'approval_sha256':'b'*64,'max_score_invocations':1}
    write(tmp_path / 'CLAIM.json',claim)
    write(tmp_path / 'RESULT.json',{'status':'PREFLIGHT_FAILED','exit_code':1,'scorer_invocations':0})
    (tmp_path/'preflight.stdout').write_text('arm engineering stdout')
    (tmp_path/'preflight.stderr').write_text('arm engineering stderr')
    return tmp_path, claim


def test_zero_invocation_requires_a_reconciled_prior_claim(terminal_score):
    score, claim = terminal_score
    assert set(review.zero_score_result(score, claim, 1)) == review.SCORE_FILES
    with pytest.raises(ValueError, match='claim differs'):
        review.zero_score_result(score, {**claim,'approval_sha256':'c'*64}, 1)


@pytest.mark.parametrize('name', ['INVOCATION.json', 'SCORER_STARTED.json', 'independent-score',
                                 'score.stdout', 'score.stderr', 'partial.json'])
def test_partial_or_unknown_attempt_is_refused(terminal_score, name):
    score, claim = terminal_score
    (score/name).touch()
    with pytest.raises(ValueError, match='partial attempt'):
        review.zero_score_result(score, claim, 1)


@pytest.mark.parametrize('status, count, result_exit, launcher_exit',[
    ('PASS', 1, 0, 0), ('BUILD_FAIL',1,1,1), ('PREFLIGHT_FAILED',1,1,1),
    ('PREFLIGHT_FAILED',False,1,1), ('PREFLIGHT_FAILED',0,124,1), ('PREFLIGHT_FAILED',0,1,-15),
])
def test_scored_interrupted_or_inconsistent_result_is_refused(terminal_score, status, count, result_exit, launcher_exit):
    score, claim = terminal_score
    write(score/'RESULT.json',{'status':status,'scorer_invocations':count,'exit_code':result_exit})
    with pytest.raises(ValueError):
        review.zero_score_result(score, claim, launcher_exit)


def test_receipt_links_are_refused(terminal_score):
    score, claim = terminal_score
    log = score/'preflight.stderr'
    log.unlink()
    log.symlink_to(score/'preflight.stdout')
    with pytest.raises(ValueError, match='indirect'):
        review.zero_score_result(score, claim, 1)


def test_specific_helm_failure_identity_and_scope(tmp_path):
    pin = 'sha256:' + 'c'*64
    image = 'alpine/helm@' + pin
    plan = {'images':{pin:pin},'baseline_tree':'broken','candidate_tree':'sealed','patch_sha256':'patch'}
    summary = [{'stage':'A','git_tree':'broken'},
               {'stage':'B/C','git_trees':{'B':'sealed','C':'sealed'},'patch_sha256':'patch'},
               {'stage':'container_access','argv':['docker','run',image,'sh','-c','probe'],
                'exit_code':1,'timed_out':False,'output_limited':False,'scorer_invocations':0,'official_case_builds':0,
                'container_stderr':'Error: unknown command "sh" for "helm"'}]
    p = tmp_path/'preflight.stdout'
    def attest(records, **overlay):
        p.write_text('\n'.join(map(json.dumps, records)))
        return review.helm_probe_failure(p, {**plan, **overlay})
    assert attest(summary)['image'] == image
    for overlay in ({'images':{}},{'candidate_tree':'other'},{'patch_sha256':'other'}):
        with pytest.raises(ValueError, match='not the fixed'):
            attest(summary, **overlay)
    with pytest.raises(ValueError, match='incomplete'):
        attest(summary[:-1])
    for change in ({'container_stderr':'Permission denied'},{'timed_out':True}):
        with pytest.raises(ValueError, match='not the fixed'):
            attest([*summary[:-1], {**summary[-1], **change}])


def test_existing_or_dangling_recovery_claim_is_refused(tmp_path):
    path = tmp_path / 'intent.json'
    review.require_absent(path)
    path.symlink_to(tmp_path/'missing')
    with pytest.raises(ValueError, match='prior scoring or recovery'):
        review.require_absent(path)
