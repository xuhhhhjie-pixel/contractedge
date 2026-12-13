"""Bind serial pair freezes into one ordered deployment without granting funds."""
import os
import subprocess
import sys
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import frozen_scratch
from contractedge.execution.live_supervision import require_successful_exit
from contractedge.execution.process_receipt import process_identity
from contractedge.graph_repair.harness import delivery_isolation, ordinary_batch, post_edit_public_pair

import rolling_retention

SCHEMA = 'contractedge.release_ordered_round.v1'
INDEX = 'ROUND.json'
CLAIM = 'ROUND_UNIT_CLAIM.json'
APPROVAL = 'ROUND_APPROVAL.json'


def unit_batch(root, number):
    return root / f'unit-{number:02d}' / 'batch'


def slot_identities(plan):
    return [{'slot': name, 'case': row['id'], 'arm': row['arm'],
             'live_id': Path(row['live_out']).name, 'score_id': Path(row['score_out']).name}
            for name in plan['order'] for row in (plan['slots'][name]['slot'],)]


def ordered_round(root, batches, selection_sha256, commit, *, delivery_policy=None, mode='pairs', retention=None):
    units, phases = [], []
    implementation = dataset = None
    if delivery_policy not in (None, delivery_isolation.POLICY):
        raise ValueError('Unknown local-delivery policy')
    if retention not in (None, rolling_retention.POLICY) or (retention and mode != ordinary_batch.BASELINE_MODE):
        raise ValueError('Unknown or inapplicable rolling retention policy')
    from live import verified_plan
    calls = post_edit_public_pair.selection_call_limit(ordinary_batch.read(root/'SELECTION.json'))

    for number, (batch, digest, order) in enumerate(batches, 1):
        if batch != unit_batch(root, number):
            raise ValueError('Round unit is not in its canonical position')
        plan, _ = verified_plan(batch, digest, order[0])
        unit_marker = {'root':str(root), 'number':number}
        if retention:
            unit_marker[rolling_retention.FIELD] = retention
        if delivery_policy:
            unit_marker['delivery_policy'] = delivery_policy
        if (plan['mode'] != mode or plan['order'] != order or plan.get('round_unit') != unit_marker
                or not plan.get('scratch_root')):
            raise ValueError('Round unit freeze differs from the ordered case selection')
        if number == 1:
            implementation, dataset = plan['implementation_sha256'], plan['dataset']
        if (implementation, dataset) != (plan['implementation_sha256'], plan['dataset']):
            raise ValueError('A round must use one implementation and dataset')
        for name in order:
            row = plan['slots'][name]['slot']
            profile = ordinary_batch.read(Path(row['profile']))
            if (profile['budget']['calls'] != calls or profile['pricing']['limit_cny'] != '7.20'
                    or profile['request_capacity']['fee_limit_micro_cny'] != 300_000):
                raise ValueError('Unit budget differs from the round limits')
            phases.append(row['phases'])
        units.append({'number': number, 'freeze_sha256': digest, 'slots': slot_identities(plan)})
    reference = 'CONTROL' if mode == post_edit_public_pair.MODE else 'BASELINE'
    cases = [row['case'] for unit in units for row in unit['slots'] if row['arm'] == reference]
    identities = [row[key] for unit in units for row in unit['slots'] for key in ('live_id', 'score_id')]
    if not units or len(cases) != len(set(cases)) or len(identities) != len(set(identities)):
        raise ValueError('Round cases and one-shot IDs must be unique')
    serial = ordinary_batch.serial_plan(phases)
    for item in units:
        start = sum(len(row['slots']) for row in units[:item['number']-1])
        item['required_suffix_by_slot'] = {row['slot']: ordinary_batch.peak(
            ordinary_batch.serial_plan(phases[start+offset:])) for offset,row in enumerate(item['slots'])}
    return {'schema': SCHEMA, 'system_commit': commit, 'implementation_sha256': implementation,
            'dataset': dataset, 'selection_sha256': selection_sha256, 'units': units,
            'round_peak': ordinary_batch.peak(serial),
            **({'mode':mode} if mode != 'pairs' else {}),
            **({rolling_retention.FIELD:retention} if retention else {}),
            **({'delivery_policy':delivery_policy,
                'recovery_policy':'same-candidate-copy-no-provider-no-score.v1',
                'max_isolated_cache_failures':1,
                'retained_resource_policy':'statvfs-live-all-retention-and-frozen-suffix.v1'} if delivery_policy else {}),
            'limits': {
                'calls_per_arm': calls, 'reservation_micro_cny': 300_000, 'arm_micro_cny': 7_200_000,
                'total_calls': len(phases)*calls, 'total_micro_cny': len(phases)*7_200_000,
                'scores': len(phases)}}


