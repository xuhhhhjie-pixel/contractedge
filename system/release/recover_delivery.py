"""Verify an authorized retained candidate on a recovery copy, without scoring."""
import argparse
from contextlib import contextmanager
import fcntl
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import frozen_scratch
from contractedge.execution.process_receipt import write_receipt
from contractedge.graph_repair.harness import common_entry, delivery_isolation as isolation, ordinary_batch
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from live import private, source_id, verified_plan


@contextmanager
def exclusive_activity(root):
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
    fd = os.open(root/'ROUND_ACTIVITY.lock',flags,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def copy_cost(paths):
    total, inodes = 0, 0
    for root in paths:
        for info in (root.stat(), *common_entry.delivery_entries(root).values()):
            # copytree may expand sparse/link-shared storage.
            total += max(info.st_blocks*512, (info.st_size+4095)//4096*4096) + 4096
            inodes += 1
    return {'bytes':total,'inodes':inodes}


def reproduce_cache(module, cache, relative, spec, reference, deadline):
    """Compile as source text in isolated Python. Never import it or load bytecode."""
    probe = (
        'import os, py_compile, sys; '
        'flags = int(sys.argv[5]); '
        'mode = {0:py_compile.PycInvalidationMode.TIMESTAMP,'
        '1:py_compile.PycInvalidationMode.UNCHECKED_HASH,'
        '3:py_compile.PycInvalidationMode.CHECKED_HASH}[flags]; '
        'py_compile.compile(sys.argv[1],cfile=sys.argv[2],dfile=sys.argv[3],'
        'doraise=True,optimize=int(sys.argv[4]),invalidation_mode=mode)'
    )
    with reference.open('rb') as stream:
        header=stream.read(8)
    if (header[:4]!=importlib.util.MAGIC_NUMBER or file_sha(module)!=spec['source_sha256']
            or reference.stat().st_size!=spec['bytes'] or file_sha(reference)!=spec['sha256']):
        raise ValueError('Recovery compiler or original cache/source identity differs')
    subprocess.run([sys.executable,'-I','-S','-c',probe,str(module),str(cache),f'/testbed/{relative}',
                    str(spec['optimize']),str(int.from_bytes(header[4:8],'little'))],
                   stdin=subprocess.DEVNULL,capture_output=True,check=True,
                   timeout=min(15,common_entry.remaining(deadline)),env={'PATH':os.defpath,'LANG':'C'})
    if file_sha(cache)!=spec['sha256']:
        raise ValueError('Cache was not reproduced byte-for-byte')


def recover_copy(record, output, runner, case, tools, policy, deadline):
    """Copy first. Exclude only byte-reproduced artifacts, then independently replay."""
    source=Path(record['candidate'])
    live=Path(record['live'])
    expected=record['failure']
    workspace=output/'candidate'
    clone=workspace/'source'
    shutil.copytree(source,clone,symlinks=True)
    if source_tree_sha(source)!=source_tree_sha(clone):
        raise ValueError('Recovery copy differs from the retained candidate')
    scratch=output/'artifact-evidence'
    scratch.mkdir(mode=0o700)
    probe=output/'compiled-probe.pyc'
    for path,spec in expected['classification']['files'].items():
        keep=scratch/path
        reproduce_cache(clone/spec['source'],probe,spec['source'],spec,clone/path,deadline)
        keep.parent.mkdir(parents=True,exist_ok=True)
        (clone/path).rename(keep)
        probe.unlink()
    for path in expected['classification']['directories']:
        (clone/path).rmdir()
    before=live/'candidate.pending.patch'
    patch=output/'candidate.patch'
    shutil.copy2(before,patch)
    if file_sha(patch)!=expected['patch_sha256']:
        raise ValueError('Recovery patch differs from the archived pending patch')
    verified=common_entry.validate_patch(patch.read_bytes(),tools,policy)
    # The formal controller's stage enters with umask 022, including for
    # archive scaffolding and git apply. Reproduce those exact permissions.
    previous_mask=os.umask(0o022)
    try:
        replay=runner.prepare(case,output/'clean-broken',output/'prepare-recovery')
        replay_source=Path(replay['source_root'])
        head=common_entry.git(replay_source,deadline,'rev-parse','HEAD^{tree}').decode().strip()
        if head!=expected['baseline_tree']:
            raise ValueError('Recovery Broken identity differs')
        if verified.raw:
            common_entry.git(replay_source,deadline,'apply','--index','--whitespace=nowarn','-',data=verified.raw)
    finally:
        os.umask(previous_mask)
    tree=common_entry.git(replay_source,deadline,'write-tree').decode().strip()
    candidate_tree=common_entry.current_tree(clone,output/'recovered.index','HEAD',deadline)
    if tree!=expected['candidate_tree'] or tree!=candidate_tree or source_tree_sha(clone)!=source_tree_sha(replay_source):
        raise ValueError('Recovered copy violates the Git or physical replay identity')
    return {'candidate':str(clone),'replay':str(replay_source),'patch':str(patch),'patch_sha256':verified.sha256,
            'candidate_tree':tree,'physical_tree_sha256':source_tree_sha(clone),'artifact_evidence':str(scratch)}


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('batch','authorization'):
        cli.add_argument('--'+name,type=Path,required=True)
    for name in ('round-sha256','freeze','slot'):
        cli.add_argument('--'+name,required=True)
    cli.add_argument('--qualification',action='store_true')
    args=cli.parse_args()
    batch=private(args.batch)
    plan,row=verified_plan(batch,args.freeze,args.slot,qualification=args.qualification)
    root=Path(plan['round_unit']['root'])
    with exclusive_activity(root):
        index=isolation.read(root/'ROUND.json')
        receipt=isolation.receipt_path(batch,args.slot)
        key={'status':'AUTHORIZED_OFFLINE_RECOVERY','round_sha256':args.round_sha256,
             'unit_sha256':args.freeze,'slot':args.slot,'receipt_sha256':file_sha(receipt),
             'implementation_sha256':source_id(),'qualification_only':args.qualification,
             'scope':'RECOVERY_COPY_NO_PROVIDER_NO_SCORE'}
        approval=private(args.authorization)
        actual=isolation.read(approval)
        source=actual.pop('source',None)
        if actual!=key or not isinstance(source,str) or not source.strip():
            raise ValueError('Recovery requires exact, separate offline authorization')
        record=isolation.verify(batch,args.slot,row['slot'],round_digest=args.round_sha256,
                                unit_digest=args.freeze,qualification=args.qualification)
        frozen_scratch.bind(plan['scratch_root'])
        available,topology=ordinary_batch.measure(ordinary_batch.system_locations(batch/'not-claimed'))
        device=topology['output']['device']
        if topology!=isolation.read(Path(plan['resources']))['topology']:
            raise ValueError('Recovery topology differs')
        live=Path(row['slot']['live_out'])
        # Reserve the full original frozen peak plus this copy, keeping margin
        # even when some of the original suffix has already been consumed.
        copy=copy_cost([Path(record['candidate']),live/'clean-broken'])
        floor=dict(index['round_peak'])
        floor[device]=ordinary_batch.add(floor[device],copy)
        if ordinary_batch.shortfalls(floor,available):
            raise ValueError('Insufficient recovery and ordered-round retention capacity')
        frozen_scratch.backing_store(device,floor[device]['bytes'])
        recoveries=batch/'recoveries'
        recoveries.mkdir(exist_ok=True,mode=0o700)
        output=recoveries/args.slot
        if recoveries.is_symlink():
            raise ValueError('Recovery output escapes the frozen batch')
        output.mkdir(mode=0o700)
        write_receipt(output/'RECOVERY_CLAIM.json',{**key,'authorization_sha256':file_sha(approval),
                                                   'resource_floor':floor,'measured_available':available})
        deadline=time.monotonic()+300
        public=Path(row['argv'][row['argv'].index('--public')+1])
        tools=Path(row['argv'][row['argv'].index('--tools')+1])
        runner=common_entry.BenchmarkPublicRunner(public,tools,lock_root=output/'prepare-lock',timeout_seconds=120)
        spec=isolation.read(live/'cleanup-input/run.json')['policy']
        policy={'allowed_paths':spec['patchable_paths'],'forbidden_paths':spec['forbidden_paths']}
        recovered=recover_copy(record,output,runner,row['slot']['id'],tools,policy,deadline)
        isolation.verify(batch,args.slot,row['slot'],round_digest=args.round_sha256,
                         unit_digest=args.freeze,qualification=args.qualification)
        write_receipt(output/'RECOVERED_DELIVERY.json',{**key,**recovered,'status':'RECOVERED_UNSCORED',
                      'original_behavior':'UNKNOWN','first_score_authorized':False})


if __name__=='__main__':
    main()
