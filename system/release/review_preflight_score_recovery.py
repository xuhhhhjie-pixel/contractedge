"""Prove the provenance of a first-score recovery proposal without executing scoring."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import round_guard
from baseline_score_successor import verified_score_successor
from contractedge.execution import live_supervision
from contractedge.execution.process_receipt import process_state
from contractedge.graph_repair.harness import delivery_isolation, ordinary_batch
from contractedge.graph_repair.harness.common_checks import source_tree_sha

SYSTEM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYSTEM / 'scripts'))
import recovery_score_gate
import supplemental_score_launch as launch
from supplemental_score_preflight import git_tree

SCHEMA = 'contractedge.release_preflight_first_score_review.v1'
SCORE_FILES = {'CLAIM.json', 'RESULT.json', 'preflight.stdout', 'preflight.stderr'}
SCORE_LOGS = {'score-bind.exit.json', 'score-bind.process.json', 'score-bind.started.json',
              'score-bind.stderr', 'score-bind.stdout', 'score-approval-receipt.json',
              'score.exit.json', 'score.process.json', 'score.started.json', 'score.stderr', 'score.stdout'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_file(path):
    require(path.is_file() and not path.is_symlink() and path.resolve(strict=True) == path,
            f'Expected real evidence file: {path.name}')
    return launch.read(path)


def require_absent(*paths):
    for path in paths:
        require(not path.exists() and not path.is_symlink(), f'Possible prior scoring or recovery: {path.name}')


def zero_score_result(score, expected_claim, launcher_exit):
    """A claimed preflight with more than the known receipt set is indeterminate."""
    require(score.resolve(strict=True) == score and score.is_dir(), 'Invalid historical score directory')
    require({p.name for p in score.iterdir()} == SCORE_FILES, 'Score directory includes unexpected evidence or a partial attempt')
    require(all(p.is_file() and not p.is_symlink() for p in score.iterdir()), 'A score receipt is indirect or nonregular')
    require(read_file(score / 'CLAIM.json') == expected_claim, 'Historical score claim differs')
    require(type(launcher_exit) is int and launcher_exit > 0, 'Score launcher did not report a preflight error')
    result = read_file(score / 'RESULT.json')
    require(type(result.get('scorer_invocations')) is int and type(result.get('exit_code')) is int
            and result == {'status':'PREFLIGHT_FAILED','scorer_invocations':0,'exit_code':launcher_exit},
            'No definitive zero-invocation preflight failure')
    return {p.name: launch.digest(p) for p in sorted(score.iterdir())}


def helm_probe_failure(path, plan):
    records = [json.loads(line) for line in path.read_bytes().splitlines()]
    require([row['stage'] for row in records] == ['A','B/C','container_access'],
            'Historical permission check stages are incomplete')
    broken, delivery, access = records
    image = next((arg for arg in access['argv'] if arg.startswith('alpine/helm@sha256:')), '')
    require(image and image.split('@')[1] in plan['images']
            and access['argv'][access['argv'].index(image)+1:][:2] == ['sh','-c']
            and not any(arg.startswith('--entrypoint') for arg in access['argv'])
            and access['exit_code'] == 1 and access['timed_out'] is False and access['output_limited'] is False
            and access['scorer_invocations'] == 0 and access['official_case_builds'] == 0
            and 'unknown command "sh" for "helm"' in access['container_stderr']
            and broken['git_tree'] == plan['baseline_tree']
            and delivery['git_trees'] == {key:plan['candidate_tree'] for key in ('B','C')}
            and delivery['patch_sha256'] == plan['patch_sha256'],
            'Archived error is not the fixed, zero-invocation Helm preflight failure')
    return {'reason':'HELM_CLI_ENTRYPOINT_REJECTED_PROBE_SHELL', 'image':image,
            'stdout_sha256':launch.digest(path)}


def verify_plan_and_stage(root, round_sha, number, slot, unit_sha, lock_sha):
    round_file = root / 'ROUND.json'
    index = read_file(round_file)
    require(launch.digest(round_file) == round_sha and index['schema'] == round_guard.SCHEMA
            and index.get('mode') == ordinary_batch.BASELINE_MODE, 'Different BASELINE round')
    unit = index['units'][number - 1]
    require(unit['number'] == number and unit['freeze_sha256'] == unit_sha, 'Different ordered unit')
    batch = round_guard.unit_batch(root, number)
    unit_root = batch.parent
    freeze_file, lock_file = batch / 'freeze.json', unit_root / 'EXECUTION_LOCK.json'
    freeze, lock = read_file(freeze_file), read_file(lock_file)
    require(launch.digest(freeze_file) == unit_sha and launch.digest(lock_file) == lock_sha
            and freeze['round_unit']['root'] == str(root) and freeze['round_unit']['number'] == number
            and not freeze.get('qualification_only') and round_guard.slot_identities(freeze) == unit['slots'],
            'Historical freeze or lock differs')
    require(lock['batch_freeze_sha256'] == unit_sha and lock['round_sha256'] == round_sha
            and lock['order'] == freeze['order'] and lock['system_commit'] == index['system_commit']
            and lock['implementation_sha256'] == freeze['implementation_sha256'] == index['implementation_sha256']
            and lock['files'][str(freeze_file)] == unit_sha, 'Historical execution lock identity differs')
    source_path = unit_root / 'APPROVAL_SOURCE.txt'
    require(source_path.is_file() and not source_path.is_symlink() and
            launch.digest(source_path) == lock['files'][str(source_path)], 'Historical approval source differs')
    round_guard.verify_approval(root, index, round_sha, source_path.read_text(encoding='utf-8').strip())
    claim_path = unit_root / round_guard.CLAIM
    claim = read_file(claim_path)
    start_path = unit_root / 'logs/BATCH_STARTED.json'
    start = read_file(start_path)
    require(all(claim[k] == v for k, v in (('round_sha256', round_sha), ('freeze_sha256', unit_sha),
                                           ('lock_sha256', lock_sha)))
            and start['pid'] == claim['owner']['pid'] and start['batch_freeze_sha256'] == unit_sha
            and start['lock_sha256'] == lock_sha and start['order'] == freeze['order']
            and process_state(claim['owner']) == 'GONE', 'Historical unit ownership is unresolved')
    logs = unit_root / 'logs'
    terminal_path = logs / 'BATCH_TERMINAL.json'
    terminal = read_file(terminal_path)
    require(terminal['state'] == 'STOPPED' and terminal['slots'][slot]['status'] == 'EXCEPTION_STOP',
            'Historical unit does not show a stopped slot')
    return index, freeze, batch, logs, [round_file, freeze_file, lock_file, claim_path, start_path, terminal_path,
                                         source_path, root / round_guard.APPROVAL]


def closed_patch(delivery, *, allow_empty=False):
    if delivery['status']=='SEALED':
        return True
    return (allow_empty and delivery['status']=='EMPTY_PATCH' and delivery['paths']==[]
            and type(delivery['patch_bytes']) is int and delivery['patch_bytes']==0
            and delivery['patch_sha256']=='e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
            and delivery['baseline_tree']==delivery['candidate_tree']==delivery['replay_tree'])


def verify_live(batch, slot, unit_sha, row, plan, *, allow_empty=False):
    live, patch = Path(row['live_out']), Path(plan['patch']['path'])
    supervision = batch / 'live-supervision' / slot
    live_supervision.require_successful_exit(live, supervision, slot=slot, freeze=unit_sha)
    process = live_supervision.inspect(live, supervision)
    require(process['controller_process_state'] == process['supervisor_process_state'] == 'GONE'
            and all(x['process_state']=='GONE' and x['collected'] for x in process['observed']['public_launchers']),
            'Historical Live owner or a public launcher is still active or indeterminate')
    paid_path = live / 'paid_claim.json'
    paid = read_file(paid_path)
    previous_unknown = paid['previous_unknown_micro_cny']
    paid_approval = batch.parent / 'approvals' / f'{slot}.live.json'
    require(paid['run_id'] == live.name and type(previous_unknown) is int and previous_unknown >= 0
            and paid_approval.is_file() and not paid_approval.is_symlink()
            and launch.digest(paid_approval) == paid['authorization_sha256'],
            'Historical paid claim or its entry ledger snapshot differs')
    paths = [live / n for n in ('generation_closed.json', 'writer_closure.json', 'money.json', 'delivery.json')]
    generation, writer, money, delivery = [read_file(p) for p in paths]
    calls = money['calls']
    require(generation['closed'] is True and writer['dispatch_closed'] is True
            and writer['status'] == 'CONFIRMED' and writer['remaining'] == []
            and len(calls) == generation['model_calls'] and calls and all(c['status'] == 'SETTLED' for c in calls),
            'Generation, writer closure or settlement is unresolved')
    require_absent(live / 'provider_stop.json')
    delivery_isolation._transport(live, calls, False)
    names = subprocess.check_output(['docker', 'ps', '-aq', '--no-trunc'], text=True, timeout=20).splitlines()
    require(not set(names).intersection(writer['removed']), 'Historical writer is still present')
    require(patch == live / 'candidate.patch' and patch.is_file() and not patch.is_symlink()
            and launch.digest(patch) == plan['patch_sha256'] == delivery['patch_sha256']
            and closed_patch(delivery,allow_empty=allow_empty) and delivery['behavior_scoring'] == 'NOT_RUN'
            and patch.stat().st_size == delivery['patch_bytes']
            and delivery['candidate_tree'] == delivery['replay_tree'] == plan['candidate_tree']
            and delivery['baseline_tree'] == plan['baseline_tree']
            and read_file(live / 'result.json')['delivery'] == delivery, 'Historical patch or sealed delivery differs')
    staged = Path(plan['sealed_candidate_source'])
    git_objects = Path(plan['baseline_git_objects'])
    replay = git_objects.parent.parent
    require(staged.is_relative_to(live) and replay.is_relative_to(live)
            and staged.resolve(strict=True) == staged and replay.resolve(strict=True) == replay
            and git_objects.resolve(strict=True) == git_objects, 'Candidate or replay paths escape historical run')
    with tempfile.TemporaryDirectory(prefix='ce-recovery-tree-') as temporary:
        for worktree in (staged, replay):
            require(source_tree_sha(worktree) == plan['source_sha256_with_permissions'] == delivery['final_source_sha256']
                    and git_tree(worktree, git_objects, plan['baseline_tree'], Path(temporary)) == plan['candidate_tree'],
                    'Read-only physical candidate/replay verification differs')
    paths += [paid_path, paid_approval, patch, live / 'result.json', *(supervision / n for n in ('controller-exit.json', 'controller-started.json', 'supervisor-started.json'))]
    return {'historical_model_calls':len(calls),
            'historical_charged_micro_cny':sum(c['charged_micro_cny'] for c in calls),
            'historical_outstanding_reservations':0,
            'preceding_ledger_unknown_micro_cny_at_original_entry':previous_unknown}, paths


def prove(root, round_sha, number, unit_sha, lock_sha, slot, patch_sha, tree, successor_checkout):
    require(type(number) is int and number > 0, 'An existing positive unit number is required')
    index, freeze, batch, logs, sources = verify_plan_and_stage(root, round_sha, number, slot, unit_sha, lock_sha)
    row = freeze['slots'][slot]['slot']
    unit_root = batch.parent
    old_unit_claim = read_file(unit_root / round_guard.CLAIM)
    score_process = read_file(logs / f'{slot}.score.process.json')
    require(score_process['ppid'] == old_unit_claim['owner']['pid'] and score_process['pid'] > 0,
            'Historical score launcher is not a child of the owned unit')
    score = Path(row['score_out'])
    score_freeze = batch / 'pending-score-bindings' / slot / 'FREEZE.json'
    approval_path = launch.authorization_path(score_freeze)
    plan, expected_claim = launch.accepted_freeze(score_freeze, approval_path)
    require(read_file(score_freeze) == plan and score.parent == batch and plan['output'] == str(score)
            and plan['run_id'] == score.name and plan['slot'] == slot and plan['case_id'] == row['id']
            and plan['live_freeze_sha256'] == unit_sha and Path(row['live_out']).parent == batch
            and plan['reference_live_run'] == Path(row['live_out']).name
            and plan['patch_sha256'] == patch_sha and plan['candidate_tree'] == tree
            and plan['adapter_sha256'] == row['score_assets']['adapter_sha256']
            and plan['images'] == row['score_assets']['images']
            and plan.get('result_contract') == row['score_assets'].get('result_contract'),
            'Historical scorer or proposed candidate differs from its frozen slot')
    require({p.name.removeprefix(slot + '.') for p in logs.glob(slot + '.score*')} == SCORE_LOGS,
            'Unexpected historical score sidecars')
    score_exit = logs / f'{slot}.score.exit.json'
    launcher_exit = read_file(score_exit)['exit_code']
    stage = logs / f'{slot}.score.started.json'
    argv = read_file(stage)['argv']
    require(argv[0] == plan['argv'][0] and Path(argv[1]).name == 'supplemental_score_launch.py'
            and argv[2:] == ['--freeze', str(score_freeze), '--authorization', str(approval_path)]
            and str(Path(argv[1])) in plan['files'], 'This score process did not run the frozen gated launcher')
    sidecar = logs / f'{slot}.score-approval-receipt.json'
    sidecar_receipt = read_file(sidecar)
    require(all(sidecar_receipt[k] == v for k, v in (('slot', slot), ('batch_freeze_sha256', unit_sha),
            ('live_id', plan['reference_live_run']), ('score_id', score.name), ('patch_sha256', patch_sha),
            ('score_freeze', str(score_freeze)), ('score_freeze_sha256', launch.digest(score_freeze)),
            ('authorization', str(approval_path)), ('authorization_sha256', launch.digest(approval_path)))),
            'Prior score approval sidecar differs')
    proof = zero_score_result(score, expected_claim, launcher_exit)
    failure = helm_probe_failure(score / 'preflight.stdout', plan)
    legacy_registry = root.parent / 'recovery-first-score-claims'
    existing = recovery_score_gate.claim_path(legacy_registry, {'original_score_id':score.name})
    require_absent(existing, batch / 'recoveries' / slot, unit_root / 'recoveries' / slot)
    ordinary_batch.verify_scoring_assets([row])
    accounting, live_files = verify_live(batch, slot, unit_sha, row, plan)
    def git(*arguments):
        return subprocess.check_output(['git','-C',str(successor_checkout),*arguments],text=True,timeout=15).strip()
    successor = git('rev-parse','HEAD')
    require(git('status','--porcelain','--untracked-files=no') == '', 'Maintenance checkout must be clean')
    added = verified_score_successor(successor_checkout, index['system_commit'], successor)
    identity = json.dumps([SCHEMA, round_sha, unit_sha, score.name, patch_sha, successor], separators=(',', ':'))
    proposed = hashlib.sha256(identity.encode()).hexdigest()
    tracked = sources + live_files + [score_freeze, approval_path, Path(row['score_binding']),
                                      *(logs / (slot + '.' + suffix) for suffix in sorted(SCORE_LOGS))]
    return {'schema':SCHEMA, 'status':'REVIEW_ONLY_NOT_AUTHORIZED', 'slot':slot, 'case_id':row['id'],
            'original_round_sha256':round_sha, 'original_unit_sha256':unit_sha, 'original_unit':number,
            'original_execution_lock_sha256':lock_sha, 'original_live_id':plan['reference_live_run'],
            'original_score_id':score.name, 'original_stop_preserved':True,
            'historical_permission_failure':failure, 'proposed_recovery_id':f'preflight-recovery-{proposed}-{slot}',
            'original_score_invocations':0, 'original_score_receipts':proof, 'historical_score_plan_sha256':launch.digest(score_freeze),
            'patch_sha256':patch_sha, 'candidate_tree':tree, 'original_score_registry_key':existing.name,
            'verified_system_commit':successor, 'verified_system_tree':git('rev-parse','HEAD^{tree}'),
            'implementation_sha256':index['implementation_sha256'], 'added_score_registrations':added,
            'limits':{'new_model_calls':0, 'new_funding_micro_cny':0, 'proposed_score_calls':1},
            'historical_accounting':accounting, 'original_evidence':{str(p):launch.digest(p) for p in tracked},
            'requires_protocol_and_separate_authorization':True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root','successor-checkout','out'):
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ('round-sha','unit-sha','lock-sha','slot','patch-sha','tree'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--unit', type=int, required=True)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    require(not args.out.resolve().is_relative_to(root), 'Review output must be outside historical run')
    report = prove(root,args.round_sha,args.unit,args.unit_sha,args.lock_sha,args.slot,args.patch_sha,args.tree,
                   args.successor_checkout.resolve(strict=True))
    launch.write_once(args.out, report)


if __name__ == '__main__':
    main()