def check_completed(batch, unit, qualification=False, *, round_digest=None):
    freeze = batch/'freeze.json'
    if file_sha(freeze) != unit['freeze_sha256']:
        raise ValueError('Predecessor unit freeze changed')
    plan = ordinary_batch.read(freeze)
    if (plan.get('qualification_only', False) != qualification
            or slot_identities(plan) != unit['slots']):
        raise ValueError('Predecessor arm or run identity changed')
    resources = Path(plan['resources'])
    if file_sha(resources) != plan['files'][str(resources)]:
        raise ValueError('Predecessor resource manifest changed')
    from live import SYSTEM
    sys.path.insert(0,str(SYSTEM/'scripts'))
    from supplemental_score_launch import PAIR_EXITS, authorization_path, validated_approval

    for item in unit['slots']:
        slot = item['slot']
        row = plan['slots'][slot]['slot']
        live = Path(row['live_out'])
        score = Path(row['score_out'])
        isolated = ordinary_batch.require_terminal(row,file_sha(resources),batch=batch,slot=slot,
                                                   round_unit=plan.get('round_unit'),round_digest=round_digest,
                                                   unit_digest=unit['freeze_sha256'],qualification=qualification,
                                                   bind_run=True,fusion=True)
        if isolated is not None:
            continue
        require_successful_exit(live, batch/'live-supervision'/slot, slot=slot, freeze=unit['freeze_sha256'])
        delivery = ordinary_batch.read(live/'delivery.json')
        if not delivery.get('candidate_tree') or delivery['candidate_tree'] != delivery.get('replay_tree'):
            raise ValueError('Predecessor did not complete clean replay')
        score_freeze = batch/'pending-score-bindings'/slot/'FREEZE.json'
        score_plan, score_claim = validated_approval(score_freeze, authorization_path(score_freeze))
        result = ordinary_batch.read(score/'RESULT.json')
        source = ordinary_batch.read(live/'paid_claim.json')
        if (score_plan['reference_live_run'] != item['live_id'] or
                score_plan['run_id'] != item['score_id'] or score_plan['slot'] != slot or score_plan['output'] != str(score) or
                score_plan.get('qualification_only', False) != qualification or
                score_plan.get('result_contract') != row['score_assets'].get('result_contract') or
                score_plan['patch_sha256'] != delivery['patch_sha256'] or
                score_plan['live_freeze_sha256'] != unit['freeze_sha256'] or
                ordinary_batch.read(score/'CLAIM.json') != score_claim or
                source.get('qualification_only', False) != qualification or
                PAIR_EXITS.get((result['status'], result.get('reason'))) != result.get('exit_code')):
            raise ValueError('Predecessor score, approval, or completion identity differs')
        if plan.get('round_unit', {}).get(rolling_retention.FIELD) == rolling_retention.POLICY:
            if (rolling_retention.bound_snapshot(live, delivery) is None
                    or (live/'clean-broken'/rolling_retention.TOMBSTONE).exists()
                    or (live/'clean-broken/source').exists()):
                raise ValueError('Predecessor rolling replay retirement did not close')


