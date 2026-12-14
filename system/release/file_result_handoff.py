"""Check the exact directory identity around a candidate's native file result."""
from hashlib import sha256
import json
from pathlib import Path
import re

CASES={'RW-ISTIO-2944':'istio2944','RW-ALLOY-6818':'alloy6818'}
STAGES={'candidate','evaluator'}


def digest(path):
    h=sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('A file-result receipt is missing or redirected')
    return json.loads(path.read_bytes())


def attest(root, scope, patch_sha256):
    if root.is_symlink():
        raise ValueError("Receipt root redirected")
    root=root.resolve(strict=True)
    case=scope['case_id']
    result_path=root/'score.json'
    raw=read(result_path)
    run_id=raw['run_id']
    if not re.fullmatch(re.escape(CASES[case])+r'-[a-f0-9]{32}',run_id):
        raise ValueError('Unregistered file result run identity')
    expected_dir=root/'evidence'/run_id
    if expected_dir!=expected_dir.resolve(strict=True) or Path(raw['evidence_dir'])!=expected_dir:
        raise ValueError('File score evidence is outside the run directory')
    fields={'case_id':case,'adapter_sha256':scope['adapter_sha256'],
            'patch_sha256':patch_sha256,'source_archive_sha256':scope['broken_sha256']}
    if any(raw.get(k)!=v for k,v in fields.items()):
        raise ValueError('File result belongs to a different case, adapter, candidate or Broken')
    observation=expected_dir/'observation.json'
    identity=expected_dir/'run-identity.json'
    native=read(identity)
    if (observation.is_symlink() or not observation.is_file() or Path(raw['observation_path'])!=observation or Path(raw['identity_path'])!=identity
            or digest(observation)!=raw['observation_sha256'] or digest(identity)!=raw['identity_sha256']
            or native['run_id']!=run_id or native['dependency_cache_sha256']!=scope['cache_sha256']
            or native['observation_sha256']!=raw['observation_sha256']
            or any(native.get(k)!=v for k,v in fields.items())):
        raise ValueError('Native identity, cache or observation differs')
    hashes=[]
    if (root/'runtime').is_symlink() or not (root/'runtime').is_dir():
        raise ValueError('Runtime receipt directory missing or redirected')
    closed=read(root/'CLOSURE.json')
    if closed.keys()!=STAGES:
        raise ValueError('Both runtime phases must prove closure')
    for stage in sorted(STAGES):
        marker=root/'runtime'/f'{stage}.json'
        state=read(marker)
        receipt=closed[stage]
        if (receipt.get('closed') is not True or receipt.get('forced') is not False
                or receipt.get('ownership_sha256')!=digest(marker) or stage!=state['stage']
                or state['image']!=scope['runtime_images'][stage]['local_id']):
            raise ValueError('File result ownership closure was not confirmed')
        hashes.append({'role':stage,'ownership_sha256':receipt['ownership_sha256']})
    return {'case_id':case,'source_digest':digest(result_path),'case_and_runtime_identity_checked':True,
            'closure':hashes,'artifact_layout':'evidence/<run_id>','native_score_calls':0}
