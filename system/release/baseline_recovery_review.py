"""Review an interrupted BASELINE series without opening any execution gate."""

from pathlib import Path
import re

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import ordinary_batch
from round_guard import unit_batch

CLOSING_SCORE = ordinary_batch.SCORE_OUTCOMES
DIGEST = re.compile(r'[0-9a-f]{64}')


def bound_round(root, digest):
    index_file = root / 'ROUND.json'
    selection_file = root / 'SELECTION.json'
    if index_file.is_symlink() or selection_file.is_symlink() or file_sha(index_file) != digest:
        raise ValueError('Original round identity changed')
    original = ordinary_batch.read(index_file)
    if original['mode'] != ordinary_batch.BASELINE_MODE or file_sha(selection_file) != original['selection_sha256']:
        raise ValueError('Original BASELINE selection identity changed')
    selection = ordinary_batch.read(selection_file)
    if len(original['units']) != 25 or len(selection['units']) != 25:
        raise ValueError('Expected 25 original BASELINE units')
    return original, selection


def design_continuation(original, selection, plan):
    """Keep the tail of its original unit and each subsequent unit intact."""
    first = plan['batches'][0]
    if first['batch'] != 1 or len(first['units']) != 25:
        raise ValueError('Expected the first preregistered batch')
    if not len(original['units']) == len(selection['units']) == len(first['units']):
        raise ValueError('Original units and plan differ')
    units = []
    used = set()
    for position, (planned, selected, frozen) in enumerate(
            zip(first['units'], selection['units'], original['units'], strict=True), 1):
        cases = [row['case'] for row in frozen['slots']]
        expected = [{'case': name, 'arm': 'BASELINE'} for name in cases]
        if (len(cases) != 2 or len(set(cases)) != 2 or set(cases) & used
                or planned['batch_unit'] != position or planned['original_unit'] != position
                or selected['planning_unit'] != position or frozen['number'] != position
                or cases != selected['case_order'] or cases != planned['case_order']
                or selected['arm_order'] != expected or planned['seed'] != selected['planning_seed_only']
                or any(row['arm'] != 'BASELINE' for row in frozen['slots'])):
            raise ValueError('Original roster, unit boundary, arm or seed differs')
        used.update(cases)
        units.append({'original_unit': position, 'seed': planned['seed'],
                      'cases': cases[1:] if position == 1 else cases})
    return units


def read_original_slots(root, original):
    """Read all original identities. Finding no receipt never releases an identity."""
    for unit in original['units']:
        location = unit_batch(root, unit['number'])
        freeze = location / 'freeze.json'
        if freeze.is_symlink() or file_sha(freeze) != unit['freeze_sha256']:
            raise ValueError('Original unit freeze changed')
        spec = ordinary_batch.read(freeze)
        if spec['order'] != [row['slot'] for row in unit['slots']]:
            raise ValueError('Original ordered slots differ')
        for row in unit['slots']:
            frozen = spec['slots'][row['slot']]['slot']
            live, score = [Path(frozen[key]) for key in ('live_out', 'score_out')]
            for out, key in ((live, 'live_id'), (score, 'score_id')):
                if out.parent != location or out.name != row[key] or out.is_symlink():
                    raise ValueError('Original arm path is not bound to its frozen unit')
            yield unit, row, frozen, live, score


def require_reviewable_recovery(original_identity, recovery, verify_receipt):
    """Run only after a separate verifier can attest a real recovery receipt.

    The verifier must check the separate approval, exclusive claim, authorized
    scoring launch, and durable closure. This module never registers them.
    """
    if recovery['original_identity'] != original_identity:
        raise ValueError('Recovery does not cover the stopped original candidate')
    counters = ('original_score_invocations', 'invocations', 'unknown_reservations_micro_cny')
    if (any(type(recovery[key]) is not int for key in counters)
            or recovery['original_score_invocations'] != 0 or recovery['invocations'] != 1
            or recovery['score_id'] == original_identity['score_id']
            or recovery['unknown_reservations_micro_cny'] != 0
            or (recovery['status'], recovery['reason']) not in CLOSING_SCORE):
        raise ValueError('Recovered score has no admissible settled terminal state')
    verified = verify_receipt(recovery)
    if verified is not True:
        raise ValueError('Independent recovery authorization or closure was not verified')
    return recovery['score_id']