def verify(plan, batch, digest, round_digest, *, predecessor=True, slot=None, resources=True, qualification=False):
    unit = plan.get('round_unit')
    if unit is None:
        if round_digest is not None:
            raise ValueError('A round identity was supplied to a standalone batch')
        return None
    from live import SYSTEM

    if plan.get('qualification_only', False) != qualification or file_sha(batch/'freeze.json') != digest:
        raise ValueError('Current unit freeze or qualification scope changed')
    root, number = Path(unit['root']), unit['number']
    path = root/INDEX
    if path.is_symlink() or not round_digest or file_sha(path) != round_digest:
        raise ValueError('Ordered round digest differs or is missing')
    index = ordinary_batch.read(path)
    if (index.get('mode', 'pairs') != plan.get('mode', 'pairs')
            or index.get('delivery_policy') != unit.get('delivery_policy')
            or index.get('delivery_policy') not in (None,delivery_isolation.POLICY)
            or (index.get('delivery_policy') == delivery_isolation.POLICY
                and index.get('max_isolated_cache_failures')!=1)
            or index['schema'] != SCHEMA or file_sha(root/'SELECTION.json') != index['selection_sha256'] or batch != unit_batch(root, number) or number < 1
            or number > len(index['units']) or index['dataset'] != plan['dataset']
            or index['implementation_sha256'] != plan['implementation_sha256']
            or index['system_commit'] != subprocess.check_output(
                ['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True).strip()):
        raise ValueError('Ordered round or unit identity differs')
    selection = ordinary_batch.read(root/'SELECTION.json')
    calls = post_edit_public_pair.selection_call_limit(selection)
    retention = selection.get(rolling_retention.FIELD)
    if (retention != index.get(rolling_retention.FIELD) or retention != unit.get(rolling_retention.FIELD)
            or retention not in (None, rolling_retention.POLICY)
            or (retention and plan['mode'] != ordinary_batch.BASELINE_MODE)):
        raise ValueError('Ordered rolling retention policy differs')
    if calls != post_edit_public_pair.DEFAULT_CALLS:
        slots = sum(len(entry['slots']) for entry in index['units'])
        if (slots != 2 or index['limits'] != {
                'calls_per_arm': calls, 'reservation_micro_cny': 300_000,
                'arm_micro_cny': 7_200_000, 'total_calls': slots*calls,
                'total_micro_cny': slots*7_200_000, 'scores': slots}):
            raise ValueError('Ordered product follow-up differs from its selected budget')
    current = index['units'][number - 1]
    if current['number'] != number or current['freeze_sha256'] != digest or current['slots'] != slot_identities(plan):
        raise ValueError('Round unit does not match its registered freeze and run identities')
    if predecessor:
        for prior in index['units'][:number-1]:
            prior_batch = unit_batch(root, prior['number'])
            try:
                claimed = ordinary_batch.read(prior_batch.parent/CLAIM)
                if claimed['round_sha256'] != round_digest or claimed['freeze_sha256'] != prior['freeze_sha256']:
                    raise ValueError('Prior unit claim belongs to another round')
                check_completed(prior_batch, prior, qualification=qualification, round_digest=round_digest)
            except (OSError, KeyError, ValueError) as exc:
                raise ValueError(f"Round predecessor {prior['number']} did not close cleanly: {exc}") from exc
    if resources:
        available, topology = ordinary_batch.measure(ordinary_batch.system_locations(batch/'not-claimed'))
        manifest = ordinary_batch.read(Path(plan['resources']))
        required = current['required_suffix_by_slot'][slot or plan['order'][0]]
        if topology != manifest['topology'] or ordinary_batch.shortfalls(required, available):
            raise ValueError('Round topology changed or remaining suffix exceeds available resources')
        for dev, floor in required.items():
            frozen_scratch.backing_store(dev, floor['bytes'])
    return index


def approval(index, round_digest, source):
    return {'status': 'AUTHORIZED_RELEASE_ROUND', 'round_sha256': round_digest,
            'system_commit': index['system_commit'], 'dataset': index['dataset'],
            'limits': index['limits'], 'source': source}


def verify_approval(root, index, round_digest, source):
    path = root/APPROVAL
    if path.is_symlink() or ordinary_batch.read(path) != approval(index, round_digest, source):
        raise ValueError('Round requires its own exact authorization bound to the full limits')
    return file_sha(path)


def exclusive_claim(path, write_exact, digest, round_digest, lock_digest):
    write_exact(path, {'round_sha256': round_digest, 'freeze_sha256': digest,
                       'lock_sha256': lock_digest, 'owner': process_identity(os.getpid())})


def require_active_claim(batch, digest, round_digest, *, owner_pid=None):
    claim = ordinary_batch.read(batch.parent/CLAIM)
    if (claim['round_sha256'] != round_digest or claim['freeze_sha256'] != digest
            or claim['owner'] != process_identity(os.getppid() if owner_pid is None else owner_pid)):
        raise ValueError('The supervised unit has no matching active exclusive claim')
