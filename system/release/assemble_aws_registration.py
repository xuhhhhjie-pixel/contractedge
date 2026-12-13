"""Derive a case-only review record from actual AWS measurements and locked release inputs."""

from hashlib import sha256
import argparse
import json
from pathlib import Path

CASE = 'R4-AWS-LBC-4876'
ROLES = {'selection', 'candidate', 'evaluator'}
RESULTS = {'PASS', 'SEMANTIC_FAIL', 'INVALID_PATCH', 'INVALID_OBSERVATION',
           'BUILD_FAIL', 'EXECUTION_FAIL', 'BUDGET_EXCEEDED', 'INFRA_ERROR'}
STAGE_FLOORS = {'live_required_free', 'sealed_retained', 'score_required_free',
                'score_start_margin', 'post_score_retained'}


def digest(path):
    value = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def verified(root, item):
    relative = Path(item['path'])
    path = root / relative
    if (relative.is_absolute() or '..' in relative.parts or path.is_symlink()
            or not path.resolve(strict=True).is_relative_to(root) or digest(path) != item['sha256']):
        raise ValueError('Controlled score asset identity changed')
    return path


def read_measurement(root):
    closure = load(root / 'AWS_MEASUREMENT_CLOSED.json')
    if closure['mode'] != 'ENGINEERING_ONLY' or closure['formal_calls'] != 0:
        raise ValueError('A distinct engineering measurement is required')
    result = load(verified(root, {'path':str(Path(closure['result']['path']).relative_to(root)),
                                  'sha256':closure['result']['sha256']}))
    if (result['status'] != 'PASS' or not result['qualification_only'] or result['official_scores']
            or {r['stage'] for r in result['closures'] if r['closed']} != ROLES):
        raise ValueError('AWS engineering score or ownership closure is incomplete')
    sample = closure['measurements']
    recording = verified(root, {'path':str(Path(sample['path']).relative_to(root)),
                                'sha256':sample['sha256']})
    measurements = [json.loads(line) for line in recording.read_bytes().splitlines()]
    if not measurements or {k for row in measurements for k in row['stages']} != ROLES:
        raise ValueError('Missing AWS measurements from a runtime phase')
    floor = {key:max(row['all_owned_results_and_scratch'][key] for row in measurements)
             for key in ('bytes','inodes')}
    return result, sample['sha256'], floor


def proposed_record(assets, approved, measurement):
    """The input is the issued asset record and measured public and score phases."""
    registration = approved['registration']
    if approved['case_id'] != CASE or registration['score_admin_lock']['sample'] == '':
        raise ValueError('Wrong AWS administrator release')
    for item in approved['assets']:
        verified(assets,item)
    lock = registration['score_admin_lock']
    for name, expected in lock['evaluation'].items():
        verified(assets, {'path':name,'sha256':expected})
    adapter_hash = registration['score_identity']['adapter_sha256']
    adapter = [n for n,v in lock['evaluation'].items() if v == adapter_hash]
    if len(adapter) != 1:
        raise ValueError('The registered AWS route must be unique')
    route = load(assets / adapter[0])
    statuses = route['result']['statuses']
    if (route['case_id'] != CASE or route.get('output_kind') != 'directory'
            or route.get('managed_cleanup') is None or statuses.keys() != RESULTS
            or any(not row.get('reason_codes') or not row.get('exit_codes') for row in statuses.values())
            or route['broken']['sha256'] != registration['score_public_identity']['broken-source.tar.gz']):
        raise ValueError('AWS release result, closure or Broken contract is incomplete')
    for key in ('runner','runner_binding','native_adapter','managed_cleanup','broken'):
        item = route[key]
        if lock['evaluation'].get(item['path']) != item['sha256']:
            raise ValueError(f'AWS route lacks a locked {key}')
    result, measurements_sha256, observed = read_measurement(measurement)
    if result['reference_sha256'] != approved['reference_sha256']:
        raise ValueError('AWS measured reference differs from approved release')
    floors = registration['resource_floors']['BASELINE']
    if (floors.keys() != STAGE_FLOORS or not approved.get('public_phase_evidence_sha256')
            or any(type(value) is not int or value < 0
                   for phase in floors.values() for value in phase.values())
            or any(floors['score_required_free'][key] < value for key,value in observed.items())):
        raise ValueError('AWS stage floors or their evidence are incomplete')
    return {'case_id':CASE,'state':'PROPOSED_FOR_REVIEW','registration':registration,
            'owned_measurements_sha256':measurements_sha256,'observed_scoring_peak':observed,
            'formal_scores':0,'write_to_registry':False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ('assets','approved','measurement','output'):
        parser.add_argument(f'--{label}', required=True, type=Path)
    args = parser.parse_args()
    row = proposed_record(args.assets.resolve(strict=True), load(args.approved),
                          args.measurement.resolve(strict=True))
    with args.output.open('x') as stream:
        json.dump(row,stream,indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
