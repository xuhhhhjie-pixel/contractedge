"""Launch one separately authorized score with an explicit child umask.

The original scoring entry, patch, command policy and container isolation are reused.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import stat
import subprocess
import tempfile

SCORER_UMASK = 0o022
QUALIFICATION_CASE = 'CE-LOCAL-SCORE-FIXTURE'
DEFAULT_SCORE_TIMEOUT_SECONDS = 900
MAX_SCORE_TIMEOUT_SECONDS = 3600
SCORER_CLEANUP_GRACE_SECONDS = 75
PAIR_EXITS = {('PASS', 'ALL_EXPECTED_CELLS_MATCH'): 0,
              ('SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED'): 1}


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    h = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_once(path, record):
    with path.open('x') as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def child_environment():
    return {k:v for k,v in os.environ.items()
            if k not in {'PYTHONPATH','OPENAI_API_KEY','DEEPSEEK_API_KEY','OPENAI_BASE_URL'}}


def run_with_score_umask(argv, **kwargs):
    return subprocess.run(argv, umask=SCORER_UMASK, **kwargs)


def authorization_path(freeze_path):
    return freeze_path.resolve().with_name('AUTHORIZATION.json')


def approval_binding(freeze, freeze_sha):
    if freeze.get('status') == 'PREPARED_RECOVERY_NOT_AUTHORIZED':
        return {'status':'AUTHORIZED_RECOVERY_SCORE_ONCE', 'freeze_sha256':freeze_sha,
                'run_id':freeze['run_id'], 'patch_sha256':freeze['patch_sha256'],
                'slot':freeze['slot'], 'max_calls':1}
    slot = {'slot': freeze['slot']} if 'slot' in freeze else {}
    return {'status': 'AUTHORIZED_SUPPLEMENTAL_SCORE_ONCE', 'freeze_sha256': freeze_sha,
            'run_id': freeze['run_id'], 'patch_sha256': freeze['patch_sha256'], 'max_calls': 1, **slot}


def validated_approval(freeze_path, approval_path, *, recovery=False):
    expected_path = authorization_path(freeze_path)
    if approval_path != expected_path or approval_path.is_symlink() or not approval_path.is_file():
        raise ValueError('Approval must be the regular AUTHORIZATION.json beside the score freeze')
    freeze_bytes = freeze_path.read_bytes()
    fd = os.open(approval_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Score approval is no longer a regular file')
        approval_bytes = stream.read()
    freeze = json.loads(freeze_bytes)
    approval = json.loads(approval_bytes)
    freeze_sha = sha256(freeze_bytes).hexdigest()
    if freeze.get('status') != ('PREPARED_RECOVERY_NOT_AUTHORIZED' if recovery else 'PREPARED_NOT_AUTHORIZED'):
        raise ValueError('Wrong supplemental freeze')
    if 'authorization_path' in freeze and freeze['authorization_path'] != str(expected_path):
        raise ValueError('Frozen score authorization path differs from the sibling contract')
    if not isinstance(approval, dict):
        raise ValueError('Score approval must be a JSON object')
    source = approval.get('source')
    if (not isinstance(source, str) or not source.strip() or type(approval.get('max_calls')) is not int
            or approval != {**approval_binding(freeze, freeze_sha), 'source': source}):
        raise ValueError('A separate explicit approval bound to this frozen supplemental score is required')
    return freeze, {'freeze_sha256': freeze_sha, 'approval_sha256': sha256(approval_bytes).hexdigest(),
                    'max_score_invocations': 1}


def accepted_freeze(freeze_path, approval_path, *, recovery=False):
    freeze, binding = validated_approval(freeze_path, approval_path, recovery=recovery)
    if not all(digest(Path(p)) == sha for p, sha in freeze['files'].items()):
        raise ValueError('A frozen file changed')
    return freeze, binding


def require_qualification_marker(record, qualification):
    marked = record.get('qualification_only') is True
    if marked != qualification or (not marked and record.get('case_id') == QUALIFICATION_CASE):
        raise ValueError('Formal and local score qualification records cannot be interchanged')


def claimed_freeze(freeze_path, plan):
    observed, binding = validated_approval(freeze_path, authorization_path(freeze_path),
                                           recovery=plan['status']=='PREPARED_RECOVERY_NOT_AUTHORIZED')
    if observed != plan or read(Path(plan['output']) / 'CLAIM.json') != binding:
        raise ValueError('Official preflight must be tied to the new claim')
    return observed


def score_timeout(freeze):
    timeout = freeze.get('score_timeout_seconds', DEFAULT_SCORE_TIMEOUT_SECONDS)
    if type(timeout) is not int or timeout < DEFAULT_SCORE_TIMEOUT_SECONDS:
        raise ValueError('Invalid pinned scorer timeout')
    if timeout > MAX_SCORE_TIMEOUT_SECONDS:
        if freeze.get('case_id') != 'R3-PULUMI-KUBERNETES-4426':
            raise ValueError('Invalid pinned scorer timeout')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
        from score_time_envelope import validate_registration
        validate_registration(freeze['case_id'], timeout, freeze['adapter_path'], freeze['adapter_sha256'],
                              freeze['files'], freeze['images'])
    return timeout


def verify_resources(freeze):
    score_timeout(freeze)
    endpoint=freeze['docker_host']
    if os.environ.get('DOCKER_HOST')!=endpoint or os.environ.get('DOCKER_CONTEXT'):
        raise ValueError('The frozen rootless socket is required')
    info=subprocess.check_output(['docker','info','--format','{{json .SecurityOptions}}'],text=True,timeout=15)
    if 'name=rootless' not in json.loads(info) or [os.getuid(),os.getgid()]!=freeze['launcher_uid_gid']:
        raise ValueError('The frozen rootless execution identity changed')
    for image,identity in freeze['images'].items():
        observed=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',image],
                                         text=True,timeout=15).strip()
        if observed!=identity:
            raise ValueError('A pinned image changed')
    for root,minimum in freeze['free_space_minimum_by_path'].items():
        state=os.statvfs(root)
        if state.f_bavail*state.f_frsize<minimum or state.f_favail<100000 or not os.access(root,os.W_OK):
            raise ValueError(f'Insufficient staging resources: {root}')
        if freeze.get('frozen_scratch') is True:
            from contractedge.execution import frozen_scratch
            frozen_scratch.backing_store(Path(root).stat().st_dev, minimum)


def recovery_permission_check(freeze, freeze_path, destination):
    with tempfile.TemporaryDirectory(prefix='ce-recovery-probe-', dir=freeze['scratch_root']) as scratch, \
         (destination/'preflight.stdout').open('xb') as stdout, (destination/'preflight.stderr').open('xb') as stderr:
        result = run_with_score_umask([freeze['argv'][0], freeze['permission_probe'], '--recovery-check',
                                      str(freeze_path), scratch], env=child_environment(),
                                     stdout=stdout, stderr=stderr, timeout=240, check=False)
    if result.returncode:
        raise ValueError('Recovery permission probe failed before claim')


def wait_for_score_resources(freeze, path, stage):
    if 'resource_wait_policy' not in freeze:
        return
    release=Path(__file__).resolve().parents[1]/'release'
    sys.path.insert(0,str(release))
    from host_admission import WAIT_POLICY, check_resources, wait
    if freeze['resource_wait_policy']!=WAIT_POLICY:
        raise ValueError('Unrecognized score resource wait policy')
    topology=freeze['frozen_topology']
    layout={role:record['path'] for role,record in topology.items()}
    wait(path.parent/'resource-wait'/stage,freeze['slot'],stage,lambda:check_resources(
         freeze['resources']['memory_bytes'],freeze['recovery_resources'],topology,layout),
         identity={'score_freeze_sha256':digest(path),'score_id':freeze['run_id'],
                   'patch_sha256':freeze['patch_sha256']})

def execute(freeze_path, approval_path, *, qualification=False, recovery=False):
    freeze, claim = accepted_freeze(freeze_path, approval_path, recovery=recovery)
    if freeze.get('frozen_scratch') is True:
        from contractedge.execution import frozen_scratch
        frozen_scratch.bind(freeze['scratch_root'])
    wait_for_score_resources(freeze, freeze_path,'before-score-claim')
    if recovery:
        import recovery_score_gate as gate
        gate.verify(freeze, freeze_path)
    require_qualification_marker(freeze, qualification)
    if qualification:
        fixture = Path(__file__).resolve().parents[1] / 'tests/fixtures/score_handoff_endpoint.py'
        runner = Path(freeze['argv'][1])
        if (freeze['case_id'] != QUALIFICATION_CASE or freeze['argv'][0] != sys.executable
                or digest(fixture) != freeze['files'].get(str(runner))):
            raise ValueError('Qualification only supports the versioned synthetic endpoint')
    output = Path(freeze['output'])
    parent = output.parent.resolve(strict=True)
    if parent.stat().st_mode & 0o777 != 0o700 or output.exists() or output.is_symlink():
        raise ValueError('A private parent and a new single-use output directory are required')
    if freeze.get('frozen_scratch') is True:
        from contractedge.execution import frozen_scratch
        frozen_scratch.bind(freeze['scratch_root'])
    verify_resources(freeze)
    # Check the same bytes again after the resource checks, just before the
    # atomic claim. Claim receipts always describe the snapshot we validated.
    if validated_approval(freeze_path, approval_path, recovery=recovery) != (freeze, claim):
        raise ValueError('Score binding changed before claim')
    if recovery:
        # Perform the exact permission test before consuming either claim.
        with tempfile.TemporaryDirectory(prefix='ce-first-score-', dir=freeze['scratch_root']) as work:
            probe = Path(work)
            recovery_permission_check(freeze, freeze_path, probe)
            if accepted_freeze(freeze_path, approval_path, recovery=True) != (freeze, claim):
                raise ValueError('Recovery binding changed before claim')
            wait_for_score_resources(freeze,freeze_path,'after-recovery-permission-probe')
            gate.verify(freeze, freeze_path)
            gate.claim_once(Path(freeze['registry']), freeze, claim)
            output.mkdir(mode=0o700)
            write_once(output/'CLAIM.json', claim)
            for name in ('preflight.stdout','preflight.stderr'):
                with (output/name).open('xb') as stream:
                    stream.write((probe/name).read_bytes())
                    stream.flush()
                    os.fsync(stream.fileno())
        gate_exit = 0
    else:
        output.mkdir(mode=0o700)
        write_once(output / 'CLAIM.json', claim)
        gate_exit = normal_permission_check(freeze, freeze_path, output)
    if gate_exit:
        write_once(output / 'RESULT.json', {'status': 'PREFLIGHT_FAILED', 'scorer_invocations': 0,
                                            'exit_code': gate_exit})
        return gate_exit if gate_exit > 0 else 128 - gate_exit
    try:
        claimed_freeze(freeze_path, freeze)
        if recovery:
            gate.verify(freeze, freeze_path, claimed=claim)
    except (OSError, ValueError):
        write_once(output / 'RESULT.json', {'status': 'PREFLIGHT_FAILED', 'scorer_invocations': 0,
                                            'exit_code': 2, 'reason': 'CLAIM_BINDING_CHANGED'})
        return 2
    wait_for_score_resources(freeze, freeze_path,'before-scorer-start')
    if freeze.get('resource_wait_policy'):
        verify_resources(freeze)
    return invoke_scorer(freeze, output)


def normal_permission_check(freeze, freeze_path, output):
    with tempfile.TemporaryDirectory(prefix='ce-score-preflight-', dir=freeze['scratch_root']) as scratch, \
         (output / 'preflight.stdout').open('xb') as stdout, (output / 'preflight.stderr').open('xb') as stderr:
        try:
            gate = run_with_score_umask([freeze['argv'][0], freeze['permission_probe'], str(freeze_path), scratch],
                                        env=child_environment(), stdout=stdout, stderr=stderr, timeout=240, check=False)
            gate_exit = gate.returncode
        except subprocess.TimeoutExpired:
            gate_exit = 124
    return gate_exit


def invoke_scorer(freeze, output):
    timeout = score_timeout(freeze)
    write_once(output / 'INVOCATION.json', {'argv': freeze['argv'], 'umask': '022',
               'patch_sha256': freeze['patch_sha256'], 'max_calls': 1,
               'preflight_sha256': digest(output / 'preflight.stdout')})
    # INVOCATION is durable intent. The following receipt distinguishes a
    # known start from an interrupted launcher with no start/exit evidence.
    exit_code = None
    calls = 0
    failure = 'SCORER_LAUNCH_FAILED'
    with (output / 'score.stdout').open('xb') as stdout, (output / 'score.stderr').open('xb') as stderr:
        try:
            scorer = subprocess.Popen(freeze['argv'], env=child_environment(), stdin=subprocess.DEVNULL,
                                      stdout=stdout, stderr=stderr, umask=SCORER_UMASK)
        except OSError:
            pass
        else:
            calls = 1
            try:
                write_once(output / 'SCORER_STARTED.json', {'pid': scorer.pid, 'scorer_invocations': calls})
                try:
                    exit_code = scorer.wait(timeout=timeout)
                    failure = 'NO_RESULT_OR_BAD_EXIT'
                except subprocess.TimeoutExpired:
                    failure = 'SCORER_TIMEOUT'
            finally:
                if scorer.poll() is None:
                    if timeout != DEFAULT_SCORE_TIMEOUT_SECONDS:
                        # Opt-in wrappers use SIGTERM to close the pinned
                        # named container before the outer process is reaped.
                        scorer.terminate()
                        try:
                            scorer.wait(timeout=SCORER_CLEANUP_GRACE_SECONDS)
                        except subprocess.TimeoutExpired:
                            pass
                    if scorer.poll() is None:
                        scorer.kill()
                        scorer.wait()
    record = {'scorer_invocations': calls, 'exit_code': exit_code, 'patch_sha256': freeze['patch_sha256'],
              'status': 'NOT_SCORED', 'reason': failure}
    artifact = Path(freeze['argv'][-1]) / 'score.json'
    if exit_code is not None and artifact.is_file():
        try:
            raw_bytes = artifact.read_bytes()
            raw = json.loads(raw_bytes)
            if freeze.get('result_contract') is not None:
                # Opt-in route: the lock declared a native result contract. The fixed table, not the
                # result, supplies reason_code and the adapter digest; any mismatch is rejected.
                from contractedge.graph_repair.harness import native_score_result
                view = native_score_result.interpret(
                    raw, contract=freeze['result_contract'], case_id=freeze['case_id'],
                    patch_sha256=freeze['patch_sha256'], adapter_sha256=freeze['adapter_sha256'])
                if view['exit_code'] != exit_code:
                    raise ValueError('Native scorer result does not agree with its exit code')
                status, reason = view['status'], view['reason_code']
            else:
                if (raw['patch_sha256'] != freeze['patch_sha256'] or raw['case_id'] != freeze['case_id']
                        or ('adapter_sha256' in freeze and raw['adapter_sha256'] != freeze['adapter_sha256'])):
                    raise ValueError('Scorer result does not match this submission')
                status, reason = raw['status'], raw['reason_code']
            if status in ('PASS', 'SEMANTIC_FAIL') and PAIR_EXITS.get((status, reason)) != exit_code:
                raise ValueError('Scorer result does not agree with its exit code')
            record.update(status=status, reason=reason, score_sha256=sha256(raw_bytes).hexdigest())
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            record.update(reason='INVALID_SCORE_RESULT')
    write_once(output / 'RESULT.json', record)
    if record['status'] == 'NOT_SCORED':
        return 124 if failure == 'SCORER_TIMEOUT' else 2
    return exit_code if exit_code >= 0 else 128 - exit_code


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--freeze',type=Path,required=True)
    parser.add_argument('--authorization',type=Path,required=True)
    parser.add_argument('--qualification', action='store_true')
    args=parser.parse_args()
    return execute(args.freeze.resolve(strict=True), args.authorization, qualification=args.qualification)


if __name__=='__main__':
    raise SystemExit(main())
