"""Attach a closed, case-owned lifetime to each of the two Pulumi container roles."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from owned_score_runtime_cleanup import inspect, owned

CASE = 'R3-PULUMI-KUBERNETES-4426'
NAME = re.compile(r'ce-pulumi4426-v3-[a-f0-9]{16}(?:-oracle)?')
DIGEST = re.compile(r'[a-f0-9]{64}')
SAFETY_FLAGS = {'--pull=never', '--network=none', '--read-only', '--cap-drop=ALL',
                '--security-opt=no-new-privileges:true'}
ROLES = ('candidate', 'oracle')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def durable_json(path,data):
    with path.open('x') as sink:
        json.dump(data,sink)
        sink.flush()
        os.fsync(sink.fileno())
    fd=os.open(path.parent,os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def owned_launch(scope, root, argv):
    if argv[:1]!=['run'] or argv.count('--name')!=1:
        raise ValueError('Expected the pinned named Pulumi Docker route')
    name=argv[argv.index('--name')+1]
    if not NAME.fullmatch(name):
        raise ValueError('Unexpected Pulumi runtime name')
    role='oracle' if name.endswith('-oracle') else 'candidate'
    if role=='oracle':
        prior=json.loads((root/'owned-container-candidate.json').read_bytes())
        if name!=prior['name']+'-oracle' or scope['patch_sha256']!=prior['patch_sha256']:
            raise ValueError('Oracle runtime does not belong to the candidate invocation')
    allowed=scope['roles'][role]
    image=allowed['image_ref']
    if argv.count(image)!=1:
        raise ValueError('Wrong Pulumi runtime image')
    image_at=argv.index(image)
    launch=argv[1:image_at]
    if (not SAFETY_FLAGS <= set(launch)
            or any(arg.partition('=')[0] in {'--rm','--cidfile','--label','--privileged','--device',
                                              '--volume','--mount','--pid','--ipc','--uts'}
                   for arg in launch)):
        raise ValueError('Unexpected Pulumi isolation flags')
    normalized=[]
    for index, arg in enumerate(launch):
        if index and launch[index-1]=='--name':
            normalized.append('<runtime-name>')
            continue
        if index and launch[index-1]=='-v':
            source,destination,mode=arg.rsplit(':',2)
            path=Path(source)
            expected=allowed['mounts'].get(destination)
            if not path.is_absolute() or expected is None:
                raise ValueError('Pulumi mount is not bound by the invocation')
            required_mode='rw' if role=='candidate' and destination=='/work/.contractedge-deps/runtime' else 'ro'
            if mode!=required_mode or expected['mode']!=required_mode:
                raise ValueError('Pulumi mount access differs from the locked role')
            if path.is_symlink() or path.resolve(strict=True)!=Path(expected['source']).resolve(strict=True):
                raise ValueError('Pulumi mount is not bound by the invocation')
            if mode=='rw' and (root not in path.resolve().parents or not path.is_dir()):
                raise ValueError('Pulumi writable mount is outside this invocation')
            normalized.append(f'<source>:{destination}:{required_mode}')
            continue
        normalized.append(arg)
    if normalized!=allowed['flags'] or argv[image_at+1:]!=allowed['command']:
        raise ValueError('Pulumi invocation differs from the locked role')
    token=uuid4().hex
    marker=root/f'owned-container-{role}.json'
    durable_json(marker,{'case_id':CASE,'role':role,'name':name,'token':token,
        'image_ref':image,'image_id':allowed['image_id'],'patch_sha256':scope['patch_sha256']})
    return ['run','--cidfile',str(marker.with_suffix('.cid')),'--label','ce.score.token='+token,
            '--label','ce.score.role='+role,'--label','ce.score.patch_sha256='+scope['patch_sha256'],*argv[1:]]

def reconcile(marker, expected_patch, expected_images, invoke):
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('Invalid Pulumi launch receipt')
    state=json.loads(marker.read_bytes())
    role=state['role']
    name=state['name']
    if (state['case_id']!=CASE or role not in ROLES or not NAME.fullmatch(name)
            or (role=='oracle')!=name.endswith('-oracle') or state['patch_sha256']!=expected_patch
            or state['image_ref']!=expected_images[role]):
        raise ValueError('Pulumi cleanup scope differs from the bound runtime')
    path=marker.with_suffix('.cid')
    if path.is_symlink():
        raise ValueError('Invalid Pulumi CID receipt')
    cid=path.read_text().strip() if path.exists() else None
    if cid is not None and not DIGEST.fullmatch(cid):
        raise ValueError('Invalid Pulumi container ID')
    active=inspect(name,invoke)
    running=None
    if active is None:
        if cid and inspect(cid,invoke) is not None:
            raise ValueError('Pulumi container outlived its registered name')
        status='ALREADY_REMOVED' if cid else 'NO_CID_FILE'
    else:
        cid=cid or active['Id']
        if not DIGEST.fullmatch(cid) or not owned(active,state,cid):
            raise ValueError('Pulumi container belongs to another runtime')
        running=active.get('State',{}).get('Running')
        removal=invoke('container','rm','-f',cid)
        if removal.returncode or inspect(name,invoke) is not None or inspect(cid,invoke) is not None:
            raise ValueError('Pulumi container closure could not be confirmed')
        status='REMOVED_EXACT_OWNED_CONTAINER'
    return {'state':str(marker),'status':status,'role':role,'patch_sha256':expected_patch,
            'image_ref':state['image_ref'],'container_id':cid,'running_before_cleanup':running}
