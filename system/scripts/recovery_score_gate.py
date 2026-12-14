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



def verify_stopped_preflight(plan, row, original, batch):
    """The historical launcher claim is preserved, and may only prove zero score starts."""
    from supplemental_score_launch import authorization_path, validated_approval
    slot = plan['slot']
    stage = batch/'pending-score-bindings'/slot/'FREEZE.json'
    lock = batch.parent/'EXECUTION_LOCK.json'
    terminal = batch.parent/'logs'/'BATCH_TERMINAL.json'
    if (lock.is_symlink() or digest(lock) != plan['original_execution_lock_sha256']
            or terminal.is_symlink() or read(terminal)['state'] != 'STOPPED'):
        raise ValueError('Historical stop or execution lock differs')
    original_plan, claim = validated_approval(stage, authorization_path(stage))
    if (digest(stage) != plan['historical_score_plan_sha256']
            or original_plan['output'] != str(original)
            or original_plan['patch_sha256'] != plan['patch_sha256']
            or original_plan['candidate_tree'] != plan['candidate_tree']):
        raise ValueError('Historical scoring plan differs')
    expected = {'CLAIM.json', 'RESULT.json', 'preflight.stdout', 'preflight.stderr'}
    if original.resolve(strict=True) != original or {p.name for p in original.iterdir()} != expected:
        raise ValueError('The old scorer state cannot prove there was no invocation')
    if any((original/name).is_symlink() or not (original/name).is_file()
           or digest(original/name) != plan['historical_preflight_receipts'][name] for name in expected):
        raise ValueError('Historical preflight receipts changed')
    result = read(original/'RESULT.json')
    if (read(original/'CLAIM.json') != claim or set(result) != {'status','scorer_invocations','exit_code'}
            or result['status'] != 'PREFLIGHT_FAILED'
            or type(result['scorer_invocations']) is not int or result['scorer_invocations'] != 0
            or type(result['exit_code']) is not int or result['exit_code'] <= 0):
        raise ValueError('Historical preflight did not close with zero invocations')
    source = Path(plan['user_approval_source'])
    if source.is_symlink() or not source.is_file() or digest(source) != plan['user_approval_sha256']:
        raise ValueError('Scoped user approval bytes differ')
    auth = Path(plan['authorization_path'])
    if auth.exists() and (auth.is_symlink() or read(auth).get('source') != 'sha256:'+plan['user_approval_sha256']):
        raise ValueError('Recovery approval must bind the scoped authorization')
    if row['score_assets']['adapter_sha256'] != plan['adapter_sha256']:
        raise ValueError('Original scoring adapter differs')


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
    timeout=plan.get('historical_delivery')=='SEALED_SHELL_TIMEOUT_BIND_REFUSED_ZERO_SCORE'
    envelope=plan.get('historical_delivery')=='SEALED_ENVELOPE_FILE_MAP_REFUSED_ZERO_SCORE'
    resource=timeout or envelope or plan.get('historical_delivery')=='SEALED_RESOURCE_ADMISSION_REFUSED_ZERO_SCORE'
    if not resource:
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
    if plan.get('historical_delivery') == 'SEALED_PREFLIGHT_FAILED_ZERO_SCORE':
        verify_stopped_preflight(plan, row, original, batch)
    else:
        no_original_score(batch, plan['slot'], original, plan['original_bind_rejection'])
    if resource:
        from recovery_score import (RESOURCE_STOP, TOOL_STOP, ENVELOPE_STOP, require_resource_stop,
                                    unscored_proof, timeout_bind_files)
        kind = ENVELOPE_STOP if envelope else TOOL_STOP if timeout else RESOURCE_STOP
        from host_admission import WAIT_POLICY
        receipt_path=Path(plan['resource_stop_receipt'])
        witness=read(receipt_path)
        terminal=batch.parent/'logs/BATCH_TERMINAL.json'
        source=Path(plan['user_approval_source'])
        approval=Path(plan['authorization_path'])
        expected_witness={'historical_delivery':kind,'slot':plan['slot'],
            'original_score_id':plan['original_score_id'],'original_live_id':plan['reference_live_run'],
            'round_sha256':plan['original_round_sha256'],'original_unit_sha256':plan['original_unit_sha256'],
            'patch_sha256':plan['patch_sha256'],'candidate_tree':plan['candidate_tree'],
            'terminal_sha256':digest(terminal)}
        if (plan['resource_wait_policy']!=WAIT_POLICY or digest(receipt_path)!=plan['qualification_receipt_sha256']
                or any(witness.get(k)!=v for k,v in expected_witness.items())
                or witness['score_state']!={'state':'NEVER_STARTED','score_directory':str(original)}
                or source!=root/'APPROVAL_SOURCE.txt' or source.is_symlink() or digest(source)!=plan['user_approval_sha256']
                or (approval.exists() and read(approval).get('source')!='sha256:'+plan['user_approval_sha256'])
                or row['score_assets']['adapter_sha256']!=plan['adapter_sha256']
                or row['score_assets']['images']!=plan['images']):
            raise ValueError('Resource recovery proof or scoped approval differs')
        if timeout or envelope:
            if (plan['original_bind_rejection']!=timeout_bind_files(terminal.parent,plan['slot'])
                    or witness!=unscored_proof(round_path.parent,witness['original_unit'],plan['original_round_sha256'],
                                                digest(terminal),plan['slot'],kind)
                    or plan['source_sha256_with_permissions']!=witness['source_sha256_with_permissions']
                    or plan['changed_paths']!=witness['changed_paths']):
                raise ValueError('Unverified binding failure, delivery or zero-call handoff')
            binding=read(Path(row['score_binding']))
            argv=binding['argv_template'][:]
            argv[0],argv[-3],argv[-1]=os.sys.executable,str(root/'candidate.patch'),str(output/'independent-score')
            if envelope:
                sample = binding['sample']
                sealed = root/'candidate'/sample
                if (plan['adapter_path'] != binding['adapter_path']
                        or type(plan.get('score_timeout_seconds')) is not int
                        or plan['original_patch_bytes'] != witness['original_patch_bytes']
                        or sealed.resolve(strict=True) != sealed or not sealed.is_relative_to(root/'candidate')
                        or plan.get('empty_patch_read_sample') != {'path':sample, 'sha256':digest(sealed)}):
                    raise ValueError('Extended binding or original read sample changed')
            if (plan['argv']!=argv or digest(root/'candidate.patch')!=witness['patch_sha256']
                    or plan['patch']!={'path':str(root/'candidate.patch'),'sha256':witness['patch_sha256']}
                    or plan.get('result_contract')!=binding.get('result_contract')
                    or plan.get('score_timeout_seconds')!=binding.get('score_timeout_seconds')
                    or any(plan['files'].get(k)!=v for k,v in binding['files'].items())):
                raise ValueError('First-score recovery scorer, budget or patch differs')
        else:
            require_resource_stop(read(terminal),plan['slot'],original)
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
