"""Bind serial pair freezes into one ordered deployment without granting funds."""
from decimal import Decimal
import os
import re
import subprocess
import sys
from pathlib import Path

import research_selection
from baseline_score_successor import POLICY as SUCCESSOR_POLICY, POLICIES, REVIEWED_POLICY, verified_score_successor
from contractedge.dataset.benchmark import file_sha
from contractedge.execution import frozen_scratch
from contractedge.execution.live_supervision import require_successful_exit
from contractedge.execution.process_receipt import process_identity
from contractedge.graph_repair.harness import delivery_isolation, investigation, ordinary_batch, post_edit_public_pair, public_feedback, rerun_standard

SCHEMA = 'contractedge.release_ordered_round.v1'
INDEX = 'ROUND.json'
CLAIM = 'ROUND_UNIT_CLAIM.json'
APPROVAL = 'ROUND_APPROVAL.json'
BASELINE_SERIES = 'baseline_series'


class BaselinePredecessorPending(ValueError):
    """A referenced predecessor round is valid but not yet claimed."""


def unit_batch(root, number):
    return root / f'unit-{number:02d}' / 'batch'


def slot_identities(plan):
    return [{'slot': name, 'case': row['id'], 'arm': row['arm'],
             'live_id': Path(row['live_out']).name, 'score_id': Path(row['score_out']).name}
            for name in plan['order'] for row in (plan['slots'][name]['slot'],)]


def ordered_round(root, batches, selection_sha256, commit, *, delivery_policy=None, mode='pairs'):
    units, phases = [], []
    implementation = dataset = None
    if delivery_policy not in (None, delivery_isolation.POLICY):
        raise ValueError('Unknown local-delivery policy')
    from live import verified_plan
    selection=ordinary_batch.read(root/'SELECTION.json')
    from host_admission import WAIT_POLICY
    wait_policy=selection.get('resource_wait_policy')
    if wait_policy not in (None,WAIT_POLICY):
        raise ValueError('Unsupported resource admission policy')
    calls = post_edit_public_pair.selection_call_limit(selection)
    standard = rerun_standard.selection_enabled(selection)
    limits = rerun_standard.arm_limits(standard)
    if standard:
        calls = limits['calls_per_arm']
    if mode == ordinary_batch.RESEARCH_MODE:
        research_selection.validate(selection)
        if len(selection['units']) != len(batches):
            raise ValueError('Research units missing from plan')

    for number, (batch, digest, order) in enumerate(batches, 1):
        if batch != unit_batch(root, number):
            raise ValueError('Round unit is not in its canonical position')
        plan, _ = verified_plan(batch, digest, order[0])
        unit_marker = {'root':str(root), 'number':number}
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
            for option in (investigation, public_feedback):
                if option.FIELD not in selection and option.FIELD not in profile:
                    continue
                expected = selection.get(option.FIELD) if row['arm'] == 'RESEARCH' else None
                if (mode not in ('pairs', ordinary_batch.RESEARCH_MODE) or selection.get(option.FIELD) not in option.VERSIONS
                        or profile.get(option.FIELD) != expected):
                    raise ValueError('Research option differs from ordered selection')
                option.validate(profile)
            if rerun_standard.enabled(profile) != standard or plan.get(rerun_standard.FIELD) != (
                    rerun_standard.VERSION if standard else None):
                raise ValueError('Every round unit must follow the selection rerun standard')
            if standard:
                rerun_standard.validate(profile)
            if (profile['budget']['calls'] != calls
                    or int(Decimal(profile['pricing']['limit_cny']) * 1_000_000) != limits['arm_micro_cny']
                    or profile['request_capacity']['fee_limit_micro_cny'] != limits['reservation_micro_cny']):
                raise ValueError('Unit budget differs from the round limits')
            phases.append(row['phases'])
        units.append({'number': number, 'freeze_sha256': digest, 'slots': slot_identities(plan)})
    reference = 'CONTROL' if mode == post_edit_public_pair.MODE else 'BASELINE'
    if mode == ordinary_batch.RESEARCH_MODE:
        reference = 'RESEARCH'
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
            **({'resource_wait_policy':wait_policy} if wait_policy else {}),
            **({'mode':mode} if mode != 'pairs' else {}),
            **({'delivery_policy':delivery_policy,
                'recovery_policy':'same-candidate-copy-no-provider-no-score.v1',
                'max_isolated_cache_failures':1,
                'retained_resource_policy':'statvfs-live-all-retention-and-frozen-suffix.v1'} if delivery_policy else {}),
            **({rerun_standard.FIELD: rerun_standard.VERSION} if standard else {}),
            'limits': {
                **limits, 'calls_per_arm': calls,
                'total_calls': len(phases)*calls, 'total_micro_cny': len(phases)*limits['arm_micro_cny'],
                'scores': len(phases)}}


