"""Adapt a frozen category scorer to the administrator's one-shot score entry.

The published entry still validates, applies and evaluates the patch. The host
adapter only binds inputs, supervises its Docker container and relays the result.
"""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
import sys
from hashlib import sha256
from uuid import uuid4

SCHEMA = 'contractedge.category_release_score_route.v1'
RESULT_SCHEMA = 'contractedge.case_score.v2'
_OUTCOMES = {
    'PASS': ('PASS', 'PASS', 0),
    'SEMANTIC_FAIL': ('SEMANTIC_FAIL', 'SEMANTIC_FAIL', 1),
    'INVALID_PATCH': ('INVALID_PATCH', 'INVALID_PATCH', 1),
    'PATCH_APPLY_ERROR': ('INFRA_ERROR', 'EXECUTION_ERROR', 2),
    'BUILD_OR_RUN_ERROR': ('INFRA_ERROR', 'EXECUTION_ERROR', 2),
    'OBSERVATION_INVALID': ('INVALID_OBSERVATION', 'OBSERVER_FAIL', 2),
    'TIMEOUT': ('BUDGET_EXCEEDED', 'OBSERVER_FAIL', 1),
}
_DIGEST = re.compile(r'[a-f0-9]{64}')


def digest(path):
    with path.open('rb') as stream:
        value = sha256()
        for block in iter(lambda: stream.read(1024**2), b''):
            value.update(block)
        return value.hexdigest()


