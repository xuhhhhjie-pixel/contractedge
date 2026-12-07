"""One registered, previously unstarted locator arm with read-only history checks."""
from contextlib import contextmanager
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution.process_receipt import process_state
from contractedge.graph_repair.harness import post_edit_public_pair as pair

ORIGIN_SHA256 = 'a8542d1cfdb2ccef5e462f734ad30b47e058192bf1e625abe60e18df741c42b9'
ORIGIN_EVIDENCE_SHA256 = 'a74194b0a98b59ef1ec1c783cf4eee4a67f84d382cd9e4f09d38aafc263a367c'
DIRECTORY = 'external-secrets-locator-supplement-a8542d1c'
TARGET = f'{pair.SUPPLEMENT_CASE}.TREATMENT'
CONTROL = f'{pair.SUPPLEMENT_CASE}.CONTROL'
EXPECTED_TOTALS = dict(transport_entries=58, settled_calls=58, settled_micro_cny=1216540,
                       score_called=3, unknown_reservations=0, unknown_reserved_micro_cny=0)


def read(path):
    return json.loads(path.read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verified_file(path, digest):
    require(not path.is_symlink() and file_sha(path) == digest,
            f'Historical or shared asset differs: {path.name}')


def verify_location(origin, root):
    require(origin.is_absolute() and origin == origin.resolve(strict=True) and origin.name == 'formal-round',
            'Historical round requires its canonical directory')
    require(root == origin.parent.parent/DIRECTORY/'formal-round' and root == root.resolve(),
            'The registered supplement has one independent execution location')
    verified_file(origin/'ROUND.json', ORIGIN_SHA256)


@contextmanager
def historical_activity(origin):
    """Share the existing activity lock without altering the historical directory."""
    fd = os.open(origin/'ROUND_ACTIVITY.lock', os.O_RDONLY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Historical round has an active writer') from exc
        yield
    finally:
        os.close(fd)


def verify_records(target, result, unit):
    require(target['slot'] == TARGET and target['status'] == 'NOT_STARTED'
            and not any(target[key] for key in ('attempts', 'transport_entries', 'settled_calls',
                        'unknown_reservations', 'unknown_reserved_micro_cny', 'score_called',
                        'score_claimed', 'score'))
            and all(result['totals'][key] == expected for key, expected in EXPECTED_TOTALS.items()),
            'Historical target was not untouched or original accounting could not be closed')
    paths = [Path(target[key]) for key in ('live_directory', 'score_directory')]
    paths.extend((unit/'batch/live-supervision'/TARGET, unit/'batch/pending-score-bindings'/TARGET,
                  unit/'approvals'/f'{TARGET}.live.json', unit/'approvals'/f'{TARGET}.draft.json'))
    paths.extend((unit/'logs').glob(f'{TARGET}.*'))
    require(not any(path.exists() or path.is_symlink() for path in paths),
            'Historical target has an existing execution, dispatch or scoring artifact')


def frozen_source(origin):
    plan = read(origin/'ROUND.json')
    unit = origin/'unit-02'
    freeze = unit/'batch/freeze.json'
    verified_file(freeze, plan['units'][1]['freeze_sha256'])
    frozen = read(freeze)
    require(frozen['round_unit']['root'] == str(origin),
            'Historical freeze does not belong to this origin directory')
    return frozen['slots'][TARGET]


def verify_origin(origin, root):
    verify_location(origin, root)
    with historical_activity(origin):
        manifest = origin.parent/'execution-review/RESULT_EVIDENCE.sha256'
        verified_file(manifest, ORIGIN_EVIDENCE_SHA256)
        for line in manifest.read_text().splitlines():
            digest, path = line.split('  ', 1)
            verified_file(origin.parent/path, digest)
        operator = origin/'operator'
        result = read(operator/'EXECUTION_RESULTS.json')
        target = next(row for row in result['arms'] if row['slot'] == TARGET)
        verify_records(target, result, origin/'unit-02')
        require(result['round_sha256'] == ORIGIN_SHA256 and result['terminal']['state'] == 'STOPPED'
                and read(operator/'SUPERVISOR_TERMINAL.json') == result['terminal']
                and (operator/'SUPERVISOR.exit').read_text().strip() == '1'
                and (operator/'FINALIZER.exit').read_text().strip() == '0',
                'Historical supervisor did not document its terminal stop')
        original_slot = frozen_source(origin)['slot']
        require(target['live_directory'] == original_slot['live_out']
                and target['score_directory'] == original_slot['score_out'],
                'Historical target outputs do not match its original freeze')
        for number in (1, 2):
            owner = read(origin/f'unit-{number:02d}/ROUND_UNIT_CLAIM.json')['owner']
            require(process_state(owner) == 'GONE', 'Historical unit owner is alive or unknown')
        for row in result['arms']:
            archived = Path(row['archive'])
            verified_file(archived, row['archive_sha256'])
            files = read(archived)['closed_raw_digests']
            for path, digest in files.items():
                verified_file(Path(path), digest)
            if row['slot'] == TARGET:
                continue
            live = Path(row['live_directory'])
            supervision = Path(row['live_supervision'])
            closure = read(live/'writer_closure.json')
            accounting = read(live/'money.json')['calls']
            require(closure['status'] == 'CONFIRMED' and closure['dispatch_closed'] and not closure['remaining']
                    and process_state(read(supervision/'controller-started.json')['process']) == 'GONE'
                    and read(supervision/'controller-exit.json')['exit_code'] == 0
                    and len(accounting) == row['transport_entries'] == row['settled_calls']
                    and all(call['status'] == 'SETTLED' for call in accounting)
                    and sum(call['charged_micro_cny'] for call in accounting) == row['settled_micro_cny']
                    and row['unknown_reservations'] == row['unknown_reserved_micro_cny'] == 0,
                    'Historical Live writers or spending are not proven closed')
        control = next(row for row in result['arms'] if row['slot'] == CONTROL)
        require(control['status'] == 'TECHNICAL_STOP' and control['score_called']
                and control['score']['status'] == 'BUILD_FAIL'
                and read(origin/'unit-02/logs'/f'{CONTROL}.score.exit.json')['exit_code']
                    == control['score']['exit_code'] == 1
                and read(origin/'unit-02/logs/BATCH_TERMINAL.json')['slots'][TARGET]['status'] == 'NOT_STARTED',
                'Historical stop or scoring differs from the registered source')


def profile_method(profile):
    """Exclude the explicitly named instance and operational bindings."""
    value = deepcopy(profile)
    for field in ('scratch_root', 'round_unit', pair.MARKER):
        del value[field]
    for field in ('sha256', 'implementation_sha256'):
        del value['fusion_pair'][field]
    del value['research_fusion']['implementation_sha256']
    del value['research_fusion']['resources']['sha256']
    return value


def resource_method(row, profile):
    path = Path(row['inputs']['research_resources'])
    verified_file(path, profile['research_fusion']['resources']['sha256'])
    values = read(path)
    require(values.pop('score_root') == str(Path(row['slot']['score_out']).parent)
            and values.pop('scratch_root') == profile['scratch_root'],
            'Supplement resource record points outside its registered instance')
    return values


def verify_method(plan, label):
    require(label == TARGET and plan['order'] == [TARGET], 'Supplement permits exactly the target arm')
    origin = Path(plan['locator_supplement'])
    verify_location(origin, Path(plan['round_unit']['root']))
    old = frozen_source(origin)
    new = plan['slots'][label]
    old_slot, new_slot = old['slot'], new['slot']
    for field in ('case_binding', 'shared_public', 'score_binding', 'score_assets', 'phases'):
        require(old_slot[field] == new_slot[field], f'Supplement changed registered {field}')
    for field in ('live_out', 'score_out', 'profile'):
        require(old_slot[field] != new_slot[field], 'Supplement must use fresh run identities')
    for field in ('m1_packet', 'template'):
        verified_file(Path(new['inputs'][field]), old['files'][old['inputs'][field]])
    for field in ('public', 'm2_go_parser', 'modules', 'helm'):
        require(old['inputs'][field] == new['inputs'][field], f'Supplement changed its {field} input')
    for name, digest in old['files'].items():
        if not Path(name).is_relative_to(origin.parent):
            require(new['files'].get(name) == digest, f'Supplement changed a frozen shared asset: {Path(name).name}')
    verified_file(Path(old_slot['profile']), old['files'][old_slot['profile']])
    old_profile, new_profile = (read(Path(slot['profile'])) for slot in (old_slot, new_slot))
    require(resource_method(old, old_profile) == resource_method(new, new_profile)
            and profile_method(old_profile) == profile_method(new_profile)
            and old['quote'] == new['quote'] and plan['round_unit']['number'] == 1,
            'Supplement changed its model-visible method, resources or M1 request')
    verified_file(Path(new['body']), old['files'][old['body']])


def verify_round(plan, index, root):
    from round_guard import slot_identities
    require(plan['order'] == [TARGET] and len(index['units']) == 1
            and index['units'][0]['slots'] == slot_identities(plan)
            and index['limits'] == dict(calls_per_arm=24, reservation_micro_cny=300000, arm_micro_cny=7200000,
                                        total_calls=24, total_micro_cny=7200000, scores=1),
            'Locator supplement requires exactly its independent one-arm limits')
    selection = read(root/'SELECTION.json')
    require(selection['locator_supplement'] == plan['locator_supplement'],
            'Locator supplement has a different approved historical origin')
    verify_origin(Path(plan['locator_supplement']), root)
