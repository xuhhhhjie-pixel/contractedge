"""Administrator wrapper for the pinned AWS LBC directory scorer."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from uuid import uuid4

from owned_score_runtime_cleanup import cleanup

CASE = 'R4-AWS-LBC-4876'
PROTECTED_FLAGS = {'--pull=never','--network=none','--read-only','--cap-drop=ALL',
                   '--security-opt=no-new-privileges:true'}
ROLES = {'selection','candidate','evaluator'}


def digest(path):
    checksum=sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            checksum.update(block)
    return checksum.hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def persist(path, data):
    with path.open('x') as stream:
        json.dump(data,stream)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checked(package, record):
    relative=Path(record['path'])
    path=package/relative
    if (relative.is_absolute() or '..' in relative.parts or path.is_symlink()
            or not path.resolve(strict=True).is_relative_to(package)
            or not path.is_file() or digest(path)!=record['sha256']):
        raise ValueError('Controlled AWS wrapper input changed')
    return path


def owned_command(root, args):
    scope=read(root/'RUNTIME_SCOPE.json')
    roles=scope['runtime']
    references={record['reference'] for record in roles.values()}
    hits=[i for i,arg in enumerate(args) if arg in references]
    if len(hits)!=1:
        raise ValueError('AWS launch used an unregistered image')
    image_at=hits[0]
    flags,native=args[:image_at],args[image_at+1:]
    if flags[:1]!=['run'] or flags.count('--rm')!=1 or not PROTECTED_FLAGS <= set(flags):
        raise ValueError('AWS launch isolation contract changed')
    if args[image_at]==roles['evaluator']['reference'] and native[:2]==['python3','/evaluator/verify.py']:
        role='evaluator'
    elif native==scope['selection_argv']:
        role='selection'
    elif native[:len(scope['candidate_argv_prefix'])]==scope['candidate_argv_prefix']:
        role='candidate'
    else:
        raise ValueError('AWS launch used an unregistered command')
    spec=roles[role]
    if args[image_at]!=spec['reference']:
        raise ValueError('AWS launch image does not bind its role')
    options=PROTECTED_FLAGS|{'--rm',f'--user={os.getuid()}:{os.getgid()}'}
    options.update(f'--{k}={value}' for k,value in spec['limits'].items())
    extra=spec.get('additional_flags', [])
    if any(not flag.startswith(('--tmpfs=/tmp:', '--workdir=/work', '--env=')) for flag in extra):
        raise ValueError('AWS binding contains an unsupported extra isolation option')
    options.update(extra)
    supplied_options=[flag for flag in flags[1:] if not flag.startswith('--mount=')]
    if sorted(supplied_options)!=sorted(options):
        raise ValueError('AWS launch resource or mount flags changed')
    mounts={}
    for index,flag in enumerate(flags):
        if not flag.startswith('--mount='):
            continue
        part=dict(value.split('=',1) if '=' in value else (value,None)
                  for value in flag.removeprefix('--mount=').split(','))
        if (part.keys()!={'type','src','dst','readonly'} or part['type']!='bind'
                or part['readonly'] is not None or part['dst'] in mounts):
            raise ValueError('AWS launch requires distinct read-only bind mounts')
        dest=part['dst']
        source=Path(part['src']).resolve(strict=True)
        if role=='evaluator' and dest=='/evaluator':
            projection=root/'evaluator-mount'
            expected=scope['evaluator_directory']
            if source!=Path(expected) or digest(projection/'verify.py')!=scope['evaluator_sha256']:
                raise ValueError('AWS evaluator mount identity changed')
            args[index]=f'--mount=type=bind,src={projection},dst=/evaluator,readonly'
        elif not source.is_relative_to(root):
            raise ValueError('AWS mount is outside the private scoring root')
        mounts[dest]=source
    if mounts.keys()!=set(spec['mounts']):
        raise ValueError('AWS launch mount set changed')
    token=uuid4().hex
    receipt=root/f'owned-container-{role}.json'
    name='ce-score-'+token
    persist(receipt,{'name':name,'token':token,'role':role,'patch_sha256':scope['patch_sha256'],
                     'image_id':spec['image_id'],'image_ref':spec['reference']})
    return ['docker','run','--name',name,'--cidfile',str(receipt.with_suffix('.cid')),
            '--label','ce.score.token='+token,'--label','ce.score.role='+role,
            '--label','ce.score.patch_sha256='+scope['patch_sha256'],*args[1:]]


def run(package, patch, target):
    binding=read(package/'NATIVE.json')
    if binding['case_id']!=CASE or not binding.get('launch',{}).get('candidate_argv_prefix'):
        raise ValueError('Unregistered AWS directory score wrapper')
    for record in binding['files']:
        checked(package,record)
    runner=checked(package,binding['runner'])
    oracle=checked(package,binding['evaluator'])
    patch=patch.resolve(strict=True)
    target.mkdir(mode=0o700)
    target=target.resolve(strict=True)
    runtime=binding['launch']['runtime']
    if runtime.keys()!=ROLES:
        raise ValueError('All three AWS phases must have pinned routes')
    for spec in runtime.values():
        current=subprocess.check_output(['/usr/bin/docker','image','inspect',spec['reference'],
                                         '--format','{{.Id}}'],text=True,timeout=15).strip()
        if current!=spec['image_id']:
            raise ValueError('AWS configured image identity changed')
    scope={**binding['launch'],'evaluator_directory':str(oracle.parent),
           'evaluator_sha256':digest(oracle),'patch_sha256':digest(patch)}
    persist(target/'RUNTIME_SCOPE.json',scope)
    projection=target/'evaluator-mount'
    projection.mkdir(mode=0o700)
    shutil.copyfile(oracle,projection/'verify.py')
    (projection/'verify.py').chmod(0o444)
    projection.chmod(0o555)
    scratch=target/'scratch'
    scratch.mkdir(mode=0o700)
    bin_dir=target/'bin'
    bin_dir.mkdir(mode=0o700)
    proxy=bin_dir/'docker'
    proxy.write_text('#!/bin/sh\nexec '+shlex.join([sys.executable,'-B',str(Path(__file__)),
                                                     '--proxy',str(target)])+' "$@"\n')
    proxy.chmod(0o500)
    env={**os.environ,'PATH':str(bin_dir)+':/usr/bin:/bin','TMPDIR':str(scratch)}
    native=target/'native-result'
    result=subprocess.run([sys.executable,'-B',str(runner),'--patch',str(patch),'--output',str(native)],
                          env=env,stdin=subprocess.DEVNULL)
    raw=native/'score.json'
    if not raw.is_file():
        return result.returncode if result.returncode else 2
    outcome=read(raw)
    if outcome['case_id']!=CASE or outcome['patch_sha256']!=scope['patch_sha256']:
        raise ValueError('AWS native result identity changed')
    if outcome['status'] in ('PASS','SEMANTIC_FAIL'):
        closed=[cleanup(marker) for marker in sorted(target.glob('owned-container-*.json'))]
        if ({row['role'] for row in closed}!=ROLES
                or any(row['status']!='ALREADY_REMOVED' for row in closed)
                or len({row['container_id'] for row in closed})!=len(ROLES)):
            raise ValueError('AWS semantic result requires all three naturally closed containers')
    with (target/'score.json').open('xb') as stream:
        stream.write(raw.read_bytes())
        stream.flush()
        os.fsync(stream.fileno())
    return result.returncode


def main():
    if len(sys.argv)>2 and sys.argv[1]=='--proxy':
        command=owned_command(Path(sys.argv[2]),sys.argv[3:])
        os.execv('/usr/bin/docker',command)
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--patch',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    options=cli.parse_args()
    return run(Path(__file__).resolve().parent,options.patch,options.output)


if __name__=='__main__':
    raise SystemExit(main())