def read(path):
    def unique(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError('Duplicate category score JSON key')
            values[key] = value
        return values

    with path.open('rb') as stream:
        result = json.load(stream, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError('Expected a category score object')
    return result


def confined(root, relative):
    path = Path(relative)
    if path.is_absolute() or not path.parts or '..' in path.parts:
        raise ValueError('Invalid category scoring asset path')
    resolved = (root / path).resolve(strict=True)
    if resolved != root / path or not resolved.is_file():
        raise ValueError('Expected a regular category scoring asset')
    return resolved


def bound_file(root, record):
    path = confined(root, record['path'])
    if digest(path) != record['sha256']:
        raise ValueError('Category scoring asset digest differs')
    return path


def validate_result(native, native_exit, closure, *, route, patch_digest, adapter_digest):
    raw_path = confined(native, 'score.json')
    raw = read(raw_path)
    status = raw.get('status')
    if raw.get('case_id') != route['case_id'] or status not in _OUTCOMES:
        raise ValueError('Category scorer emitted the wrong case or an unknown status')
    if native_exit != (0 if status == 'PASS' else 1):
        raise ValueError('Category score and delegate exit disagree')
    if status in ('INVALID_PATCH', 'PATCH_APPLY_ERROR'):
        # The authoritative early-return records have no patch digest. Their
        # invocation is bound before calling the delegate, and they may never
        # become a behavioral result.
        if closure is not None or set(raw) != {'case_id', 'status', 'detail'}:
            raise ValueError('Category patch failure has conflicting runtime evidence')
    else:
        run = read(confined(native, 'RUN.json'))
        observed = {
            'version': route['version'],
            'patch_sha256': patch_digest,
            'binding_sha256': route['binding']['sha256'],
            'judge_sha256': route['judge']['sha256'],
            'runtime_image': route['permission']['runtime_image'],
            'source_tree_sha256': run['source_tree_sha256'],
            'observation_sha256': digest(confined(native, 'observation')),
            'stderr_sha256': digest(confined(native, 'stderr')),
        }
        if (closure is None or closure['remaining'] or not _DIGEST.fullmatch(run['source_tree_sha256'])
                or any(raw.get(key) != value for key, value in observed.items())
                or type(raw.get('exit')) is not int or raw['exit'] != closure['exit_code']
                or (status in ('PASS', 'SEMANTIC_FAIL') and raw['exit'] != 0)
                or closure['timed_out'] != (status == 'TIMEOUT')
                or (closure['output_limited'] and status not in ('OBSERVATION_INVALID', 'TIMEOUT'))):
            raise ValueError('Category scorer receipt differs from the bound run')
    unified_status, outcome, exit_code = _OUTCOMES[status]
    return {
        'schema_version': RESULT_SCHEMA,
        'case_id': route['case_id'],
        'status': unified_status,
        'native_outcome': outcome,
        'passed': unified_status == 'PASS',
        'patch_sha256': patch_digest,
        'submitted_patch_sha256': patch_digest,
        'protocol_binding': {'adapter_sha256': adapter_digest},
        'category_result': {'status': status, 'sha256': digest(raw_path), 'delegate_exit_code': native_exit},
    }, exit_code


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def supervised_delegate(entry, case, patch, native, image):
    # Load the exact released score program. The interception only gives its
    # single Docker invocation a unique name for shutdown on error or timeout.
    old_argv = sys.argv
    sys.path.insert(0, str(entry.parent))
    try:
        delegate = runpy.run_path(str(entry))
        run = delegate['main'].__globals__
        execute = run['run_container_bounded']
        closure = None
        calls = 0

        def supervised(argv, *args, **kwargs):
            nonlocal calls, closure
            if calls or argv[:2] != ['docker', 'run'] or image not in argv:
                raise ValueError('Expected the category scorer to make one pinned Docker invocation')
            calls += 1
            name = 'ce-category-score-' + uuid4().hex
            command = [*argv[:2], '--name', name, *argv[2:]]
            try:
                result = execute(command, *args, **kwargs)
            finally:
                # Listing must succeed even if Docker already removed the
                # container. Inspection failure alone does not prove closure.
                list_command = ['docker', 'ps', '-aq', '--filter', f'name=^/{name}$']
                remaining = subprocess.check_output(list_command, text=True, timeout=15).splitlines()
                if remaining:
                    subprocess.run(['docker', 'rm', '-f', *remaining], capture_output=True,
                                   check=True, timeout=30)
                remaining = subprocess.check_output(list_command, text=True, timeout=15).splitlines()
                if remaining:
                    raise ValueError('The category scoring container remains active')
            closure = {'container': name, 'remaining': remaining, 'exit_code': result.returncode,
                       'timed_out': result.timed_out, 'output_limited': result.output_limited}
            return result

        run['run_container_bounded'] = supervised
        sys.argv = [str(entry), '--case-id', case, '--patch', str(patch), '--output', str(native)]
        return run['main'](), closure
    finally:
        sys.argv = old_argv
        sys.path.pop(0)


def score(evaluation, case, patch, output):
    if not re.fullmatch(r'[A-Z0-9]+(?:-[A-Z0-9]+)+', case):
        raise ValueError('Invalid category case identifier')
    route_path = confined(evaluation, f'category-release-routes/{case}.json')
    route = read(route_path)
    if route.get('schema_version') != SCHEMA or route.get('case_id') != case:
        raise ValueError('Category score route does not bind the requested case')
    directory = Path(route['delegate']['path']).parent
    if (Path(route['judge']['path']) != directory/'rebuilt_release_judges.py'
            or Path(route['binding']['path']) != directory/case/'BINDING.json'
            or Path(route['index']['path']) != directory/'CASES.private.json'):
        raise ValueError('Category release file placement differs')
    entry, judge, binding, index = (bound_file(evaluation, route[key])
                                    for key in ('delegate', 'judge', 'binding', 'index'))
    config = read(binding)
    image = route['permission']['runtime_image']
    if (config.get('case_id') != case or config.get('version') != route['version']
            or config.get('image') != image or config.get('judge_sha256') != digest(judge)
            or read(index).get(case) != {'name': 'BINDING.json', 'sha256': route['binding']['sha256']}):
        raise ValueError('Category route disagrees with the publisher binding')
    bound_file(evaluation, {'path': route['permission']['broken_archive'],
                            'sha256': route['permission']['broken_sha256']})
    patch_digest = digest(patch)
    adapter_digest = digest(route_path)
    output.mkdir(mode=0o700, exist_ok=False)
    write(output/'category-invocation.json', {'case_id': case, 'patch_sha256': patch_digest,
          'adapter_sha256': adapter_digest, 'delegate_sha256': route['delegate']['sha256']})
    native = output/'category-result'
    native_exit, closure = supervised_delegate(entry, case, patch, native, image)
    write(output/'category-closure.json', {'delegate_exit_code': native_exit, 'container': closure})
    if patch_digest != digest(patch) or adapter_digest != digest(route_path):
        raise ValueError('Category score inputs changed during execution')
    result, code = validate_result(native, native_exit, closure, route=route,
                                   patch_digest=patch_digest, adapter_digest=adapter_digest)
    write(output/'score.json', result)
    return code


def shutdown(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluation-root', type=Path, required=True)
    parser.add_argument('--case-id', required=True)
    parser.add_argument('--patch', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, shutdown)
    sys.dont_write_bytecode = True
    return score(args.evaluation_root.resolve(strict=True), args.case_id,
                 args.patch.resolve(strict=True), args.output)


if __name__ == '__main__':
    raise SystemExit(main())
