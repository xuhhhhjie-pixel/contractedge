"""Allocate closed Live funding to a frozen pair or its single residual diagnostic."""
import fcntl
import hashlib
import json
import os
from pathlib import Path

from contractedge.dataset.benchmark import file_sha


SCHEMA = 'contractedge.common_live_paid.rollover.v1'
USAGE_SCHEMA = 'contractedge.common_live_paid.rollover.m2-usage.v1'
USAGE_CAP = 600_000
REPAIR_SCHEMA = 'contractedge.common_live_paid.rollover.m2-preferred-repair.v1'
REPAIR_CAP = 1_200_000
ARMS = ('off', 'on')
PAIR_CAP = 4_000_000
ARM_CAP = 2_000_000


def read(path):
    return json.loads(path.read_bytes())


def checked(ref):
    path = Path(ref['path'])
    if not path.is_absolute() or path.resolve(strict=True) != path or file_sha(path) != ref['sha256']:
        raise ValueError('A rollover freeze reference changed')
    return path


def _parent_balance(plan, approval, funding_cap=5_000_000):
    parent_approval, money_path, closed_path, claim_path = [
        checked(plan['parent'][name]) for name in ('authorization', 'ledger', 'closed', 'claim')]
    parent, money, closed, parent_claim = map(read, (parent_approval, money_path, closed_path, claim_path))
    parent_run = money_path.parent
    if (parent.get('schema') != 'contractedge.common_live_paid.independent.v1'
            or parent.get('status') != 'AUTHORIZED' or parent['funding_cap_micro_cny'] != funding_cap
            or parent['funding_cap_micro_cny'] != parent['cap_micro_cny']
            or parent['ledger_root'] != approval['ledger_root']
            or parent['out'] != str(parent_run) or claim_path != parent_run/'paid_claim.json'
            or closed_path != parent_run/'generation_closed.json' or money_path.name != 'money.json'
            or parent_claim['authorization_sha256'] != file_sha(parent_approval)
            or parent_claim['run_id'] != parent['run_id'] or not closed['closed']
            or closed['transport_entries'] != len(money['calls'])
            or money['settings']['limit_micro_cny'] != parent['cap_micro_cny']
            or approval.get('separate_prior_ledgers', {}).get(str(money_path)) != file_sha(money_path)):
        raise ValueError('The rollover parent is not a confirmed closed independent authorization')
    spent = sum(row['charged_micro_cny'] if row['status'] == 'SETTLED'
                else row['reserved_micro_cny'] for row in money['calls'])
    root = Path(approval['ledger_root']).resolve(strict=True)
    key = hashlib.sha256(str(money_path).encode()).hexdigest()
    return parent['cap_micro_cny'] - spent, root / f'.contractedge-rollover-{key}.json'


def validate(approval, expected, profile):
    """Validate the parent and the entire pair before either arm may spend."""
    plan_path = checked(approval['rollover_plan'])
    plan = read(plan_path)
    available, registry = _parent_balance(plan, approval)
    arms = plan['arms']
    root = registry.parent
    arm = approval['arm']
    if (plan['cap_micro_cny'] != PAIR_CAP or available < PAIR_CAP
            or plan['order'] != list(ARMS) or set(arms) != set(ARMS) or arm not in arms
            or not plan_path.is_relative_to(root)
            or len({slot['out'] for slot in arms.values()}) != 2
            or len({slot['run_id'] for slot in arms.values()}) != 2
            or any(slot['cap_micro_cny'] != ARM_CAP or not Path(slot['out']).is_relative_to(plan_path.parent)
                   for slot in arms.values())
            or any(arms[arm][key] != expected[key] for key in ('out', 'profile_sha256', 'cap_micro_cny'))
            or arms[arm]['run_id'] != approval['run_id']
            or profile.get('m2', {}).get('m2_retrieval') is not (arm == 'on')):
        raise ValueError('The carry-over plan does not cover both distinct arms')
    return {'registry': str(registry), 'plan_sha256': file_sha(plan_path),
            'arm': arm, 'off_out': arms['off']['out'],
            'parent_available_micro_cny': available, 'pair_cap_micro_cny': PAIR_CAP}


