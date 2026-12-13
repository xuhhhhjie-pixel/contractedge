"""Adapt a frozen administrator release runner to the ordinary score entry."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys

ROUTE_SCHEMA = 'contractedge.native_release_score_route.v1'
CASE_ID = re.compile(r'[A-Z0-9][A-Z0-9-]*')
DIGEST = re.compile(r'[0-9a-f]{64}')
SCORE_EXITS = {
    'PASS': ('ALL_EXPECTED_CELLS_MATCH', 0),
    'SEMANTIC_FAIL': ('REQUIRED_BEHAVIOR_FAILED', 1),
    'INVALID_PATCH': ('NATIVE_INVALID_PATCH', 1),
    'BUILD_FAIL': ('NATIVE_BUILD_FAIL', 1),
    'EXECUTION_FAIL': ('NATIVE_EXECUTION_FAIL', 2),
    'BUDGET_EXCEEDED': ('NATIVE_BUDGET_EXCEEDED', 1),
    'INVALID_OBSERVATION': ('NATIVE_INVALID_OBSERVATION', 2),
    'INFRA_ERROR': ('NATIVE_INFRA_ERROR', 2),
}


def file_sha(path):
    with path.open('rb') as stream:
        checksum = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
        return checksum.hexdigest()


def confined_file(root, relative):
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or '..' in parts:
        raise ValueError('Native score path is outside its evaluation root')
    path = root / relative
    if not path.resolve(strict=True).is_relative_to(root) or path.is_symlink() or not path.is_file():
        raise ValueError('Native score requires a confined regular file')
    return path


def checked_asset(root, asset):
    path = confined_file(root, asset['path'])
    digest = asset['sha256']
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or file_sha(path) != digest:
        raise ValueError('Native score input digest mismatch')
    return path


def read_regular_result(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Native score result is not a regular file')
        wire = stream.read(16 * 1024 * 1024 + 1)
    if len(wire) > 16 * 1024 * 1024:
        raise ValueError('Native score result exceeds the supported record size')
    return wire


def result_field(row, field):
    for key in field.split('.'):
        if not isinstance(row, dict) or key not in row:
            raise ValueError('Native score result lacks a bound field')
        row = row[key]
    return row


def interpret(raw, contract, *, identities, returncode):
    """Normalize a result only if identity, raw status and actual exit agree."""
    if not isinstance(raw, dict) or raw.get('schema_version') != contract['schema_version']:
        raise ValueError('Native score schema mismatch')
    bindings = contract['bindings']
    if not {'case', 'patch'} <= set(bindings.values()):
        raise ValueError('Native score result must bind the case and submitted patch')
    for field, name in bindings.items():
        if result_field(raw, field) != identities[name]:
            raise ValueError('Native score result identity mismatch')
    status = raw.get('status')
    if not isinstance(status, str) or status not in SCORE_EXITS:
        raise ValueError('Unsupported native score result status')
    expected = contract['statuses'].get(status)
    if (not isinstance(expected, dict) or returncode not in expected['exit_codes']
            or (expected['reason_codes'] is None and status in ('PASS', 'SEMANTIC_FAIL'))
            or (expected['reason_codes'] is not None
                and raw.get('reason_code') not in expected['reason_codes'])):
        raise ValueError('Native score status, reason or exit violates its registered contract')
    if 'passed' in raw and raw['passed'] is not (status == 'PASS'):
        raise ValueError('Native score pass flag disagrees with its status')
    reason, exit_code = SCORE_EXITS[status]
    return {'status': status, 'reason_code': reason}, exit_code


def terminate_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return False
    return True


def run_native(argv, timeout):
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        code = process.wait(timeout=timeout)
    except BaseException:
        terminate_group(process)
        process.wait()
        raise
    if terminate_group(process):
        raise ValueError('Native score left a running process after exit')
    return code


def verify_managed_cleanup(entry, target, output):
    """Ask the bound release cleanup tool to attest closure of its owned containers."""
    with (output / 'native-closure.json').open('xb') as stdout:
        process = subprocess.run([sys.executable, '-B', str(entry), '--root', str(target)],
                                 stdin=subprocess.DEVNULL, stdout=stdout, timeout=65)
    receipt = json.loads(read_regular_result(output/'native-closure.json'))
    states = {path.resolve() for path in target.rglob('owned-container-*.json')
              if not path.name.endswith('.cleanup.json')}
    records = receipt.get('reports')
    if (process.returncode or receipt.get('failures') != [] or not isinstance(records, list)
            or any(row.get('status') not in {'NO_CID_FILE', 'ALREADY_REMOVED', 'REMOVED_EXACT_OWNED_CONTAINER'}
                   for row in records)
            or {Path(row['state']).resolve() for row in records} != states):
        raise ValueError('Native score runtime closure was not confirmed')
    return records


def named_runtime_closure(output, prefix, patch_sha256):
    """Reconcile the native scorer's exact published per-run Docker name."""
    if not re.fullmatch(r'[a-z0-9]+-', prefix):
        raise ValueError('Invalid native runtime name contract')
    owned = [directory for directory in output.glob(f'evidence-{prefix}*')
             if directory.is_dir() and not directory.is_symlink()]
    if len(owned) > 1:
        raise ValueError('More than one native runtime identity')
    records = []
    for directory in owned:
        name = directory.name.removeprefix('evidence-')
        patch = directory/'candidate.patch'
        if (not re.fullmatch(re.escape(prefix)+r'[a-f0-9]{32}', name)
                or not patch.is_file() or patch.is_symlink() or file_sha(patch) != patch_sha256):
            raise ValueError('Native runtime evidence does not match the submitted patch')
        query = ['docker','ps','-aq','--no-trunc','--filter',f'name=^/{name}$']
        remaining = subprocess.check_output(query,text=True,timeout=15).splitlines()
        if remaining:
            if len(remaining)!=1 or not DIGEST.fullmatch(remaining[0]):
                raise ValueError('Unexpected number or identity of native runtime containers')
            receipt = json.loads(subprocess.check_output(['docker','inspect',remaining[0]],timeout=15))[0]
            mounts = [Path(item['Source']) for item in receipt.get('Mounts', []) if item.get('Type')=='bind']
            if (receipt['Id']!=remaining[0] or receipt['Name']!='/'+name
                    or not any(source.is_absolute() and source.is_relative_to(directory) for source in mounts)):
                raise ValueError('Native score cannot establish ownership of the running container')
            subprocess.run(['docker','rm','-f',remaining[0]], check=True, timeout=30, capture_output=True)
            if subprocess.check_output(query,text=True,timeout=15).strip():
                raise ValueError('Native runtime container remains after exact cleanup')
        records.append({'run_id':name,'evidence_dir':str(directory),'closed':True,
                        'removed_after_delegate':bool(remaining)})
    with (output/'named-native-closure.json').open('x') as stream:
        json.dump({'records':records},stream)
        stream.write('\n')
    return records


