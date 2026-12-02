"""Launch one separately authorized score with an explicit child umask.

The original scoring entry, patch, command policy and container isolation are reused.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

SCORER_UMASK = 0o022


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    h = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_once(path, record):
    with path.open('x') as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def child_environment():
    return {k:v for k,v in os.environ.items()
            if k not in {'PYTHONPATH','OPENAI_API_KEY','DEEPSEEK_API_KEY','OPENAI_BASE_URL'}}


def run_with_score_umask(argv, **kwargs):
    return subprocess.run(argv, umask=SCORER_UMASK, **kwargs)


def accepted_freeze(freeze_path, approval_path):
    freeze=read(freeze_path)
    approval=read(approval_path)
    expected={'status':'AUTHORIZED_SUPPLEMENTAL_SCORE_ONCE',
              'freeze_sha256':digest(freeze_path),'run_id':freeze['run_id'],
              'patch_sha256':freeze['patch_sha256'],'max_calls':1}
    if any(approval.get(k)!=v for k,v in expected.items()) or not approval.get('source'):
        raise ValueError('A separate explicit approval bound to this frozen supplemental score is required')
    if not all(digest(Path(p))==sha for p,sha in freeze['files'].items()):
        raise ValueError('A frozen file changed')
    return freeze


def verify_resources(freeze):
    endpoint=freeze['docker_host']
    if os.environ.get('DOCKER_HOST')!=endpoint or os.environ.get('DOCKER_CONTEXT'):
        raise ValueError('The frozen rootless socket is required')
    info=subprocess.check_output(['docker','info','--format','{{json .SecurityOptions}}'],text=True,timeout=15)
    if 'name=rootless' not in json.loads(info) or [os.getuid(),os.getgid()]!=freeze['launcher_uid_gid']:
        raise ValueError('The frozen rootless execution identity changed')
    for image,identity in freeze['images'].items():
        observed=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',image],
                                         text=True,timeout=15).strip()
        if observed!=identity:
            raise ValueError('A pinned image changed')
    for root,minimum in freeze['free_space_minimum_by_path'].items():
        state=os.statvfs(root)
        if state.f_bavail*state.f_frsize<minimum or state.f_favail<100000 or not os.access(root,os.W_OK):
            raise ValueError(f'Insufficient staging resources: {root}')


def execute(freeze_path, approval_path):
    freeze=accepted_freeze(freeze_path,approval_path)
    output=Path(freeze['output'])
    parent=output.parent.resolve(strict=True)
    if parent.stat().st_mode & 0o777!=0o700 or output.exists():
        raise ValueError('A private parent and a new single-use output directory are required')
    verify_resources(freeze)
    output.mkdir(mode=0o700)
    write_once(output/'CLAIM.json',{'freeze_sha256':digest(freeze_path),
               'approval_sha256':digest(approval_path),'max_score_invocations':1})
    with tempfile.TemporaryDirectory(prefix='ce-score-preflight-',dir=freeze['scratch_root']) as scratch, \
         (output/'preflight.stdout').open('xb') as stdout,(output/'preflight.stderr').open('xb') as stderr:
        try:
            gate=run_with_score_umask([freeze['argv'][0],freeze['permission_probe'],str(freeze_path),scratch],
                                      env=child_environment(),stdout=stdout,stderr=stderr,timeout=240,check=False)
            gate_exit=gate.returncode
        except subprocess.TimeoutExpired:
            gate_exit=124
    if gate_exit:
        write_once(output/'RESULT.json',{'status':'PREFLIGHT_FAILED','scorer_invocations':0,'exit_code':gate_exit})
        return gate_exit
    write_once(output/'INVOCATION.json',{'argv':freeze['argv'],'umask':'022',
               'patch_sha256':freeze['patch_sha256'],'max_calls':1,'preflight_sha256':digest(output/'preflight.stdout')})
    with (output/'score.stdout').open('xb') as stdout,(output/'score.stderr').open('xb') as stderr:
        try:
            scored=run_with_score_umask(freeze['argv'],env=child_environment(),stdout=stdout,stderr=stderr,
                                        timeout=900,check=False)
            exit_code=scored.returncode
        except subprocess.TimeoutExpired:
            exit_code=None
    record={'scorer_invocations':1,'exit_code':exit_code,'patch_sha256':freeze['patch_sha256']}
    artifact=Path(freeze['argv'][-1])/'score.json'
    if artifact.is_file():
        raw=read(artifact)
        if raw['patch_sha256']!=freeze['patch_sha256'] or raw['case_id']!=freeze['case_id']:
            raise ValueError('Scorer result does not match this submission')
        record.update(status=raw['status'],reason=raw['reason_code'],score_sha256=digest(artifact))
    else:
        record.update(status='NOT_SCORED',reason='NO_RESULT_OR_TIMEOUT')
    write_once(output/'RESULT.json',record)
    return exit_code if exit_code is not None else 124


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--freeze',type=Path,required=True)
    parser.add_argument('--authorization',type=Path,required=True)
    args=parser.parse_args()
    return execute(args.freeze.resolve(strict=True),args.authorization.resolve(strict=True))


if __name__=='__main__':
    raise SystemExit(main())
