"""Provenance and one-time claim checks for registered recovery scores."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess

from supplemental_score_launch import digest, read, write_once

FREEZE_STATUS = 'PREPARED_RECOVERY_NOT_AUTHORIZED'
SYSTEM = Path(__file__).resolve().parents[1]
SCOPE = SYSTEM/'release'/'recovery_score_scope.json'


def registered(plan):
    allowed = read(SCOPE).get(plan['slot'])
    names = {'round_sha256':'original_round_sha256','original_live_id':'reference_live_run'}
    if not allowed or any(plan.get(names.get(k,k)) != value for k,value in allowed.items()):
        raise ValueError('Recovery is outside the exact published operator scope')
    return allowed


def no_original_score(batch, slot, original, bind_rejection):
    if original.parent != batch or original.exists() or original.is_symlink():
        raise ValueError('Original score directory exists or differs')
    binding = batch/'pending-score-bindings'/slot
    legacy_recovery = batch/'recoveries'/slot
    if any(p.exists() or p.is_symlink() for p in (binding,legacy_recovery)):
        raise ValueError('Original score binding or earlier recovery exists')
    logs = {str(p): digest(p) for p in (batch.parent/'logs').glob(slot+'.score*')
            if p.is_file() and not p.is_symlink()}
    entries = list((batch.parent/'logs').glob(slot+'.score*'))
    if len(entries) != len(logs) or logs != (bind_rejection or {}):
        raise ValueError('Original score stage is present or indeterminate')


def private_root(root):
    if (root.resolve(strict=True) != root or not root.is_dir() or root.stat().st_uid != os.getuid()
            or root.stat().st_mode & 0o777 != 0o700):
        raise ValueError('Recovery requires a canonical private root')


def claim_path(registry, plan):
    # Original score ID uniquely identifies the study arm, independently of
    # the recovery ID, output directory, approval or candidate copy.
    name = sha256(plan['original_score_id'].encode()).hexdigest()+'.json'
    return registry/name


def claim_once(registry, plan, binding):
    private_root(registry)
    path = claim_path(registry, plan)
    write_once(path, {**binding, 'original_score_id':plan['original_score_id'],
                      'original_round_sha256':plan['original_round_sha256'],
                      'run_id':plan['run_id']})
    fd = os.open(registry, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


def verify(plan, freeze_path, *, claimed=None):
    """Recheck frozen provenance and state without reading a private result."""
    if plan['status'] != FREEZE_STATUS:
        raise ValueError('Wrong recovery score freeze')
    registered(plan)
    original = Path(plan['original_score_path'])
    batch = original.parent
    registry = Path(plan['registry'])
    unit = batch/'freeze.json'
    round_path = batch.parent.parent/'ROUND.json'
    if (original.name != plan['original_score_id'] or registry != round_path.parent.parent/'recovery-first-score-claims'
            or digest(unit) != plan['original_unit_sha256'] or digest(round_path) != plan['original_round_sha256']):
        raise ValueError('Original score, registry or study identity differs')
    row = read(unit)['slots'][plan['slot']]['slot']
    delivery = Path(plan['delivery_receipt'])
    root = freeze_path.parent
    private_root(root)
    private_root(registry)
    output = Path(plan['output'])
    if (row['id'] != plan['case_id'] or row['score_out'] != str(original)
            or Path(row['live_out']).name != plan['reference_live_run']
            or output != root/'scores'/plan['run_id'] or output.name == original.name
            or delivery != root/'DELIVERY_RECEIPT.json'
            or Path(plan['sealed_candidate_source']) != root/'candidate'
            or delivery.is_symlink()
            or read(delivery)['recovery_identity'] != {key:plan[key] for key in ('slot','original_score_id',
                 'reference_live_run','original_round_sha256','original_unit_sha256','qualification_receipt_sha256',
                 'patch_sha256','system_commit','implementation_sha256')}):
        raise ValueError('Recovery delivery, candidate or original binding differs')
    no_original_score(batch, plan['slot'], original, plan['original_bind_rejection'])
    import sys
    sys.path.insert(0,str(SYSTEM/'src'))
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    for worktree in (root/'candidate',root/'replay'):
        if worktree.resolve(strict=True)!=worktree or source_tree_sha(worktree)!=plan['source_sha256_with_permissions']:
            raise ValueError('Recovery candidate or replay physical identity changed')
    from contractedge.graph_repair.harness import ordinary_batch
    locations=ordinary_batch.system_locations(root/'not-claimed')
    # The parent has not bound scratch yet at initial authorization check.
    locations['scratch']=plan['scratch_root']
    available,topology=ordinary_batch.measure(locations)
    if topology!=plan['frozen_topology'] or ordinary_batch.shortfalls(plan['recovery_resources'],available):
        raise ValueError('Recovery resource topology or capacity changed')
    path = claim_path(registry, plan)
    if claimed is None and (path.exists() or path.is_symlink()):
        raise FileExistsError('Original arm has a recovery score claim, possibly interrupted')
    if claimed is not None and (path.is_symlink() or read(path) != {**claimed,
            'original_score_id':plan['original_score_id'],'original_round_sha256':plan['original_round_sha256'],
            'run_id':plan['run_id']}):
        raise ValueError('Recovery score claim changed')
    head = subprocess.check_output(['git','-C',str(Path(__file__).resolve().parents[2]),'rev-parse','HEAD'],
                                   text=True,timeout=10).strip()
    if head != plan['system_commit']:
        raise ValueError('Recovery scoring implementation commit differs')
