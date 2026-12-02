"""Runtime guards for staging and one authorized supplemental invocation."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
try:
    import supplemental_score_launch as launcher
finally:
    sys.path.pop(0)


def save(path,body):
    path.write_text(json.dumps(body))


@pytest.mark.parametrize('parent_mask',[0o022,0o077])
def test_child_umask_does_not_change_parent_and_files_are_accessible(tmp_path,parent_mask):
    previous=os.umask(parent_mask)
    try:
        launcher.run_with_score_umask([sys.executable,'-c','from pathlib import Path; Path("file").touch()'],
                                     cwd=tmp_path,check=True)
        assert os.umask(parent_mask)==parent_mask
    finally:
        os.umask(previous)
    assert (tmp_path/'file').stat().st_mode & 0o777==0o644


@pytest.mark.parametrize('gate_exit',[1,0,124])
def test_separate_approval_claim_and_gate_prevent_extra_calls(tmp_path,monkeypatch,gate_exit):
    os.chmod(tmp_path,0o700)
    freeze,auth,asset=[tmp_path/p for p in ('freeze.json','AUTHORIZATION.json','asset')]
    asset.write_text('synthetic')
    run=tmp_path/'fixture-run'
    score=run/'synthetic-score'
    endpoint = tmp_path / 'test_endpoint.py'
    endpoint.write_text(
        'import json, sys\nfrom pathlib import Path\n'
        'out = Path(sys.argv[1])\nout.mkdir()\n'
        '(out / "score.json").write_text(' + repr(json.dumps({'case_id':'synthetic',
            'patch_sha256':launcher.digest(asset), 'status':'PASS',
            'reason_code':'ALL_EXPECTED_CELLS_MATCH'})) + ')\n')
    plan={'status':'PREPARED_NOT_AUTHORIZED','run_id':'fixture-run','patch_sha256':launcher.digest(asset),'files':{str(asset):launcher.digest(asset)},
          'output':str(run),'argv':[sys.executable,str(endpoint),str(score)],'case_id':'synthetic',
          'scratch_root':str(tmp_path),'permission_probe':'synthetic-probe'}
    save(freeze,plan)
    started=[]
    def fixture(argv,**_kwargs):
        started.append(argv[1])
        assert argv[1]=='synthetic-probe'
        if gate_exit==124:
            raise subprocess.TimeoutExpired(argv,240)
        return subprocess.CompletedProcess(argv,gate_exit)
    monkeypatch.setattr(launcher,'run_with_score_umask',fixture)
    monkeypatch.setattr(launcher,'verify_resources',lambda _plan:None)
    save(auth,{'status':'PENDING'})
    with pytest.raises(ValueError,match='separate explicit approval'):
        launcher.execute(freeze,auth)
    assert not run.exists() and not started
    save(auth,{'status':'AUTHORIZED_SUPPLEMENTAL_SCORE_ONCE','freeze_sha256':launcher.digest(freeze),
               'run_id':plan['run_id'],'patch_sha256':plan['patch_sha256'],'max_calls':1,'source':'synthetic-test'})
    assert launcher.execute(freeze,auth)==gate_exit
    assert started == ['synthetic-probe']
    assert (run/'SCORER_STARTED.json').exists() == (gate_exit==0)
    result=launcher.read(run/'RESULT.json')
    assert result['scorer_invocations']==(gate_exit==0)
    with pytest.raises(ValueError,match='single-use'):
        launcher.execute(freeze,auth)
