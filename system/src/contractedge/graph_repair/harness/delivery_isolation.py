"""Fail-closed serial exception evidence for a stopped Live candidate."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import live_supervision
from contractedge.execution.process_receipt import write_receipt
from contractedge.graph_repair.harness import rerun_standard

POLICY = 'verified-local-delivery-isolation.v1'
CACHE_ONLY = 'CPYTHON_IMPORT_CACHE_ONLY'
STATUS = 'ISOLATED_LOCAL_TECHNICAL_FAILURE'
# CPython final-series PEP 3147 tags and magic values. No marshal load is used.
MAGICS = {'310': b'o\r\r\n', '311': b'\xa7\r\r\n'}
CACHE_NAME = re.compile(r'(.+)\.cpython-(310|311)(?:\.opt-([12]))?\.pyc')


def read(path):
    return json.loads(path.read_bytes())


def metadata(path, info):
    if stat.S_ISREG(info.st_mode):
        body = {'kind':'file','sha256':file_sha(path)}
    elif stat.S_ISDIR(info.st_mode):
        body = {'kind':'directory'}
    elif stat.S_ISLNK(info.st_mode):
        body = {'kind':'symlink','target':os.readlink(path)}
    else:
        raise ValueError(f'Unsupported evidence entry: {path}')
    return {**body,'mode':stat.S_IMODE(info.st_mode)}


def classify(source, replay, index, policy, deadline):
    """Classify only an intact replay plus narrowly scoped, retained cache files."""
    from contractedge.graph_repair.harness.common_entry import delivery_entries, frozen_ignore_rules, git
    from contractedge.graph_repair.harness.common_runtime import remaining
    from contractedge.graph_repair.submit import matches

    a, b = (delivery_entries(p, exclude_git=True) for p in (source,replay))
    if b.keys() - a.keys():
        return None
    files, directories = {}, set()
    paths = a.keys() - b.keys()
    tracked = set(git(source,deadline,'ls-files','-z',index=index).split(b'\0'))
    for rel in sorted(paths):
        remaining(deadline)
        name = rel.as_posix()
        info = a[rel]
        if ('.git' in rel.parts or os.fsencode(name) in tracked
                or any(matches(name,policy.get(key,())) for key in ('allowed_paths','forbidden_paths'))):
            return None
        if stat.S_ISDIR(info.st_mode):
            directories.add(rel)
            continue
        match = CACHE_NAME.fullmatch(rel.name)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o644
                or not 16 < info.st_size <= 4*1024*1024 or rel.parent.name != '__pycache__' or not match):
            return None
        module = rel.parent.parent / (match[1]+'.py')
        if module not in b or not stat.S_ISREG(b[module].st_mode) or b[module].st_size > 4*1024*1024:
            return None
        with (source/rel).open('rb') as stream:
            header = stream.read(16)
        if header[:4] != MAGICS[match[2]] or int.from_bytes(header[4:8],'little') not in (0,1,3):
            return None
        files[name] = {**metadata(source/rel,info),'bytes':info.st_size,'source':module.as_posix(),
                       'source_sha256':file_sha(replay/module),'python':match[2],'optimize':int(match[3] or 0)}
    if not files or directories - {Path(name).parent for name in files}:
        return None
    try:
        ignore = frozen_ignore_rules(replay,{os.fsencode(n) for n in files},deadline)
    except (ValueError, subprocess.CalledProcessError):
        return None
    for rel in sorted(b):
        remaining(deadline)
        if metadata(source/rel,a[rel]) != metadata(replay/rel,b[rel]):
            return None
    return {'type':CACHE_ONLY,'files':files,'directories':sorted(str(p) for p in directories),
            'frozen_ignore':{os.fsdecode(k):v for k,v in ignore.items()}}


def _no_score(batch, slot, case):
    root = batch.parent/'logs'
    paths = [Path(case['score_out']),batch/'pending-score-bindings'/slot]
    paths.extend(root.glob(slot+'.score*'))
    if any(p.exists() or p.is_symlink() for p in paths):
        raise ValueError('Scoring state is present or indeterminate')


def _inventory(roots, device):
    from contractedge.graph_repair.harness.common_entry import delivery_entries

    files, nodes = {}, {}
    for root in roots:
        if root.is_symlink() or not root.is_dir() or root.resolve()!=root:
            raise ValueError('Invalid retained evidence directory')
        for path, info in [(root,root.lstat()), *(
                (root/rel,i) for rel,i in delivery_entries(root).items())]:
            if info.st_dev != device:
                raise ValueError('Retained evidence escapes the frozen device')
            files[str(path)] = metadata(path,info)
            nodes[info.st_dev,info.st_ino] = info.st_blocks * 512
    return files, {'device':str(device),'physical_bytes':sum(nodes.values()),'inodes':len(nodes)}


def _transport(live, settled, qualification):
    requests = read(live/'requests.json')
    attempts = live/'provider-attempts'
    count = len(settled)
    if len(requests)!=count or (count==0 and not qualification):
        raise ValueError('Missing or inconsistent request journal')
    if count == 0 and qualification and not attempts.exists():
        return
    if set(p.name for p in attempts.iterdir())!={f'{n:02}' for n in range(1,count+1)}:
        raise ValueError('Missing or unrecognized transport attempt')
    for path in sorted(attempts.iterdir()):
        wire = file_sha(path/'request.body')
        if (wire!=read(path/'attempt.json')['body_sha256']
                or wire!=read(path/'transport_entry.json')['body_sha256']
                or file_sha(path/'response.body')!=read(path/'transport_result.json')['response_sha256']):
            raise ValueError('Transport evidence does not match its journal')


def _writer_gate(live, log, closed, marker, slot, unit_digest, authorization_digest):
    i = live_supervision.inspect(live,log)
    end = i['exit'] or {}
    binding = (i['intent'] or {}).get('binding',{})
    if (binding.get('slot')!=slot or binding.get('freeze_sha256')!=unit_digest
            or (authorization_digest and binding.get('authorization_sha256')!=authorization_digest)
            or (i['intent'] or {}).get('run_path')!=str(live) or i['controller_process_state']!='GONE'
            or i['supervisor_process_state']!='GONE' or end.get('exit_code')!=2
            or any(end.get(k) is not None for k in ('signal','supervisor_received_signal','launch_error'))
            or closed.get('status')!='CONFIRMED' or closed.get('dispatch_closed') is not True
            or closed.get('remaining')!=[] or marker['writer_closure_at_monotonic']!=closed['confirmed_at_monotonic']):
        raise ValueError('Local delivery failure lacks a confirmed controller/writer stop')
    for launcher in i['observed']['public_launchers']:
        if launcher['process_state']=='ALIVE' or not launcher['collected']:
            raise ValueError('Public helper is not proven stopped')
    containers=subprocess.check_output(['docker','ps','-aq','--no-trunc'],text=True,timeout=20).split()
    if set(closed['removed']) & set(containers):
        raise ValueError('An arm writer container still exists')
    if containers:
        detail=json.loads(subprocess.check_output(['docker','inspect',*containers],timeout=25))
        for container in detail:
            for mount in container.get('Mounts',[]):
                if mount.get('RW') and mount.get('Type')=='bind':
                    src=Path(mount['Source']).resolve()
                    if live.is_relative_to(src) or src.is_relative_to(live):
                        raise ValueError('An active container still has a writable arm mount')


def _record(batch, slot, case, *, round_digest, unit_digest, qualification):
    from contractedge.graph_repair.harness.common_entry import git
    from contractedge.graph_repair.harness.ordinary_batch import verify_scoring_assets

    # Both the parent and the unit are immutable inputs even during revalidation.
    freeze=batch/'freeze.json'
    if file_sha(freeze)!=unit_digest:
        raise ValueError('Wrong isolation unit freeze')
    plan=read(freeze)
    units=plan['round_unit']
    index=Path(units['root'])/'ROUND.json'
    if (file_sha(index)!=round_digest or units.get('delivery_policy')!=POLICY
            or read(index).get('delivery_policy')!=POLICY
            or plan.get('qualification_only',False)!=qualification
            or plan['slots'][slot]['slot']!=case):
        raise ValueError('Wrong isolation round, policy or slot')
    registered=read(index)['units'][units['number']-1]
    if registered['freeze_sha256']!=unit_digest or not any(
            row['slot']==slot and row['live_id']==Path(case['live_out']).name
            and row['score_id']==Path(case['score_out']).name for row in registered['slots']):
        raise ValueError('Local isolation does not belong to the frozen arm')
    claim=read(batch.parent/'ROUND_UNIT_CLAIM.json')
    if claim['round_sha256']!=round_digest or claim['freeze_sha256']!=unit_digest:
        raise ValueError('Local isolation requires its actual unit claim')
    for name,digest in plan['files'].items():
        if file_sha(Path(name))!=digest:
            raise ValueError('Frozen shared asset changed after the local failure')
    verify_scoring_assets([case])
    live=Path(case['live_out'])
    log=batch/'live-supervision'/slot
    _no_score(batch,slot,case)
    result=read(live/'result.json')
    marker=result['delivery'].get('local_failure')
    if (result['delivery']['status']!='UNCONFIRMED' or not marker or marker.get('type')!=CACHE_ONLY
            or result['run_status'] not in ('BudgetStop','Submitted')
            or (live/'provider_stop.json').exists() or (live/'candidate.patch').exists()
            or (live/'delivery.json').exists()):
        raise ValueError('Failure is not a registered local delivery exception')
    stage=read(batch.parent/'logs'/f'{slot}.live.exit.json')
    if stage['exit_code']!=2:
        raise ValueError('Local exception requires the observed Live exit')
    preflight=read(live/'batch_preflight.json')
    paid=read(live/'paid_claim.json')
    if (preflight['status']!='PASS' or preflight['case_id']!=case['id'] or preflight['run_id']!=live.name
            or preflight['batch_manifest_sha256']!=file_sha(Path(plan['resources']))
            or paid['run_id']!=live.name or paid.get('qualification_only',False)!=qualification
            or read(live/'identity.json')['profile_sha256']!=file_sha(Path(case['profile']))):
        raise ValueError('Local exception Live identity differs from its frozen arm')
    ledger=read(live/'money.json')['calls']
    arm_profile=read(Path(case['profile']))
    limits=rerun_standard.arm_limits(rerun_standard.enabled(arm_profile))
    close=read(live/'generation_closed.json')
    if (close['closed'] is not True or close['run_status']!=result['run_status']
            or close['model_calls']!=len(ledger) or close['transport_entries']!=len(ledger)
            or any(c['status']!='SETTLED' for c in ledger)
            or not rerun_standard.check_arm_ledger(arm_profile, ledger)):
        raise ValueError('Local failure has unknown or inconsistent model settlement')
    authorization_digest=None
    _transport(live,ledger,qualification)
    if not qualification:
        from round_guard import verify_approval

        approval=batch.parent/'approvals'/f'{slot}.live.json'
        lock_path=batch.parent/'EXECUTION_LOCK.json'
        lock=read(lock_path)
        top_approval=Path(units['root'])/'ROUND_APPROVAL.json'
        source=(batch.parent/'APPROVAL_SOURCE.txt').read_text().strip()
        approval_sha=verify_approval(Path(units['root']),read(index),round_digest,source)
        authorized=read(approval)
        authorization_digest=file_sha(approval)
        if (file_sha(lock_path)!=claim['lock_sha256'] or lock['round_sha256']!=round_digest
                or lock['batch_freeze_sha256']!=unit_digest or lock['files'].get(str(top_approval))!=approval_sha
                or authorization_digest!=paid.get('authorization_sha256')
                or authorized['status']!='AUTHORIZED' or authorized['run_id']!=live.name
                or authorized['out']!=str(live) or authorized['arm']!=case['arm']
                or authorized['comparison_freeze_sha256']!=unit_digest
                or authorized['cap_micro_cny']!=limits['arm_micro_cny']
                or authorized['max_calls']!=limits['calls_per_arm']
                or any(type(c.get('reserved_micro_cny')) is not int
                       or not c['charged_micro_cny']<=c['reserved_micro_cny']<=limits['reservation_micro_cny']
                       for c in ledger)):
            raise ValueError('Local exception claim, original approval or reservation changed')
        actions=[json.loads(line) for line in (live/'tools.jsonl').read_text().splitlines()]
        if not actions or not isinstance(read(live/'trajectory.json'),list):
            raise ValueError('Local exception is missing its action or trajectory evidence')
    _writer_gate(live,log,read(live/'writer_closure.json'),marker,slot,unit_digest,authorization_digest)
    patch=live/'candidate.pending.patch'
    work,replay=(Path(read(live/n/'workspace.json')['source_root']) for n in ('candidate','clean-broken'))
    if not all(x.resolve()==x and x.is_relative_to(live/n) for x,n in zip((work,replay),('candidate','clean-broken'))):
        raise ValueError('Candidate or replay escaped the retained arm')
    deadline=time.monotonic()+300
    policy=read(live/'cleanup-input/run.json')['policy']
    candidate=classify(work,replay,live/'delivery.index',
                       {'allowed_paths':policy['patchable_paths'],'forbidden_paths':policy['forbidden_paths']},deadline)
    if (not candidate or candidate!=marker['classification'] or file_sha(patch)!=marker['patch_sha256']
            or git(replay,deadline,'write-tree').decode().strip()!=marker['candidate_tree']
            or git(work,deadline,'write-tree',index=live/'delivery.index').decode().strip()!=marker['candidate_tree']):
        raise ValueError('Candidate, patch or replay differs from the local-failure witness')
    inventory,retention=_inventory((live,log),batch.stat().st_dev)
    return {'status':STATUS,'behavior':'UNKNOWN','score_state':'NEVER_STARTED',
            'round_sha256':round_digest,'unit_sha256':unit_digest,'slot':slot,
            'live_id':live.name,'score_id':Path(case['score_out']).name,'qualification_only':qualification,
            'live':str(live),'candidate':str(work),'replay':str(replay),'failure':marker,
            'accounting':{'settled_calls':len(ledger),'settled_micro_cny':sum(c['charged_micro_cny'] for c in ledger),
                          'unknown_reservations':0},
            'retained':retention,'evidence':inventory}


def receipt_path(batch, slot):
    return batch/'isolated-failures'/f'{slot}.json'


def register(batch, slot, case, **scope):
    path=receipt_path(batch,slot)
    record=_record(batch,slot,case,**scope)
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    root=Path(read(batch/'freeze.json')['round_unit']['root'])
    if any(root.glob('unit-*/batch/isolated-failures/*.json')):
        raise ValueError('A second registered cache failure requires shared-cause review')
    path.parent.mkdir(mode=0o700,exist_ok=True)
    if path.parent.is_symlink():
        raise ValueError('Invalid local-failure receipt directory')
    # Flush the closed evidence before an immutable receipt can unlock a successor.
    for name, entry in reversed(list(record['evidence'].items())):
        if entry['kind'] != 'symlink':
            flags = os.O_RDONLY | os.O_NOFOLLOW
            if entry['kind'] == 'directory':
                flags |= os.O_DIRECTORY
            fd = os.open(name,flags)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    write_receipt(path,record)
    return record


def verify(batch, slot, case, **scope):
    path=receipt_path(batch,slot)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Invalid local-failure receipt path')
    actual=read(path)
    actual.pop('utc',None)
    if actual!=_record(batch,slot,case,**scope):
        raise ValueError('Local-failure receipt does not match the retained arm')
    return actual