def validate_usage(approval, expected, profile):
    plan_path = checked(approval['rollover_plan'])
    plan = read(plan_path)
    available, registry = _parent_balance(plan, approval)
    pair_receipt = checked(approval['prior_pair_registry'])
    pair = read(pair_receipt)
    out = Path(expected['out'])
    unallocated = available - PAIR_CAP
    first = checked(approval['initial_request'])
    if (pair_receipt != registry or pair['plan_sha256'] != file_sha(plan_path)
            or pair['pair_cap_micro_cny'] != PAIR_CAP or plan['cap_micro_cny'] != PAIR_CAP
            or pair['parent_available_micro_cny'] != available
            or not plan_path.is_relative_to(registry.parent)
            or plan['order'] != list(ARMS) or set(plan['arms']) != set(ARMS)
            or unallocated < USAGE_CAP or expected['cap_micro_cny'] != USAGE_CAP
            or not out.is_relative_to(registry.parent) or out.name != approval['run_id']
            or any(out == Path(slot['out']) for slot in plan['arms'].values())
            or profile['budget'] != {'calls': 4, 'tokens': 1_600_000, 'wall_seconds': 900,
                                     'finalization_seconds': 180}
            or profile['request_capacity'] != {'context_limit': 102400, 'wire_limit_bytes': 262144,
                                               'fee_limit_micro_cny': 300000}
            or not profile.get('m2_usage_task') or not profile.get('m2', {}).get('m2_retrieval')
            or approval.get('initial_request_sha256') != file_sha(first)
            or approval['files'].get(str(first)) != file_sha(first)):
        raise ValueError('The residual authorization does not match the frozen M2 usage limits')
    for arm, slot in plan['arms'].items():
        closed_path = checked(approval['prior_pair_closed'][arm])
        previous = Path(slot['out'])
        ledger = previous / 'money.json'
        closed = read(closed_path)
        calls = read(ledger)['calls']
        if (closed_path != previous / 'generation_closed.json' or not closed['closed']
                or file_sha(ledger) != approval['separate_prior_ledgers'].get(str(ledger))
                or closed['transport_entries'] != len(calls)
                or any(call['status'] != 'SETTLED' for call in calls)):
            raise ValueError('A previous pair arm has no settled closure')
    return {'kind': 'M2_USAGE', 'registry': str(registry), 'pair_registry_sha256': file_sha(registry),
            'out': str(out), 'run_id': approval['run_id'], 'cap_micro_cny': USAGE_CAP,
            'initial_request_sha256': file_sha(first),
            'unallocated_before_micro_cny': unallocated,
            'unallocated_after_micro_cny': unallocated - USAGE_CAP}


def validate_repair(approval, expected, profile):
    available, registry = _parent_balance(approval, approval, funding_cap=2_000_000)
    first = checked(approval['initial_request'])
    out = Path(expected['out'])
    if (registry.exists() or available < REPAIR_CAP or expected['cap_micro_cny'] != REPAIR_CAP
            or not out.is_relative_to(registry.parent) or out.name != approval['run_id']
            or profile.get('m2_prefer') is not True
            or not profile.get('m2', {}).get('m2_retrieval')
            or profile['budget'] != {'calls': 24, 'tokens': 1_600_000, 'wall_seconds': 3600,
                                     'finalization_seconds': 180}
            or profile['request_capacity'] != {'context_limit': 102400, 'wire_limit_bytes': 262144,
                                               'fee_limit_micro_cny': 300000}
            or approval.get('initial_request_sha256') != file_sha(first)
            or approval['files'].get(str(first)) != file_sha(first)):
        raise ValueError('The repair authorization does not match a free parent balance and frozen limits')
    return {'kind': 'M2_PREFERRED_REPAIR', 'registry': str(registry),
            'out': str(out), 'run_id': approval['run_id'], 'cap_micro_cny': REPAIR_CAP,
            'initial_request_sha256': file_sha(first),
            'unallocated_before_micro_cny': available,
            'unallocated_after_micro_cny': available - REPAIR_CAP}


def _write_claim(path, record):
    with path.open('x') as stream:
        json.dump(record, stream, sort_keys=True)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def claim(funding):
    path = Path(funding['registry'])
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if funding.get('kind') == 'M2_PREFERRED_REPAIR':
            try:
                _write_claim(path, funding)
            except FileExistsError as exc:
                raise ValueError('The repair donor balance already has an allocation') from exc
            return
        if funding.get('kind') == 'M2_USAGE':
            if file_sha(path) != funding['pair_registry_sha256']:
                raise ValueError('The original pair allocation changed')
            try:
                _write_claim(path.with_suffix('.m2-usage.json'), funding)
            except FileExistsError as exc:
                raise ValueError('The residual M2 usage slot has already been allocated') from exc
            return
        if path.exists():
            if read(path)['plan_sha256'] != funding['plan_sha256']:
                raise ValueError('The parent balance is already allocated')
        elif funding['arm'] == 'off':
            record = {k: v for k, v in funding.items() if k != 'arm'}
            _write_claim(path, record)
        else:
            raise ValueError('The OFF arm must claim the allocation first')
        if funding['arm'] == 'on':
            off = Path(funding['off_out'])
            result, closed = (read(off / file) for file in ('result.json', 'generation_closed.json'))
            if (not closed['closed'] or result['run_status'] not in {'BudgetStop', 'Submitted'}
                    or result['delivery']['status'] not in {'SEALED', 'EMPTY_PATCH'}):
                raise ValueError('The OFF arm did not safely close before ON')
            actions = off / 'candidate-checks/actions.jsonl'
            if actions.is_file() and any(json.loads(line).get('observation', {}).get('status', '').startswith('INFRA')
                                         for line in actions.read_text().splitlines()):
                raise ValueError('An OFF-arm infrastructure failure blocks the same ON setup')
