"""Run a locked, independently authorized release batch in a supervised service.

Preparing or checking a batch does not authorize it. The operator supplies the
actual approval source in a separate UTF-8 file bound into the execution lock.
"""
import argparse
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from contractedge.dataset.benchmark import file_sha as digest
from contractedge.execution.live_supervision import require_successful_exit
from contractedge.execution.process_receipt import write_receipt
from contractedge.execution import frozen_scratch
import round_guard
from contractedge.graph_repair.harness import bridge_checks, delivery_isolation, ordinary_batch, post_edit_public_pair
from live import HERE, SYSTEM, private, source_id, verified_plan

SCRIPTS = SYSTEM / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from supplemental_score_launch import (
    PAIR_EXITS, approval_binding, authorization_path, validated_approval,
)

LIVE = HERE / 'live.py'
SCORE_ADMIN = HERE / 'score_admin.py'
SCORE_LAUNCH = SCRIPTS / 'supplemental_score_launch.py'


def load(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write(path, record):
    path.parent.mkdir(exist_ok=True, mode=0o700)
    write_receipt(path, record)


def write_exact(path, payload):
    # An authorization is a strict protocol object. Process receipt metadata
    # belongs in its separate sidecar, and neither artifact may replace another.
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False) as stream:
        scratch=Path(stream.name)
        try:
            json.dump(payload,stream,ensure_ascii=False,indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
            os.link(scratch,path)
        finally:
            scratch.unlink()
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def register_live(draft_path, approval, sidecar, *, slot, item, freeze, lock, source,
                  calls_per_arm=post_edit_public_pair.DEFAULT_CALLS, arm_micro_cny=7_200_000):
    auth=load(draft_path)
    require(auth['status']=='DRAFT_NOT_AUTHORIZED' and 'source' not in auth and 'utc' not in auth
            and auth['comparison_freeze_sha256']==freeze and auth['arm']==item['arm']
            and auth['case_id']==item['id'] and auth['run_id']==Path(item['live_out']).name
            and auth['out']==item['live_out'] and auth['max_calls']==calls_per_arm
            and auth['cap_micro_cny']==auth['funding_cap_micro_cny']==arm_micro_cny,
            'Independent authorization does not match this slot, cap or freeze')
    require(isinstance(source, str) and bool(source.strip()),'Approval source is required')
    require(not sidecar.exists() and not sidecar.is_symlink(),'Existing authorization sidecar')
    write_exact(approval,{**auth,'status':'AUTHORIZED','source':source})
    write(sidecar,{'slot':slot,'batch_freeze_sha256':freeze,'execution_lock_sha256':lock,
                   'draft_sha256':digest(draft_path),'authorization_sha256':digest(approval)})


def stage(log, slot, name, argv):
    stem = log / f'{slot}.{name}'
    write(Path(str(stem) + '.started.json'), {'argv': argv})
    start = time.monotonic()
    stdout = Path(str(stem) + '.stdout')
    env = {**os.environ, 'MSWEA_SILENT_STARTUP': '1'}
    with stdout.open('xb') as so, Path(str(stem) + '.stderr').open('xb') as se:
        with subprocess.Popen(argv, cwd=SYSTEM, stdin=subprocess.DEVNULL,
                              stdout=so, stderr=se, umask=0o022, env=env) as proc:
            write(Path(str(stem) + '.process.json'), {'pid': proc.pid, 'ppid': os.getpid()})
            code = proc.wait()
    write(Path(str(stem) + '.exit.json'), {'exit_code': code, 'elapsed_seconds': time.monotonic() - start})
    return code, stdout


def required(log, slot, name, argv):
    code, stdout = stage(log, slot, name, argv)
    require(code == 0, f'{slot} {name} exited {code}')
    return stdout


def slot_args(batch, freeze, slot):
    return ['--batch', str(batch), '--freeze', freeze, '--slot', slot]


def register_score(score_freeze, sidecar, *, prepared_sha, batch_freeze, slot, case, source):
    wire = score_freeze.read_bytes()
    freeze_sha = sha256(wire).hexdigest()
    require(freeze_sha == prepared_sha, 'Score freeze differs from the preparation receipt')
    plan = json.loads(wire)
    live, output = (Path(case[k]) for k in ('live_out', 'score_out'))
    patch = live / 'candidate.patch'
    patch_sha = digest(patch)
    approval = authorization_path(score_freeze)
    require(plan['authorization_path'] == str(approval) and plan['slot'] == slot
            and plan['case_id'] == case['id'] and plan['live_freeze_sha256'] == batch_freeze
            and plan['reference_live_run'] == live.name and plan['run_id'] == output.name
            and plan['output'] == str(output) and plan['status'] == 'PREPARED_NOT_AUTHORIZED'
            and plan['patch_sha256'] == patch_sha and plan['patch'] == {'path': str(patch), 'sha256': patch_sha}
            and plan['adapter_sha256'] == case['score_assets']['adapter_sha256']
            and plan.get('result_contract') == case['score_assets'].get('result_contract'),
            'Score registration does not bind the sealed slot')
    require(isinstance(source, str) and bool(source.strip()), 'Approval source is required')
    require(not sidecar.exists() and not sidecar.is_symlink(), 'Existing authorization sidecar')
    write_exact(approval, {**approval_binding(plan, freeze_sha), 'source': source})
    _, binding = validated_approval(score_freeze, approval)
    require(binding['freeze_sha256'] == freeze_sha, 'Score freeze changed during approval registration')
    write(sidecar, {'slot': slot, 'batch_freeze_sha256': batch_freeze, 'live_id': live.name,
                    'score_id': output.name, 'score_freeze': str(score_freeze),
                    'score_freeze_sha256': freeze_sha, 'patch_sha256': patch_sha,
                    'authorization': str(approval), 'authorization_sha256': binding['approval_sha256']})
    return approval


def score_sealed_slot(batch, log, freeze, slot, source, *, qualification=False):
    plan, row = verified_plan(batch, freeze, slot, qualification=qualification)
    case = row['slot']
    live, score = (Path(case[k]) for k in ('live_out', 'score_out'))
    require_successful_exit(live, batch / 'live-supervision' / slot, slot=slot, freeze=freeze)
    flag = ['--qualification'] if qualification else []
    prepared = required(log, slot, 'score-bind', [
        sys.executable, str(SCORE_ADMIN), *slot_args(batch, freeze, slot), *flag])
    score_freeze = batch / 'pending-score-bindings' / slot / 'FREEZE.json'
    prepared_path, bound = prepared.read_text().splitlines()[-2:]
    receipt = json.loads(bound)
    require(prepared_path == str(score_freeze) and receipt['run_id'] == score.name,
            'Score preparation emitted a different slot or binding path')
    approval = register_score(score_freeze, log / f'{slot}.score-approval-receipt.json',
                              prepared_sha=receipt['freeze_sha256'], batch_freeze=freeze,
                              slot=slot, case=case, source=source)
    code, _ = stage(log, slot, 'score', [sys.executable, str(SCORE_LAUNCH), '--freeze', str(score_freeze),
                                          '--authorization', str(approval), *flag])
    if code != 0 and not (score/'INVOCATION.json').exists():
        from host_admission import ResourcePaused
        for phase in ('before-score-claim','before-scorer-start'):
            journal=sorted((score_freeze.parent/'resource-wait'/phase).glob('*.json'))
            if journal and load(journal[-1])['state']=='PAUSED_FOR_RESOURCE':
                raise ResourcePaused(f'{slot} {phase} paused for resources')
    scored = load(score / 'RESULT.json')
    require(code == PAIR_EXITS.get((scored['status'], scored.get('reason'))) == scored['exit_code'],
            f'{slot} scoring did not return a recognized behavior result (exit {code})')
    ordinary_batch.require_predecessor(case, digest(Path(plan['resources'])), bind_run=True, fusion=True)
    state = {'status': 'COMPLETED', 'patch_sha256': scored['patch_sha256'], 'score': scored}
    if qualification:
        state['qualification_only'] = True
    write(log / f'{slot}.completion.json', state)
    return state


def run(lock_path, lock_digest, provider):
    root = lock_path.parent
    batch, log = root / 'batch', root / 'logs'
    require(digest(lock_path) == lock_digest, 'Operator lock mismatch')
    lock = load(lock_path)
    for name, expected in lock['files'].items():
        require(digest(Path(name)) == expected, f'Locked evidence drift: {Path(name).name}')
    source_path = root / 'APPROVAL_SOURCE.txt'
    required_files = (source_path, Path(__file__).resolve(), batch/'freeze.json', root/'HISTORY.json',
                      provider, LIVE, SCORE_ADMIN, SCORE_LAUNCH, HERE/'score_permission_probe.py',
                      HERE/'score_permission_tools.py', SCRIPTS/'supplemental_score_preflight.py',
                      SCRIPTS/'supplemental_baseline.py')
    require({str(p) for p in required_files} <= lock['files'].keys(),
            'Lock must bind the approval source, Live and score inputs, and the actual release wrappers')
    source = source_path.read_text().strip()
    require(bool(source), 'Approval source is required')
    commit = subprocess.check_output(['git', '-C', str(SYSTEM), 'rev-parse', 'HEAD'], text=True).strip()
    require(commit == lock['system_commit'] and source_id() == lock['implementation_sha256'],
            'Runtime identity mismatch')
    freeze = lock['batch_freeze_sha256']
    order = lock['order']
    require(bool(order) and len(set(order)) == len(order), 'Invalid locked slot order')
    state = {}
    round_digest = lock.get('round_sha256')
    for slot in order:
        plan, row = verified_plan(batch, freeze, slot)
        require(plan['order'] == order and plan['mode'] in ('pairs', ordinary_batch.BASELINE_MODE, ordinary_batch.RESEARCH_MODE, bridge_checks.MODE, post_edit_public_pair.MODE), 'Frozen order mismatch')
        paths = [Path(row['slot'][key]) for key in ('live_out', 'score_out')]
        paths.extend([batch / 'live-supervision' / slot, batch / 'pending-score-bindings' / slot,
                      root / 'approvals' / f'{slot}.live.json'])
        require(not any(p.exists() or p.is_symlink() for p in paths), 'Existing claim or approval')
        state[slot] = {'status': 'NOT_STARTED'}
    round_plan = ordinary_batch.read(batch/'freeze.json')
    if 'scratch_root' in round_plan:
        frozen_scratch.bind(round_plan['scratch_root'])
    from host_admission import ResourcePaused, WAIT_POLICY, check_slot, wait
    whole = Path(round_plan['round_unit']['root']) if round_plan.get('round_unit') else None
    waiting=whole is not None and load(whole/'SELECTION.json').get('resource_wait_policy')==WAIT_POLICY
    index = load(whole/'ROUND.json') if waiting else round_guard.verify(round_plan, batch, freeze, round_digest)

    def admission(slot, stage, score=False):
        row=round_plan['slots'][slot]
        item=index['units'][round_plan['round_unit']['number']-1]
        phases=row['slot']['phases']
        floors=({dev:ordinary_batch.add(value,phases['score_start_margin'].get(dev,ordinary_batch.EMPTY))
                 for dev,value in phases['score_required_free'].items()} if score else item['required_suffix_by_slot'][slot])
        topo=load(Path(round_plan['resources']))['topology']
        layout={role:record['path'] for role,record in topo.items()}
        return wait(log/'resource-wait'/slot/stage,slot,stage,lambda:check_slot(
                    row,floors=floors,topology=topo,layout=layout), identity={
                        'unit_freeze_sha256':freeze,'execution_lock_sha256':lock_digest,
                        'live_id':Path(row['slot']['live_out']).name,'score_id':Path(row['slot']['score_out']).name})

    technical = None
    if index is not None:
        whole = Path(round_plan['round_unit']['root'])
        approval_sha = round_guard.verify_approval(whole, index, round_digest, source)
        require(lock['files'].get(str(whole/round_guard.INDEX)) == round_digest
                and lock['files'].get(str(whole/round_guard.APPROVAL)) == approval_sha,
                'Unit execution lock must bind the authorized ordered round')
        from technical_stop_continuation import KEY as TECHNICAL_KEY, claim_continuation
        technical = load(whole/'SELECTION.json').get(TECHNICAL_KEY)
        if waiting:
            require(lock['files'].get(str(HERE/'host_admission.py'))==digest(HERE/'host_admission.py')
                    and lock['files'].get(str(whole/'SELECTION.json'))==digest(whole/'SELECTION.json'),
                    'Unit lock must bind resource waiting')
            try:
                admission(order[0],'before-unit')
            except ResourcePaused as exc:
                write(log/'BATCH_RESOURCE_PAUSE.json',{'state':'PAUSED_FOR_RESOURCE','slots':state,
                      'slot':order[0],'detail':str(exc)})
                raise
            round_guard.verify(round_plan,batch,freeze,round_digest,resources=False)
        if technical is not None:
            require(all(lock['files'].get(str(path))==digest(path) for path in (
                whole/'SELECTION.json',HERE/'technical_stop_continuation.py',HERE/'host_admission.py',
                Path(technical['stop_path']))),'Execution lock lacks the technical continuation and resource gate')
            from host_admission import check_slot
            if not waiting:
                write(log/'host-before-unit.json',check_slot(round_plan['slots'][order[0]]))
            claim_continuation(technical,whole,round_digest,round_plan['round_unit']['number'],write_exact)
        round_guard.exclusive_claim(root/round_guard.CLAIM, write_exact, freeze, round_digest, lock_digest)
        round_guard.verify(round_plan, batch, freeze, round_digest,resources=not waiting)
    write(log / 'BATCH_STARTED.json', {'pid': os.getpid(), 'lock_sha256': lock_digest,
                                       'batch_freeze_sha256': freeze, 'order': order})
    approvals = root / 'approvals'
    approvals.mkdir(exist_ok=True, mode=0o700)
    prefix = [sys.executable, str(LIVE)]
    binding = ['--provider', str(provider), '--history', str(root / 'HISTORY.json')]
    for slot in order:
        bound_source = f'{source} Batch freeze {freeze}; execution lock {lock_digest}; slot {slot}.'
        ident = slot_args(batch, freeze, slot)
        if round_digest is not None:
            ident += ['--round-sha256', round_digest]
        try:
            if waiting:
                admission(slot,'before-live')
            elif technical is not None:
                write(log/f'{slot}.host-before-live.json',check_slot(round_plan['slots'][slot]))
            preflight = load(required(log, slot, 'preflight', prefix + ['preflight', *ident]))
            require(preflight['status'] == 'PASS' and not preflight['shortfalls'], 'Failed current site gate')
            draft, approval = (approvals / f'{slot}.{suffix}.json' for suffix in ('draft', 'live'))
            required(log, slot, 'draft', prefix + ['draft', *ident, *binding, '--out', str(draft)])
            register_live(draft, approval, log / f'{slot}.live-approval-receipt.json', slot=slot,
                          item=plan['slots'][slot]['slot'], freeze=freeze, lock=lock_digest, source=bound_source,
                          calls_per_arm=index['limits']['calls_per_arm'] if index else post_edit_public_pair.DEFAULT_CALLS,
                          arm_micro_cny=index['limits']['arm_micro_cny'] if index else 7_200_000)
            if waiting:
                admission(slot,'before-first-dispatch')
            live_argv = prefix + ['execute', *ident, *binding, '--authorized', str(approval)]
            code, _ = stage(log, slot, 'live', live_argv)
            if code == 2 and index is not None and index.get('delivery_policy') == delivery_isolation.POLICY:
                isolated = delivery_isolation.register(batch,slot,plan['slots'][slot]['slot'],
                                                        round_digest=round_digest,unit_digest=freeze,qualification=False)
                state[slot] = {k:isolated[k] for k in ('status','behavior','score_state','accounting','retained')}
                state[slot]['receipt_sha256'] = digest(delivery_isolation.receipt_path(batch,slot))
                continue
            require(code == 0, f'{slot} live exited {code}')
            if index is not None:
                round_guard.verify(round_plan, batch, freeze, round_digest, resources=False)
            if waiting:
                admission(slot,'before-score-binding',score=True)
            elif technical is not None:
                write(log/f'{slot}.host-before-score.json',check_slot(round_plan['slots'][slot]))
            state[slot] = score_sealed_slot(batch, log, freeze, slot, bound_source)
        except ResourcePaused as exc:
            state[slot]={'status':'PAUSED_FOR_RESOURCE','detail':str(exc)}
            write(log/'BATCH_RESOURCE_PAUSE.json',{'state':'PAUSED_FOR_RESOURCE','slots':state})
            raise
        except Exception as exc:
            state[slot] = {'status': 'EXCEPTION_STOP', 'detail': str(exc)}
            write(log / 'BATCH_TERMINAL.json', {'state': 'STOPPED', 'slots': state})
            raise
    state_name = 'CLOSED_WITH_ISOLATION' if any(
        a['status'] == delivery_isolation.STATUS for a in state.values()) else 'COMPLETED'
    write(log / 'BATCH_TERMINAL.json', {'state': state_name, 'slots': state})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', required=True, type=Path)
    parser.add_argument('--lock-sha256', required=True)
    parser.add_argument('--provider', required=True, type=Path)
    parser.add_argument('--heavy-slots', type=int, default=1, choices=range(1, 9),
                        help='concurrent batches allowed on this account; small experiments only')
    args = parser.parse_args()
    lock = private(args.lock)
    unit = load(lock.parent/'batch/freeze.json').get('round_unit', {})
    if unit.get('delivery_policy') == delivery_isolation.POLICY:
        from recover_delivery import exclusive_activity
        activity = exclusive_activity(Path(unit['root']))
    else:
        activity = nullcontext()
    coordination = nullcontext()
    if unit:
        from technical_stop_continuation import KEY as TECHNICAL_KEY
        from host_admission import WAIT_POLICY
        selection=load(Path(unit['root'])/'SELECTION.json')
        if TECHNICAL_KEY in selection or selection.get('resource_wait_policy')==WAIT_POLICY:
            from host_admission import exclusive_heavy_slot
            coordination = exclusive_heavy_slot(args.heavy_slots)
    with activity, coordination:
        run(lock, args.lock_sha256, private(args.provider))
