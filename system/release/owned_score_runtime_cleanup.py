"""Reconcile only containers identified by a scorer's published ownership receipts."""
import argparse
import json
from pathlib import Path
import re
import subprocess

HEX = re.compile(r'[a-f0-9]{64}')
TOKEN = re.compile(r'[a-f0-9]{32}')
ROLE = re.compile(r'[a-z][a-z0-9-]{0,31}')
CONTAINER_NAME = re.compile(r'ce-score-[a-f0-9]{32}')


def docker(*args):
    return subprocess.run(['docker',*args], text=True, capture_output=True, timeout=15)


def inspect(name, invoke):
    answer = invoke('container','inspect',name)
    if answer.returncode:
        exact = {f'Error: No such container: {name}', f'Error response from daemon: No such container: {name}',
                 f'Error: No such object: {name}'}
        # Docker may emit the empty result array on stdout for a missing container.
        if (answer.returncode == 1 and answer.stdout.strip() in {'', '[]'}
                and answer.stderr.strip() in exact):
            return None
        raise ValueError('Docker inspection failed without proving absence')
    rows = json.loads(answer.stdout)
    if not isinstance(rows,list) or len(rows)!=1:
        raise ValueError('Docker inspection did not identify a unique runtime')
    return rows[0]


def owned(row, state, cid):
    labels = row['Config']['Labels']
    return (row['Name']=='/'+state['name'] and row['Id']==cid
            and row['Image']==state['image_id']
            and labels.get('ce.score.token')==state['token']
            and labels.get('ce.score.role')==state['role']
            and labels.get('ce.score.patch_sha256')==state['patch_sha256'])


def cleanup(marker, invoke=docker):
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('Untrusted ownership receipt path')
    state = json.loads(marker.read_bytes())
    if (not CONTAINER_NAME.fullmatch(state['name']) or state['name']!='ce-score-'+state['token']
            or not TOKEN.fullmatch(state['token']) or not ROLE.fullmatch(state['role'])
            or not HEX.fullmatch(state['patch_sha256'])
            or not state['image_id'].startswith('sha256:') or not HEX.fullmatch(state['image_id'][7:])
            or '@sha256:' not in state['image_ref']
            or not HEX.fullmatch(state['image_ref'].rsplit('@sha256:',1)[1])):
        raise ValueError('Invalid ownership identity')
    path = marker.with_suffix('.cid')
    if path.is_symlink():
        raise ValueError('Container ID redirect')
    cid = path.read_text().strip() if path.exists() else None
    if cid is not None and not HEX.fullmatch(cid):
        raise ValueError('Invalid container ID receipt')
    current = inspect(state['name'],invoke)
    result = {'state':str(marker),'role':state['role'],'patch_sha256':state['patch_sha256'],
              'image_ref':state['image_ref'],'container_id':cid}
    if current is None:
        if cid and inspect(cid,invoke) is not None:
            raise ValueError('Container still exists after losing its registered name')
        return {**result,'status':'ALREADY_REMOVED' if cid else 'NO_CID_FILE'}
    if cid is None:
        cid=current.get('Id','')
    if not HEX.fullmatch(cid) or not owned(current,state,cid):
        raise ValueError('Container identity does not match its ownership receipt')
    removed = invoke('container','rm','-f',cid)
    if (removed.returncode or inspect(state['name'],invoke) is not None
            or inspect(cid,invoke) is not None):
        raise ValueError('The owned container did not close')
    return {**result,'container_id':cid,'status':'REMOVED_EXACT_OWNED_CONTAINER'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    args=parser.parse_args()
    reports,failures=[],[]
    root=args.root
    if root.is_symlink() or not root.is_absolute():
        failures.append('UNTRUSTED_CLOSURE_ROOT')
    elif root.is_dir():
        root=root.resolve(strict=True)
        for path in sorted(root.rglob('owned-container-*.json')):
            if path.name.endswith('.cleanup.json'):
                continue
            try:
                reports.append(cleanup(path))
            except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
                failures.append(str(path))
    print(json.dumps({'failures':failures,'reports':reports},sort_keys=True))
    return 2 if failures else 0


if __name__=='__main__':
    raise SystemExit(main())