def terminal_case(case):
    """Adapt the nullable 5940 slot to the explicit-only profile at closure.

    Keep the frozen slot, input and profile unchanged. The harness still checks
    explicit observations, delivery, identities, money and the independent vote.
    """
    if 'shared_public' not in case or isinstance(case['shared_public'],dict):
        return case
    if (case['shared_public'] is not None or case.get('arm') != 'BASELINE'
            or case.get('id') != 'R3-KUSTOMIZE-5940' or 'bridge_pair' in case
            or post_edit_public_pair.MARKER in case):
        raise ValueError('Unexpected null or invalid shared public route')
    profile = ordinary_batch.read(Path(case['profile']))
    if ('shared_public' in profile or 'research' in profile or 'research_fusion' in profile
            or profile.get('fusion_pair',{}).get('arm') != 'BASELINE'
            or profile.get('case',{}).get('id') != case['id']
            or profile.get('case') != case.get('case_binding')):
        raise ValueError('Null route contradicts the explicit-only frozen profile')
    return {key:value for key,value in case.items() if key != 'shared_public'}


def check_completed(batch, unit, qualification=False, *, round_digest=None, prefix=None):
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

    for item in unit['slots'][:prefix]:
        slot = item['slot']
        row = plan['slots'][slot]['slot']
        live = Path(row['live_out'])
        score = Path(row['score_out'])
        isolated = ordinary_batch.require_terminal(terminal_case(row),file_sha(resources),batch=batch,slot=slot,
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


def baseline_series(selection, mode):
    if BASELINE_SERIES not in selection:
        return None
    series = selection[BASELINE_SERIES]
    if (mode != ordinary_batch.BASELINE_MODE or not isinstance(series, dict)
            or set(series) - {'plan_sha256', 'batch', 'predecessors', 'score_successor'}
            or not {'plan_sha256', 'batch', 'predecessors'} <= set(series)
            or ('score_successor' in series and (not isinstance(series['score_successor'], str)
                                             or series['score_successor'] not in POLICIES))
            or not isinstance(series['plan_sha256'], str)
            or not re.fullmatch('[a-f0-9]{64}', series['plan_sha256'])
            or type(series['batch']) is not int or not 1 <= series['batch'] <= 3
            or not isinstance(series['predecessors'], list)
            or len(series['predecessors']) != series['batch'] - 1
            or len(selection['units']) != 25
            or any(len(unit['case_order']) != 2 for unit in selection['units'])):
        raise ValueError('Invalid BASELINE batch series selection')
    for prior in series['predecessors']:
        if (not isinstance(prior, dict) or set(prior)-{'root','round_sha256','technical_completion'}
                or not {'root','round_sha256'}<=set(prior)
                or not isinstance(prior['root'], str) or not Path(prior['root']).is_absolute()
                or not isinstance(prior['round_sha256'], str)
                or not re.fullmatch('[a-f0-9]{64}', prior['round_sha256'])):
            raise ValueError('Invalid BASELINE predecessor reference')
        if 'technical_completion' in prior:
            from technical_stop_continuation import validate_series_reference
            validate_series_reference(prior['technical_completion'])
    return series


def require_baseline_predecessors(root, index, series, *, qualification):
    def identities(record):
        rows = [slot for unit in record['units'] for slot in unit['slots']]
        ids = {slot[role] for slot in rows for role in ('live_id','score_id')}
        cases = {slot['case'] for slot in rows if slot['arm'] == 'BASELINE'}
        if len(rows) != 50 or len(cases) != 50 or len(ids) != 100:
            raise ValueError('A BASELINE series batch must declare 50 unique ordinary cases and identities')
        return cases, ids

    if series is None:
        return
    cases, ids = identities(index)
    for ordinal, ref in enumerate(series['predecessors'], 1):
        try:
            prior_root = Path(ref['root'])
            path = prior_root / INDEX
            if prior_root == root or prior_root.resolve(strict=True) != prior_root or path.is_symlink():
                raise ValueError('Invalid predecessor round path')
            digest = ref['round_sha256']
            if file_sha(path) != digest:
                raise ValueError('Referenced predecessor digest differs')
            prior_index = ordinary_batch.read(path)
            prior_selection = prior_root / 'SELECTION.json'
            wanted = {'plan_sha256':series['plan_sha256'], 'batch':ordinal,
                      'predecessors':series['predecessors'][:ordinal - 1]}
            prior_series = baseline_series(ordinary_batch.read(prior_selection), prior_index['mode'])
            prior_value = dict(prior_series or {})
            prior_policy = prior_value.pop('score_successor', None)
            next_policy = series.get('score_successor')
            if prior_policy and next_policy != prior_policy and (prior_policy, next_policy) != (
                    SUCCESSOR_POLICY, REVIEWED_POLICY):
                raise ValueError('Later round dropped the predecessor version policy')
            shared = ('dataset','implementation_sha256','limits','mode','delivery_policy')
            if (prior_selection.is_symlink() or file_sha(prior_selection) != prior_index['selection_sha256']
                    or prior_index['schema'] != SCHEMA
                    or any(prior_index.get(k) != index.get(k) for k in shared)
                    or prior_value != wanted
                    or len(prior_index['units']) != 25):
                raise ValueError('Predecessor disagrees with the frozen series contract')
            technical = ref.get('technical_completion')
            previous, current = prior_index['system_commit'], index['system_commit']
            extra_ids = set()
            if technical is not None:
                from technical_stop_continuation import closed_series_predecessor
                previous,extra_ids = closed_series_predecessor(prior_root,digest,technical,qualification=qualification)
            if previous != current:
                if next_policy not in POLICIES:
                    raise ValueError('Predecessor uses a different system commit without a transition policy')
                from live import SYSTEM
                verified_score_successor(SYSTEM.parent, previous, current, next_policy)
            old_cases, old_ids = identities(prior_index)
            if cases & old_cases or ids & (old_ids | extra_ids) or old_ids & extra_ids:
                raise ValueError('Duplicate case or run identity across batches')
            cases.update(old_cases)
            ids.update(old_ids | extra_ids)
            if technical is not None:
                continue
            for pos, prior in enumerate(prior_index['units'], 1):
                if prior['number'] != pos or len(prior['slots']) != 2:
                    raise ValueError('Predecessor unit order or size differs')
                prior_batch = unit_batch(prior_root, pos)
                claim = prior_batch.parent / CLAIM
                if not claim.exists() and not claim.is_symlink():
                    raise BaselinePredecessorPending(f'Baseline batch predecessor {ordinal} is awaiting unit {pos}')
                check_prior_unit(prior_batch, prior, digest, qualification=qualification, completed_only=True)
        except BaselinePredecessorPending:
            raise
        except (OSError, KeyError, ValueError) as exc:
            raise ValueError(f'Baseline batch predecessor {ordinal} did not close cleanly: {exc}') from exc


def check_prior_unit(batch, prior, digest, *, qualification, completed_only=False):
    claimed = ordinary_batch.read(batch.parent / CLAIM)
    if claimed['round_sha256'] != digest or claimed['freeze_sha256'] != prior['freeze_sha256']:
        raise ValueError('Prior unit claim belongs to another round')
    if completed_only:
        terminal = ordinary_batch.read(batch.parent / 'logs/BATCH_TERMINAL.json')
        if terminal['state'] != 'COMPLETED':
            raise ValueError('Predecessor supervisor did not complete normally')
    check_completed(batch, prior, qualification=qualification, round_digest=digest)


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
    if index.get('resource_wait_policy')!=selection.get('resource_wait_policy'):
        raise ValueError('Frozen resource admission policy differs')
    from baseline_first_batch_continuation import verify as verify_recovery_tail
    verify_recovery_tail(index, selection)
    from technical_stop_continuation import verify as verify_technical_stop
    verify_technical_stop(index, selection, root, predecessor=predecessor)
    calls = post_edit_public_pair.selection_call_limit(selection)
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
                check_prior_unit(prior_batch, prior, round_digest, qualification=qualification)
            except (OSError, KeyError, ValueError) as exc:
                raise ValueError(f"Round predecessor {prior['number']} did not close cleanly: {exc}") from exc
        require_baseline_predecessors(root, index, baseline_series(selection, index.get('mode','pairs')),
                                      qualification=qualification)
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
