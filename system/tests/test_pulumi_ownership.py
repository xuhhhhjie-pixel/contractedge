import json
from subprocess import CompletedProcess

import pytest

from pulumi_runtime_ownership import SAFETY_FLAGS, owned_launch, reconcile

BASE='ce-pulumi4426-v3-'+'a'*16
PATCH='b'*64

@pytest.fixture
def configured(tmp_path):
    work=tmp_path/'work'
    work.mkdir()
    roles={}
    for role, char in [('candidate','c'),('oracle','d')]:
        roles[role]={'image_ref':role+'@sha256:'+char*64,'image_id':'sha256:'+char*64,
                     'mounts':{'/scope':{'source':str(work),'mode':'ro'}},'flags':['--name','<runtime-name>',*sorted(SAFETY_FLAGS),
                               '-v','<source>:/scope:ro'],'command':['fixture']}
    return {'patch_sha256':PATCH,'roles':roles},work


def command(configured,role):
    cfg,work=configured
    name=BASE if role=='candidate' else BASE+'-oracle'
    return ['run','--name',name,*sorted(SAFETY_FLAGS),'-v',f'{work}:/scope:ro',cfg['roles'][role]['image_ref'],'fixture']


def test_paired_prelaunch_and_verified_absence(tmp_path,configured):
    cfg,_=configured
    with pytest.raises(FileNotFoundError):
        owned_launch(cfg,tmp_path,command(configured,'oracle'))
    for index,role in enumerate(('candidate','oracle'),1):
        out=owned_launch(cfg,tmp_path,command(configured,role))
        assert '--cidfile' in out
        marker=tmp_path/f'owned-container-{role}.json'
        with pytest.raises(FileExistsError):
            owned_launch(cfg,tmp_path,command(configured,role))
        assert json.loads(marker.read_bytes())['patch_sha256']==PATCH
        marker.with_suffix('.cid').write_text(str(index)*64)
        def absent(*args):
            return CompletedProcess(args,1,'',f'Error: No such container: {args[-1]}')
        receipts=reconcile(marker,PATCH,{r:s['image_ref'] for r,s in cfg['roles'].items()},absent)
        assert receipts['status']=='ALREADY_REMOVED' and receipts['container_id']==str(index)*64


def test_docker_error_and_unauthorized_mount_do_not_report_closure(tmp_path,configured):
    cfg,work=configured
    args=command(configured,'candidate')
    args[args.index('-v')+1]=f'{work}:/scope:rw'
    with pytest.raises(ValueError,match='mount access'):
        owned_launch(cfg,tmp_path,args)
    owned_launch(cfg,tmp_path,command(configured,'candidate'))
    marker=tmp_path/'owned-container-candidate.json'
    def broken(*args):
        return CompletedProcess(args,1,'','daemon disconnected')
    with pytest.raises(ValueError,match='without proving absence'):
        reconcile(marker,PATCH,{r:s['image_ref'] for r,s in cfg['roles'].items()},broken)


def test_only_candidate_runtime_is_writable(tmp_path,configured):
    cfg,work=configured
    runtime=tmp_path/'native/evidence/runtime'
    runtime.mkdir(parents=True)
    dest='/work/.contractedge-deps/runtime'
    candidate=cfg['roles']['candidate']
    candidate['mounts'][dest]={'source':str(runtime),'mode':'rw'}
    candidate['flags']+=['-v',f'<source>:{dest}:rw']
    args=command(configured,'candidate')
    args[-2:-2]=['-v',f'{runtime}:{dest}:rw']
    assert owned_launch(cfg,tmp_path,args)[-2:]==args[-2:]
    oracle=cfg['roles']['oracle']
    oracle['mounts'][dest]={'source':str(runtime),'mode':'rw'}
    oracle['flags']+=['-v',f'<source>:{dest}:rw']
    args=command(configured,'oracle')
    args[-2:-2]=['-v',f'{runtime}:{dest}:rw']
    with pytest.raises(ValueError,match='mount access'):
        owned_launch(cfg,tmp_path,args)