def run(evaluation, case, patch, output):
    if not CASE_ID.fullmatch(case):
        raise ValueError('Invalid native score case identity')
    evaluation = evaluation.resolve(strict=True)
    route_path = confined_file(evaluation, f'native-release-routes/{case}.json')
    route_wire = route_path.read_bytes()
    route = json.loads(route_wire)
    if route['schema_version'] != ROUTE_SCHEMA or route['case_id'] != case:
        raise ValueError('Native score route does not bind the requested case')
    patch = patch.resolve(strict=True)
    patch_sha = file_sha(patch)
    for name in ('broken', 'native_adapter'):
        checked_asset(evaluation, route[name])
    wrapper = checked_asset(evaluation, route['runner'])
    binding = route.get('runner_binding')
    if binding is not None:
        bound = checked_asset(evaluation, binding)
        if bound != wrapper.with_name('NATIVE.json'):
            raise ValueError('Native score runner binding is not its registered sibling')
    cleanup = checked_asset(evaluation, route['managed_cleanup']) if 'managed_cleanup' in route else None
    runtime_prefix = route.get('named_runtime_prefix')
    if cleanup is not None and runtime_prefix is not None:
        raise ValueError('Multiple native closure contracts')
    kind = route['output_kind']
    timeout = route['timeout_seconds']
    envelope = route.get('score_time_envelope')
    if envelope is not None:
        from score_time_envelope import validate
        validate(route, case)
        checked_asset(evaluation, route['transport_shim'])
        checked_asset(evaluation, route['oracle'])
    elif kind not in ('file', 'directory') or type(timeout) is not int or not 0 < timeout <= 3600:
        raise ValueError('Invalid native score output or timeout contract')
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    target = output.resolve(strict=True) / ('native' if kind == 'directory' else 'native-score.json')
    closures = None
    try:
        code = run_native([sys.executable, '-B', str(wrapper), '--patch', str(patch),
                           '--output', str(target)], timeout)
    except subprocess.TimeoutExpired:
        with (output / 'native-timeout.json').open('x') as stream:
            json.dump({'status': 'SCORER_TIMEOUT', 'case_id': case, 'timeout_seconds': timeout,
                       'patch_sha256': patch_sha, 'route_sha256': sha256(route_wire).hexdigest()}, stream)
            stream.write('\n')
        raise
    finally:
        if cleanup is not None:
            if target.is_symlink():
                raise ValueError('Native score output escapes the cleanup root')
            closures = verify_managed_cleanup(cleanup, target, output)
        elif runtime_prefix is not None:
            closures = named_runtime_closure(output,runtime_prefix,patch_sha)
    if target.is_symlink() or not (target.is_file() if kind == 'file' else target.is_dir()):
        raise ValueError('Native score output is not the registered file or directory')
    result_path = target if kind == 'file' else target / 'score.json'
    raw_wire = read_regular_result(result_path)
    identities = {'case': case, 'patch': patch_sha, 'broken': route['broken']['sha256'],
                  'adapter': route['native_adapter']['sha256']}
    raw = json.loads(raw_wire)
    result, status = interpret(raw, route['result'], identities=identities, returncode=code)
    if runtime_prefix is not None and result['status'] in ('PASS','SEMANTIC_FAIL','BUILD_FAIL'):
        if (not closures or closures[0]['removed_after_delegate'] or raw.get('run_id')!=closures[0]['run_id']
                or raw.get('evidence_dir')!=closures[0]['evidence_dir']):
            raise ValueError('Native output does not bind its closed runtime')
    if cleanup is not None and result['status'] in ('PASS','SEMANTIC_FAIL','BUILD_FAIL') and not closures:
        raise ValueError('No native runtime closure receipts cover the classification')
    if envelope is not None and result['status'] in ('PASS', 'SEMANTIC_FAIL'):
        from score_time_envelope import require_closed_roles
        require_closed_roles(closures, envelope, patch_sha)
    if file_sha(patch) != patch_sha or route_path.read_bytes() != route_wire:
        raise ValueError('Native score patch or route changed during execution')
    result.update(case_id=case, patch_sha256=patch_sha, adapter_sha256=sha256(route_wire).hexdigest(),
                  native_score_sha256=sha256(raw_wire).hexdigest(), native_exit_code=code,
                  native_adapter_sha256=identities['adapter'])
    with (output / 'score.json').open('x') as stream:
        json.dump(result, stream, sort_keys=True)
        stream.write('\n')
    return status


def interrupt(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    signal.signal(signal.SIGTERM, interrupt)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluation-root', type=Path, required=True)
    parser.add_argument('--case-id', required=True)
    parser.add_argument('--patch', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        return run(args.evaluation_root, args.case_id, args.patch, args.output)
    except subprocess.TimeoutExpired:
        print('Native scorer timed out', file=sys.stderr)
        return 124
    except (OSError, ValueError, KeyError, TypeError):
        # Raw native output remains under the administrator output directory.
        print('Native scorer inputs, output or process state failed validation', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
