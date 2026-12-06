"""The local exception policy must be an explicit, narrow opt-in."""
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest

from contractedge.graph_repair.harness.common_entry import current_tree
from contractedge.graph_repair.harness import delivery_isolation as isolation


# CPython 3.10 compiled the fixture module below at /testbed/mod.py with
# py_compile.PycInvalidationMode.CHECKED_HASH. Use those exact cache bytes
# on newer test interpreters so the accepted vocabulary stays frozen.
CPYTHON_310_CACHE = bytes.fromhex(
    '6f0d0d0a0300000079cf0bff19676abde30000000000000000000000'
    '00000000000200000040000000730c0000006400640184005a006402'
    '53002903630000000000000000000000000000000001000000430000'
    '0073040000006401530029024ee92a000000a9007202000000720200'
    '00007202000000fa0f2f746573746265642f6d6f642e7079da016601'
    '0000007302000000040172040000004e290172040000007202000000'
    '720200000072020000007203000000da083c6d6f64756c653e010000'
    '0073020000000c00'
)


@pytest.fixture
def trees(tmp_path):
    candidate, replay, out = [tmp_path/name for name in ('candidate','replay','out')]
    candidate.mkdir()
    out.mkdir()
    (candidate/'.gitignore').write_text('__pycache__/\n*.yaml\n')
    (candidate/'mod.py').write_text('def f():\n    return 42\n')
    subprocess.run(['git','init','-q',candidate],check=True)
    subprocess.run(['git','-C',candidate,'add','.'],check=True)
    subprocess.run(['git','-C',candidate,'-c','user.name=Test','-c','user.email=test@localhost',
                    'commit','-qm','public fixture'],check=True)
    shutil.copytree(candidate,replay)
    base=subprocess.check_output(['git','-C',candidate,'rev-parse','HEAD'],text=True).strip()
    deadline=time.monotonic()+60
    index=out/'index'
    current_tree(candidate,index,base,deadline)
    pyc = candidate/'__pycache__/mod.cpython-310.pyc'
    pyc.parent.mkdir()
    pyc.write_bytes(CPYTHON_310_CACHE)
    pyc.chmod(0o644)
    return candidate,replay,index,pyc,deadline


def test_type_does_not_depend_on_case_or_git_ignore_alone(trees):
    candidate,replay,index,pyc,deadline=trees
    policy={'allowed_paths':['*.py'],'forbidden_paths':[]}
    record=isolation.classify(candidate,replay,index,policy,deadline)
    assert record['type']==isolation.CACHE_ONLY
    assert record['files'][pyc.relative_to(candidate).as_posix()]['source']=='mod.py'
    assert pyc.is_file()
    unsupported = pyc.with_name('mod.cpython-312.pyc')
    pyc.rename(unsupported)
    assert isolation.classify(candidate,replay,index,policy,deadline) is None
    unsupported.rename(pyc)
    (candidate/'config.yaml').write_text('a: evidence\n')
    assert isolation.classify(candidate,replay,index,policy,deadline) is None


@pytest.mark.parametrize('damage',['changed_source','symlink','hardlink','forbidden','fake','foreign_mode'])
def test_type_rejects_unconfined_or_unproved_differences(trees,damage):
    candidate,replay,index,pyc,deadline=trees
    policy={'allowed_paths':['*.py'],'forbidden_paths':[]}
    if damage=='changed_source':
        (candidate/'mod.py').write_text('raise RuntimeError\n')
    elif damage=='symlink':
        pyc.unlink()
        pyc.symlink_to(replay/'mod.py')
    elif damage=='hardlink':
        (pyc.parent/'copy').hardlink_to(pyc)
    elif damage=='forbidden':
        policy['forbidden_paths'].append('__pycache__/*')
    elif damage=='fake':
        pyc.write_bytes(b'this is not cache')
    elif damage=='foreign_mode':
        (candidate/'mod.py').chmod(0o600)
    assert isolation.classify(candidate,replay,index,policy,deadline) is None


@pytest.mark.skipif(os.environ.get('CE_TEST_SCORE_HANDOFF')!='1',
                    reason='explicit rootless Docker score substitute and controller qualification')
