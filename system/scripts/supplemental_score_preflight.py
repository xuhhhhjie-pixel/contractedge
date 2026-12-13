"""Stage the approved patch from signed Broken and check read access. Never score."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

from supplemental_baseline import archive_inventory, inventory, require_identity
from supplemental_score_launch import claimed_freeze, digest, read, run_with_score_umask, verify_resources, write_once

SOURCE_ROOT=Path(__file__).resolve().parents[1]/'src'
sys.path.insert(0,str(SOURCE_ROOT))
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.execution.published_build_compat import SCRATCH_MOUNTS

PROBE=r'''set -eu
id
printf 'UID_MAP\n'; cat /proc/self/uid_map
printf 'GID_MAP\n'; cat /proc/self/gid_map
grep -E ' /work( |/\.contractedge-deps/)' /proc/self/mountinfo
test ! -e /evaluator && test ! -e /private
for file in "$@"; do
    dir=${file%/*}
    while [ "$dir" != / ]; do
        test -x "$dir"
        stat -c 'DIR %a %u %g %n' "$dir"
        dir=${dir%/*}
        [ -n "$dir" ] || dir=/
    done
    test -f "$file" && test -r "$file"
    stat -c 'FILE %a %u %g %n' "$file"
    printf 'SHA '; sha256sum -- "$file"
done'''


def permission_probe_argv(isolation, adapter, workspace, command, **mount_options):
    # Use the same mounts and resource policy as the candidate. This host-side
    # permission probe has its own interpreter, separate from the scorer.
    argv = isolation.build_candidate_docker_argv(adapter, workspace, command, **mount_options)
    image_at = len(argv) - len(command) - 1
    if argv[image_at:] != [f'{adapter.image}@{adapter.image_digest}', *command] or command[0] != 'sh':
        raise ValueError('Unexpected candidate container command for the read-only permission probe')
    image_name, separator, supplied_digest = adapter.image.partition('@')
    if not image_name or (separator and supplied_digest != adapter.image_digest):
        raise ValueError('Conflicting permission probe image digests')
    image = f'{image_name}@{adapter.image_digest}'
    return [*argv[:image_at], '--entrypoint=/bin/sh', image, *command[1:]]


def registered_source_modes(expected, overrides):
    result = expected.copy()
    for name, mode in overrides.items():
        entry = result.get(name)
        if entry is None or entry['type'] != 'file' or mode not in ('0644', '0664', '0755', '644', '664', '755', 0o644, 0o664, 0o755):
            raise ValueError(f'Unregistered source mode or file: {name}')
        result[name] = {**entry, 'mode': int(mode, 8) if isinstance(mode, str) else mode}
    return result


def verify_registered_broken_source(source, expected, registered_sha256, executor, scratch, archive):
    """Prove older umask-002 locks without staging writable source directories."""
    require_identity(expected, inventory(source), 'A: signed and normalized Broken')
    canonical_sha = executor.source_tree_sha256(source)
    if canonical_sha == registered_sha256:
        return canonical_sha, 'canonical-022'

    # Some registrations were generated under the host's inherited 002 umask.
    # Compare the one known legacy form in a separate, non-mounted copy. Files,
    # links and contents come only from the already verified archive inventory.
    # The historical extractor explicitly chmods directory headers to 0755.
    # Only directories synthesized for members without directory headers
    # inherit the legacy umask.
    with tarfile.open(archive, 'r:*') as tar:
        members = [(PurePosixPath(item.name), item.isdir()) for item in tar]
    roots = {name.parts[0] for name, _ in members if name.parts}
    unwrap = len(roots) == 1 and any(len(name.parts) > 1 or (name.parts and is_dir)
                                     for name, is_dir in members)
    explicit = {'/'.join(name.parts[1:] if unwrap else name.parts)
                for name, is_dir in members if is_dir}
    directories = [name for name, entry in expected.items()
                   if entry['type'] == 'directory' and entry['mode'] == 0o755 and name not in explicit]
    if directories:
        with tempfile.TemporaryDirectory(prefix='registered-broken-mode-', dir=scratch) as temp:
            legacy = Path(temp) / 'source'
            shutil.copytree(source, legacy, symlinks=True)
            for name in directories:
                (legacy / name).chmod(0o775)
            if executor.source_tree_sha256(legacy) == registered_sha256:
                return canonical_sha, 'legacy-002-directory-projection'
    raise ValueError(f'A: prepared Broken physical SHA mismatch {canonical_sha}')


def verify_candidate_sources(staged, sealed, expected):
    # Use the same source-only projection as the Live delivery receipt.
    values={'B': source_tree_sha(staged), 'C': source_tree_sha(sealed)}
    for label, value in values.items():
        if value!=expected:
            raise ValueError(f'{label}: sealed source SHA mismatch {value}, expected {expected}')
    require_identity(inventory(sealed),inventory(staged),'B/C: exact source inventory')
    return values


def remove_probe_mountpoints(source, before, dependency_targets):
    # Docker can leave empty mountpoint directories on the disposable /work bind.
    allowed={'.cache'}
    for target in dependency_targets:
        relative=PurePosixPath(target).relative_to('/work')
        if '..' in relative.parts or not relative.parts:
            raise ValueError(f'Unexpected dependency mount target: {target}')
        allowed.update(str(p) for p in (relative, *relative.parents) if p.parts)
    after=inventory(source)
    created={key for key in allowed if key not in before and key in after
             and after[key]['type']=='directory'}
    require_identity(before,{key: value for key, value in after.items() if key not in created},
                     'B: read probe changed the mounted candidate')
    removed=sorted(created,key=lambda p:(-p.count('/'),p))
    for path in removed:
        (source/path).rmdir()
    require_identity(before,inventory(source),'B: candidate after mountpoint cleanup')
    return removed


def git_tree(source, git_object_store, baseline_tree, scratch):
    if scratch.resolve().is_relative_to(source.resolve()):
        raise ValueError('Git identity scratch must be outside the source tree')
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1')
    with tempfile.TemporaryDirectory(prefix='git-identity-',dir=scratch) as objects:
        subprocess.run(['git','init','--bare','-q',objects],env=env,check=True)
        env.update(GIT_DIR=objects,GIT_WORK_TREE=str(source),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(git_object_store))
        git=['git','-c','core.filemode=true','-c','core.hooksPath=/dev/null']
        subprocess.run(git+['read-tree',baseline_tree],cwd=source,env=env,check=True)
        subprocess.run(git+['add','-A','--','.'],cwd=source,env=env,check=True)
        return subprocess.check_output(git+['write-tree'],cwd=source,env=env,text=True).strip()


def stage_probe_mounts(adapter, executor, temporary):
    if any(item.get('writable') and item['target'] not in SCRATCH_MOUNTS
           for item in adapter.public_mounts):
        raise ValueError('Unexpected writable dependency mount in the frozen scorer')
    readonly, writable = [], []
    for n, item in enumerate(adapter.public_mounts):
        target = item['target']
        scratch = item.get('writable')
        archive = adapter.adapter_path.parent/item['archive']
        directory = executor.safe_extract_archive(archive, temporary/f'public-{n}', item['sha256'])
        if scratch:
            # Match the publisher's scorer only on this freshly extracted tree.
            # The candidate read probe never writes to the sealed source.
            for item in (directory, *directory.rglob('*')):
                if not item.is_symlink():
                    item.chmod((item.stat().st_mode & 0o777) | 0o222)
        (writable if scratch else readonly).append((directory,target))
    return readonly,writable


def stage(plan, scratch, *, reuse=None):
    current=os.umask(0o022)
    os.umask(current)
    if current != 0o022:
        raise ValueError('Staging requires the frozen child umask 022')
    adapter,executor,isolation,patches,models=runpy.run_path(plan['permission_tools'])['tools']()
    if [os.getuid(),os.getgid()]!=plan['launcher_uid_gid']:
        raise ValueError('Staging host UID/GID differs')
    verify_resources(plan)
    broken=Path(plan['broken']['path'])
    patch=Path(plan['patch']['path'])
    if digest(broken)!=plan['broken']['sha256'] or digest(broken)!=adapter.broken_sha256:
        raise ValueError('Signed Broken archive changed')
    if digest(patch)!=plan['patch_sha256']:
        raise ValueError('Sealed patch changed')
    delivery=read(Path(plan['delivery_receipt']))
    if (not delivery['eligible_for_scoring'] or
        delivery['source_sha256']!=[plan['source_sha256_with_permissions']]*2 or
        delivery['replay_index_tree']!=plan['candidate_tree'] or
        delivery['delivery']['baseline_tree']!=plan['baseline_tree'] or
        delivery['delivery']['candidate_tree']!=plan['candidate_tree'] or
        delivery['delivery']['patch_sha256']!=plan['patch_sha256']):
        raise ValueError('Plan differs from the frozen delivery receipt')

    a_scratch=scratch/'original-broken'
    if reuse is None:
        a=executor.safe_extract_archive(broken,a_scratch,adapter.broken_sha256)
    else:
        a=reuse/'original-broken'/'source'
        a_scratch.mkdir(mode=0o700)
    expected=archive_inventory(broken)
    overrides=getattr(adapter, 'source_file_mode_overrides', {})
    normalized=registered_source_modes(expected, overrides)
    if reuse is None and overrides:
        require_identity(expected,inventory(a),'A: signed and normalized archive before published mode overrides')
        for name in overrides:
            (a/name).chmod(normalized[name]['mode'])
    original=inventory(a)
    original_permissions, registration_mode = verify_registered_broken_source(
        a, normalized, plan['broken_source_sha256_with_permissions'], executor, scratch, broken)
    # Only Git objects are read from the historical checkout. Its worktree is
    # never used to verify or materialize pristine Broken.
    git_objects=Path(plan['baseline_git_objects'])
    a_tree=git_tree(a,git_objects,plan['baseline_tree'],scratch)
    if a_tree!=plan['baseline_tree']:
        raise ValueError(f'A: baseline Git tree mismatch {a_tree}')
    print(json.dumps({'stage':'A','archive_sha256':digest(broken),'git_tree':a_tree,
        'source_sha256_with_permissions':original_permissions,'entries':len(original),
        'registered_source_sha256_with_permissions':plan['broken_source_sha256_with_permissions'],
        'registration_mode':registration_mode,
        'normalization':'release helper: directory 0755, regular 0644 or executable 0755, preserve links'},
        ensure_ascii=False),flush=True)

    b=scratch/'candidate-stage'/'source'
    b.parent.mkdir(mode=0o755)
    rule=models.Adapter(case_id=adapter.case_id,patchable_paths=adapter.patchable_paths,
       forbidden_paths=adapter.forbidden_paths,image=adapter.image,image_digest=adapter.image_digest,
       timeout_seconds=adapter.timeout_seconds,resources=adapter.resources)
    sealed=patches.validate_submission(patch.read_bytes(),rule)
    candidate=Path(plan['sealed_candidate_source'])
    if reuse is None:
        shutil.copytree(a,b,symlinks=True)
        require_identity(original,inventory(b),'B: independent pristine copy')
        changed=patches.apply_patch(b,sealed)
        for name in changed:
            if name in overrides:
                path=b/name
                if path.is_symlink() or not path.is_file():
                    raise ValueError('Replayed published mode target is not a regular file')
                path.chmod(normalized[name]['mode'])
        patch_applications=1
    else:
        existing=reuse/'candidate-stage'/'source'
        verify_candidate_sources(existing,candidate,plan['source_sha256_with_permissions'])
        shutil.copytree(existing,b,symlinks=True)
        changed=list(sealed.changed_paths)
        patch_applications=0
    if changed!=plan['changed_paths']:
        raise ValueError(f'Patched paths differ: {changed}')
    require_identity(original,inventory(a),'A: unchanged after B patch')
    observed=inventory(b)
    source_hashes=verify_candidate_sources(b,candidate,plan['source_sha256_with_permissions'])
    b_tree=git_tree(b,git_objects,plan['baseline_tree'],scratch)
    c_tree=git_tree(candidate,git_objects,plan['baseline_tree'],scratch)
    if b_tree!=plan['candidate_tree'] or c_tree!=plan['candidate_tree']:
        raise ValueError(f'B/C: sealed Git tree mismatch {b_tree}, {c_tree}')
    print(json.dumps({'stage':'B/C','patch_sha256':digest(patch),'patch_applications':patch_applications,
         'git_trees':{'B':b_tree,'C':c_tree},'source_sha256_with_permissions':source_hashes,
         'entries':len(observed),'candidate_mode_differences':[],
         'changed_files':{p:{**observed[p],'host_uid':(b/p).stat().st_uid,'host_gid':(b/p).stat().st_gid}
                          for p in changed}},ensure_ascii=False),flush=True)

    # Only the disposable B and public dependency archives are mounted. No
    # scorer, evaluator, case build, or bridge command is executed.
    with tempfile.TemporaryDirectory(prefix='readonly-mounts-',dir=scratch) as temp:
        mounts, writable=stage_probe_mounts(adapter,executor,Path(temp))
        dependency_targets=[target for _,target in (*mounts,*writable)]
        if adapter.source_mount_mode=='readonly':
            isolation.prepare_readonly_mountpoints(b,dependency_targets)
        scratch_check=''.join(f'\ntest -d {shlex.quote(target)} && test -w {shlex.quote(target)}'
                              for _,target in writable)
        cmd=['sh','-c',PROBE+scratch_check,'supplemental-read-only-probe',*[f'/work/{p}' for p in changed]]
        argv=permission_probe_argv(isolation,rule,b,cmd,uid=os.getuid(),gid=os.getgid(),
            readonly_mounts=mounts,writable_mounts=writable,readonly_source=adapter.source_mount_mode=='readonly')
        result=executor.run_container_bounded(argv,90,scratch,max_stdout_bytes=16384,max_stderr_bytes=8192)
        print(json.dumps({'stage':'container_access','argv':argv,'container_stdout':result.stdout,
             'container_stderr':result.stderr,'exit_code':result.returncode,'timed_out':result.timed_out,
             'output_limited':result.output_limited,'model_requests':0,'scorer_invocations':0,
             'official_case_builds':0},ensure_ascii=False),flush=True)
        if result.returncode or result.timed_out or result.output_limited:
            raise ValueError('Candidate container read probe failed')
        reads={p:h for h,p in [line[4:].split(maxsplit=1) for line in result.stdout.splitlines()
                              if line.startswith('SHA ')]}
        if reads!={f'/work/{p}':observed[p]['content'] for p in changed}:
            raise ValueError(f'Container file digests differ: {reads}')
        if f'uid={os.getuid()} gid={os.getgid()}' not in result.stdout:
            raise ValueError('Actual container user differs')
    removed_mountpoints=remove_probe_mountpoints(b,observed,dependency_targets)
    write_once(scratch/'IDENTITY.json',{'status':'VERIFIED','broken_tree':a_tree,'candidate_tree':b_tree,
          'sealed_candidate_tree':c_tree,'broken_source_sha256_with_permissions':original_permissions,
          'registered_broken_source_sha256_with_permissions':plan['broken_source_sha256_with_permissions'],
          'broken_registration_mode':registration_mode,
          'candidate_source_sha256_with_permissions':source_hashes,
          'changed_file_digests':reads,'patch_sha256':digest(patch),'patch_applications':patch_applications,
          'removed_empty_probe_mountpoints':removed_mountpoints,
          'same_configuration_container_readable':True,'model_requests':0,'scorer_invocations':0,
          'official_case_builds':0})


def main():
    if len(sys.argv)==4 and sys.argv[1]=='--qualification':
        path=Path(sys.argv[2]).resolve(strict=True)
        plan=read(path)
        report=path.parent
        if plan['status']!='QUALIFICATION_ONLY' or (report/'AUTHORIZATION.json').exists():
            raise ValueError('Use the frozen qualification-only plan')
        out=report/Path(sys.argv[3]).name
        if not out.name.startswith('qualification-verified'):
            raise ValueError('Use a new qualification-verified evidence directory')
        out.mkdir(mode=0o700)
        with (out/'preflight.stdout').open('xb') as log,(out/'preflight.stderr').open('xb') as err:
            result=run_with_score_umask([sys.executable,__file__,'--stage-fixture',str(path),str(out)],
                                       env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'},
                                       stdout=log,stderr=err,check=False,timeout=240)
        return result.returncode
    if len(sys.argv)==4 and sys.argv[1]=='--stage-fixture':
        path,out=map(Path,sys.argv[2:])
        if (read(path)['status']!='QUALIFICATION_ONLY' or out.resolve().parent!=path.resolve().parent
                or not out.name.startswith('qualification-verified')):
            raise ValueError('Fixture staging must be restricted to qualification')
        stage(read(path),out,reuse=path.parent/'qualification')
        return 0
    if len(sys.argv)==4 and sys.argv[1]=='--recovery-check':
        from recovery_score_gate import verify
        # The probe helper reads the plan from the first positional argument.
        del sys.argv[1]
        path, scratch = map(Path,sys.argv[1:])
        plan = read(path)
        verify(plan,path)
        if not all(digest(Path(name)) == value for name,value in plan['files'].items()):
            raise ValueError('A frozen recovery file changed')
        stage(plan,scratch)
        return 0
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('freeze',type=Path)
    p.add_argument('scratch',type=Path)
    args=p.parse_args()
    plan=read(args.freeze)
    if plan['status']!='PREPARED_NOT_AUTHORIZED':
        raise ValueError('Wrong supplemental freeze')
    claimed_freeze(args.freeze, plan)
    stage(plan,args.scratch)
    return 0

if __name__=='__main__':
    raise SystemExit(main())
