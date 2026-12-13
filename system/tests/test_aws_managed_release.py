from pathlib import Path
from hashlib import sha256
import json
import os

import pytest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))

from aws_managed_release import PROTECTED_FLAGS, owned_command

IMAGE = 'candidate@sha256:'+'1'*64
ORACLE = 'oracle@sha256:'+'2'*64
ID = 'sha256:'+'3'*64


@pytest.fixture
def scope(tmp_path):
    workspace=tmp_path/'workspace'
    workspace.mkdir()
    seed=tmp_path/'go'
    seed.mkdir()
    oracle_root=tmp_path/'issuer'
    oracle_root.mkdir()
    evaluator=oracle_root/'verify.py'
    evaluator.write_text('fixture evaluator')
    projection=tmp_path/'evaluator-mount'
    projection.mkdir()
    (projection/'verify.py').write_bytes(evaluator.read_bytes())
    observation=workspace/'log'
    observation.touch()
    spec={'reference':IMAGE,'image_id':ID,'limits':{'cpus':2},'mounts':['/work','/gomod'],
          'additional_flags':['--env=GOPROXY=off']}
    roles={'selection':spec,'candidate':spec,'evaluator':{**spec,'reference':ORACLE,'limits':{'cpus':0.25},
           'mounts':['/evaluator','/observation.log'],'additional_flags':[]}}
    data={'runtime':roles,'patch_sha256':'b'*64,'selection_argv':['go','list'],
          'candidate_argv_prefix':['go','test'],'evaluator_directory':str(oracle_root),
          'evaluator_sha256':sha256(evaluator.read_bytes()).hexdigest()}
    (tmp_path/'RUNTIME_SCOPE.json').write_text(json.dumps(data))
    return workspace,seed,oracle_root,observation


def argv(image,cpus,opts,mounts,cmd):
    return ['run','--rm',f'--user={os.getuid()}:{os.getgid()}',f'--cpus={cpus}',
            *PROTECTED_FLAGS,*opts,*(f'--mount=type=bind,src={s},dst={d},readonly' for s,d in mounts),
            image,*cmd]


def test_written_before_native_and_never_overwrites_existing_ownership(tmp_path,scope):
    workspace,seed,_,_=scope
    args=argv(IMAGE,2,['--env=GOPROXY=off'],[(workspace,'/work'),(seed,'/gomod')],['go','list'])
    output=owned_command(tmp_path,args[:])
    ownership=tmp_path/'owned-container-selection.json'
    assert ownership.is_file() and f'ce.score.patch_sha256={"b"*64}' in output
    before=ownership.read_bytes()
    with pytest.raises(FileExistsError):
        owned_command(tmp_path,args[:])
    assert ownership.read_bytes()==before


def test_verify_only_evaluator_projection_and_wrong_runtime(tmp_path,scope):
    _,_,oracle,observation=scope
    args=argv(ORACLE,0.25,[],[(oracle,'/evaluator'),(observation,'/observation.log')],
              ['python3','/evaluator/verify.py'])
    output=owned_command(tmp_path,args)
    assert any(str(tmp_path/'evaluator-mount') in arg for arg in output)
    args=argv(IMAGE,2,['--env=GOPROXY=off','--privileged'],[(oracle,'/work'),(oracle,'/gomod')],
              ['go','test'])
    with pytest.raises(ValueError):
        owned_command(tmp_path,args)
    assert not (tmp_path/'owned-container-candidate.json').exists()