def test_real_isolation_gates_and_same_candidate_recovery(tmp_path, monkeypatch):
    import json
    import sys
    import tempfile
    from hashlib import sha256

    from contractedge.dataset.benchmark import file_sha
    from contractedge.graph_repair.harness import ordinary_batch
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from tests.fixtures.score_handoff_fixture import LABELS, POLICY, SOURCE_TEXT, SYSTEM, TOOLS, start
    import round_guard
    from recover_delivery import exclusive_activity
    from run_pair import score_sealed_slot, stage, write_exact

    scratch=tmp_path/'scratch'
    scratch.mkdir(mode=0o700)
    for name in ('TMPDIR','TMP','TEMP'):
        monkeypatch.setenv(name,str(scratch))
    monkeypatch.setattr(tempfile,'tempdir',str(scratch))
    first,freeze,_ = start(tmp_path/'unit-01','python-residue')
    second,after,_ = start(tmp_path/'unit-02','pass')
    units=[]
    for i,p in enumerate((freeze,after),1):
        plan=isolation.read(p)
        marker={'root':str(tmp_path),'number':i,'delivery_policy':isolation.POLICY}
        plan['round_unit']=marker
        plan['scratch_root']=str(scratch)
        for entry in plan['slots'].values():
            entry['argv']=['fixture','--public',str(p.parent.parent/'public'),'--tools',str(TOOLS)]
            profile=Path(entry['slot']['profile'])
            profile.write_text(json.dumps({**isolation.read(profile),'round_unit':marker}))
            plan['files'][str(profile)]=file_sha(profile)
        p.write_text(json.dumps(plan))
        units.append({'number':i,'freeze_sha256':file_sha(p),'slots':round_guard.slot_identities(plan)})
    (tmp_path/'SELECTION.json').write_text('{}')
    round_path=tmp_path/'ROUND.json'
    round_path.write_text(json.dumps({'schema':round_guard.SCHEMA,'selection_sha256':file_sha(tmp_path/'SELECTION.json'),
        'system_commit':subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True).strip(),
        'dataset':plan['dataset'],'implementation_sha256':plan['implementation_sha256'],
        'delivery_policy':isolation.POLICY,'max_isolated_cache_failures':1,
        'round_peak':{str(tmp_path.stat().st_dev):{'bytes':16*1024*1024,'inodes':100}},
        'units':units}))
    round_sha=file_sha(round_path)
    scope={'round_digest':round_sha,'unit_digest':file_sha(freeze),'qualification':True}
    round_guard.exclusive_claim(first.parent/round_guard.CLAIM,write_exact,file_sha(freeze),round_sha,'synthetic')
    with pytest.raises(FileExistsError):
        round_guard.exclusive_claim(first.parent/round_guard.CLAIM,write_exact,file_sha(freeze),round_sha,'second')
    with exclusive_activity(tmp_path):
        with pytest.raises(BlockingIOError):
            with exclusive_activity(tmp_path):
                pytest.fail('concurrent recovery or Live entered')
    frozen=isolation.read(freeze)
    first_slot, next_slot=(frozen['slots'][x]['slot'] for x in LABELS)
    case_live=Path(first_slot['live_out'])
    log=first.parent/'logs'
    log.mkdir()
    invoke=[sys.executable,'-c',
            'from pathlib import Path; from tests.fixtures.score_handoff_fixture import supervise; '
            'import sys; sys.exit(supervise(Path(sys.argv[1]),sys.argv[2],sys.argv[3]))']
    assert stage(log,LABELS[0],'live',[*invoke,str(first),'python-residue',LABELS[0]])[0]==2
    assert not (case_live/'candidate.patch').exists()
    assert not Path(first_slot['score_out']).exists()
    assert not (log/f'{LABELS[0]}.completion.json').exists()
    profile=Path(next_slot['profile'])

    def same_unit():
        return ordinary_batch.check(isolation.read(profile),profile,Path(next_slot['live_out']),**scope)

    def next_unit():
        return round_guard.verify(isolation.read(after),second,file_sha(after),round_sha,
                                  qualification=True,resources=False)

    def attest(**kwargs):
        return isolation.register(first,LABELS[0],first_slot,**{**scope,**kwargs})

    with pytest.raises(ValueError,match='did not close cleanly'):
        same_unit()
    absent=case_live/'score-intentionally-not-created'
    assert not absent.exists()
    result_path=case_live/'result.json'
    residual=isolation.read(result_path)['delivery']['local_failure']['classification']
    source=Path(isolation.read(case_live/'candidate/workspace.json')['source_root'])
    cache=source/next(iter(residual['files']))
    variants = [
        (case_live/'money.json',lambda x:x.update(calls=[{'status':'RESERVED'}]),'settlement'),
        (case_live/'writer_closure.json',lambda x:x.update(remaining=['still writing']),'writer stop'),
        (result_path,lambda x:x['delivery']['local_failure'].update(candidate_tree='foreign'),'Candidate'),
    ]
    for path,mutate,message in variants:
        saved=path.read_bytes()
        data=json.loads(saved)
        mutate(data)
        path.write_text(json.dumps(data))
        try:
            with pytest.raises(ValueError,match=message):
                attest()
        finally:
            path.write_bytes(saved)
    with pytest.raises(ValueError,match='Wrong isolation round'):
        attest(round_digest='foreign')
    score=Path(first_slot['score_out'])
    score.mkdir()
    (score/'INVOCATION.json').touch()
    with pytest.raises(ValueError,match='Scoring state'):
        attest()
    (score/'INVOCATION.json').unlink()
    score.rmdir()

    record=attest()
    assert record['status']==isolation.STATUS and record['behavior']=='UNKNOWN' and record['score_state']=='NEVER_STARTED'
    assert record['retained']['physical_bytes']>0 and record['retained']['inodes']>0
    assert same_unit()['status']=='PASS'
    with pytest.raises(FileExistsError):
        attest()
    receipt=isolation.receipt_path(first,LABELS[0])
    seal_bytes=receipt.read_bytes()
    for mutation in ({'accounting':{}},{'unit_sha256':'foreign'},{'round_sha256':'foreign'}):
        receipt.write_text(json.dumps({**json.loads(seal_bytes),**mutation}))
        with pytest.raises(ValueError,match='does not match'):
            same_unit()
        receipt.write_bytes(seal_bytes)
    with pytest.raises(ValueError,match='predecessor'):
        next_unit()

    original_cache=cache.read_bytes()
    original_tree=source_tree_sha(source)
    output=first/'recoveries'/LABELS[0]
    authorization=tmp_path/'QUALIFICATION_AUTH.json'
    from live import source_id
    authorization.write_text(json.dumps({'status':'AUTHORIZED_OFFLINE_RECOVERY','round_sha256':round_sha,
        'unit_sha256':file_sha(freeze),'slot':LABELS[0],'receipt_sha256':file_sha(receipt),
        'implementation_sha256':source_id(),'qualification_only':True,
        'scope':'RECOVERY_COPY_NO_PROVIDER_NO_SCORE','source':SOURCE_TEXT}))
    recovery=[sys.executable,str(SYSTEM/'release/recover_delivery.py'),'--batch',str(first),
              '--authorization',str(authorization),'--round-sha256',round_sha,
              '--freeze',file_sha(freeze),'--slot',LABELS[0],'--qualification']
    returned=subprocess.run(recovery,capture_output=True,text=True)
    assert returned.returncode==0,returned.stderr
    recovered=isolation.read(output/'RECOVERED_DELIVERY.json')
    reservation=isolation.read(output/'RECOVERY_CLAIM.json')
    assert reservation['resource_floor'][str(tmp_path.stat().st_dev)]['bytes']>16*1024*1024
    duplicate=subprocess.run(recovery,capture_output=True,text=True)
    assert duplicate.returncode and 'FileExistsError' in duplicate.stderr
    assert recovered['patch_sha256']==record['failure']['patch_sha256']
    assert source_tree_sha(source)==original_tree and cache.read_bytes()==original_cache
    assert file_sha(Path(recovered['patch']))==sha256((case_live/'candidate.pending.patch').read_bytes()).hexdigest()
    assert isolation.verify(first,LABELS[0],first_slot,**scope)==record
    assert not (case_live/'delivery.json').exists() and not score.exists()
    assert stage(log,LABELS[1],'live',[*invoke,str(first),'pass',LABELS[1]])[0]==0
    assert score_sealed_slot(first,log,file_sha(freeze),LABELS[1],SOURCE_TEXT,
                             qualification=True)['score']['status']=='PASS'
    assert next_unit()['delivery_policy']==isolation.POLICY
