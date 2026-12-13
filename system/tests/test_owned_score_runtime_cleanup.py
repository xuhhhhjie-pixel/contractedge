from pathlib import Path
import json
from subprocess import CompletedProcess

import pytest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))

from owned_score_runtime_cleanup import cleanup, inspect as inspect_owned


@pytest.fixture
def scope(tmp_path):
    token='1'*32
    patch='2'*64
    cid='3'*64
    image='sha256:'+'4'*64
    name='ce-score-'+token
    marker=tmp_path/'owned-container-candidate.json'
    marker.write_text(json.dumps({'token':token,'name':name,'role':'candidate','patch_sha256':patch,
                                  'image_id':image,'image_ref':'fixture@'+image}))
    row={'Name':'/'+name,'Id':cid,'Image':image,'Config':{'Labels':{'ce.score.token':token,
                        'ce.score.role':'candidate','ce.score.patch_sha256':patch}}}
    return marker,row


def docker_fixture(row, failure=None):
    calls=[]
    alive=True

    def invoke(*args):
        nonlocal alive
        calls.append(args)
        if args[1]=='rm':
            assert args[-1]==row['Id']
            alive=False
            return CompletedProcess(args,0,'','')
        if failure:
            return CompletedProcess(args,1,'',failure)
        if alive:
            return CompletedProcess(args,0,json.dumps([row]),'')
        return CompletedProcess(args,1,'',f'Error: No such container: {args[-1]}')
    return calls,invoke


def test_can_close_partial_launch_before_cid_write(scope):
    marker,row=scope
    calls,invoke=docker_fixture(row)
    outcome=cleanup(marker,invoke)
    assert outcome['status']=='REMOVED_EXACT_OWNED_CONTAINER'
    assert outcome['container_id']==row['Id']
    assert [c[1] for c in calls]==['inspect','rm','inspect','inspect']


@pytest.mark.parametrize('failure',['transport unavailable','permission denied','Error: No such container: other'])
def test_unknown_docker_failure_does_not_assert_absence(scope,failure):
    marker,row=scope
    calls,invoke=docker_fixture(row,failure)
    with pytest.raises(ValueError,match='without proving absence'):
        cleanup(marker,invoke)
    assert len(calls)==1


def test_refuses_wrong_owner_and_wrong_cid(scope):
    marker,row=scope
    row['Config']['Labels']['ce.score.token']='0'*32
    calls,invoke=docker_fixture(row)
    with pytest.raises(ValueError,match='not match'):
        cleanup(marker,invoke)
    assert len(calls)==1
    marker.with_suffix('.cid').write_text('9'*64)
    calls,invoke=docker_fixture(row)
    with pytest.raises(ValueError,match='not match'):
        cleanup(marker,invoke)
    assert len(calls)==1


def test_absent_name_cannot_hide_a_container_with_the_same_cid(scope):
    marker,row=scope
    marker.with_suffix('.cid').write_text(row['Id'])

    def invoke(*args):
        if args[-1] == row['Id']:
            return CompletedProcess(args,0,json.dumps([row]),'')
        return CompletedProcess(args,1,'',f'Error: No such container: {args[-1]}')

    with pytest.raises(ValueError,match='losing its registered name'):
        cleanup(marker,invoke)


@pytest.mark.parametrize("stdout", ["", "\n", "[]\n"])
def test_inspect_exact_not_found(stdout):
    def invoke(*args):
        error = f"Error response from daemon: No such container: {args[-1]}\n"
        return CompletedProcess(args, 1, stdout, error)

    assert inspect_owned("one", invoke) is None


@pytest.mark.parametrize("code,stdout,stderr", [
    (1, "[]", "Error: No such container: other"),
    (1, "{}", "Error: No such container: one"),
    (1, "[{}]", "Error: No such container: one"),
    (2, "[]", "Error: No such container: one"),
    (1, "[]", "Error: No such container: one\ntransport error"),
    (1, "[]", "Daemon unavailable"),
    (0, "[]", ""),
    (1, "[]", ""),
    (1, "[]\n[]", "Error: No such container: one"),
])
def test_inspect_requires_unambiguous_absence(code, stdout, stderr):
    def invoke(*args):
        return CompletedProcess(args, code, stdout, stderr)

    with pytest.raises(ValueError):
        inspect_owned("one", invoke)