def verify_review_units(tail, completed, seen_ids, verify_unit):
    if len(tail) != len(completed):
        raise ValueError('Continuation unit is missing')
    used = set(seen_ids)
    for expected, observed in zip(tail, completed, strict=True):
        if {key: observed[key] for key in expected} != expected:
            raise ValueError('Continuation unit changed original boundary, seed, or case order')
        if len(observed['slots']) != len(expected['cases']):
            raise ValueError('Continuation slot count differs')
        if [slot['case'] for slot in observed['slots']] != expected['cases']:
            raise ValueError('Continuation slot order differs')
        for row in observed['slots']:
            identities = {row['run_id'], row['score_id']}
            if not all(identities) or len(identities) != 2 or used & identities:
                raise ValueError('Repeated original or continuation identity')
            if (row['unknown_reservations_micro_cny'] != 0
                    or (row['status'], row['reason']) not in CLOSING_SCORE):
                raise ValueError('Continuation arm did not close cleanly')
            used.update(identities)
        if verify_unit(observed) is not True:
            raise ValueError('Continuation claims, receipts or terminal state were not verified')
    return used


def review_view(plan, observed, *, original_rows, recovered):
    """Create a separate 150-position view from already validated evidence."""
    ordered = [case for batch in plan['batches'] for unit in batch['units']
               for case in unit['case_order']]
    if len(ordered) != 150 or len(set(ordered)) != 150 or list(original_rows) != ordered[:50]:
        raise ValueError('Expected 150 unique plan cases and the intact 50-row original export')
    if observed.keys() != set(ordered[1:]):
        raise ValueError('Missing or extra continuation results')
    first = original_rows[ordered[0]]
    if recovered['case'] != ordered[0] or any(recovered[k] != 0 for k in ('calls', 'micro_cny')):
        raise ValueError('Initial candidate recovery cannot change generation accounting')
    return [{'case': ordered[0], 'original': first, 'recovery': recovered,
             'calls': first['calls'], 'micro_cny': first['micro_cny']},
            *(dict(observed[case], case=case) for case in ordered[1:])]


def review_series(original_index, original_identity, plan, units, recovery, legs, *,
                  verify_recovery, verify_unit, verify_boundary):
    """Validate a prospective three-leg witness without changing default predecessors."""
    if len(legs) != 3:
        raise ValueError('Three ordered recovery series legs are required')
    restored_id = require_reviewable_recovery(original_identity, recovery, verify_recovery)
    original_ids = {slot[key] for unit in original_index['units'] for slot in unit['slots']
                    for key in ('live_id', 'score_id')}
    if restored_id in original_ids:
        raise ValueError('Recovery scoring identity already exists in the original round')
    used = {*original_ids, restored_id}
    predecessor = recovery['receipt_sha256']
    if not isinstance(predecessor, str) or not DIGEST.fullmatch(predecessor):
        raise ValueError('Recovery receipt must have an exact SHA-256 identity')
    receipt_ids = {predecessor}
    for number, leg in enumerate(legs, 1):
        if leg['batch'] != number or leg['predecessor_sha256'] != predecessor:
            raise ValueError('Recovery series predecessor does not match its actual receipt')
        if leg['implementation_sha256'] != original_index['implementation_sha256']:
            raise ValueError('Recovery series implementation differs')
        if verify_boundary(leg, predecessor) is not True:
            raise ValueError('Unverified boundary, code version, or stopped supervisor')
        mapping = units if number == 1 else [
            {'original_unit': row['original_unit'], 'seed': row['seed'], 'cases': row['case_order']}
            for row in plan['batches'][number-1]['units']]
        used = verify_review_units(mapping, leg['units'], used, verify_unit)
        predecessor = leg['receipt_sha256']
        if not isinstance(predecessor, str) or not DIGEST.fullmatch(predecessor) or predecessor in receipt_ids:
            raise ValueError('Recovery series completion receipt is missing or duplicated')
        receipt_ids.add(predecessor)
    return used
