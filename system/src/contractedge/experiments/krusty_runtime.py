"""Shared Krusty execution and artifact interpretation from the frozen M4 runtime."""
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import uuid

from contractedge.dataset.benchmark import file_sha
from contractedge.execution.public import cleanup_owned_containers
from contractedge.experiments import m1, m4_yaml


def tree_sha(root, *, exclude_root=()):
    """Published source tree identity, including path kinds and permissions."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*'), key=lambda p: p.relative_to(root).as_posix()):
        relative = path.relative_to(root)
        if relative.parts[0] in exclude_root:
            continue
        rel = relative.as_posix().encode()
        info = path.lstat()
        if path.is_symlink():
            kind, body = b'L', os.readlink(path).encode()
        elif path.is_dir():
            kind, body = b'D', b''
        elif path.is_file():
            kind, body = b'F', None
        else:
            raise ValueError('Unsupported source entry: ' + str(path))
        digest.update(kind + b'\0' + rel + b'\0' + f'{info.st_mode & 0o777:o}'.encode() + b'\0')
        digest.update((info.st_size if body is None else len(body)).to_bytes(8, 'big'))
        if body is None:
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
        else:
            digest.update(body)
    return digest.hexdigest()


def cli_status(exit_code, channels, assertions, *, observations=None):
    if not assertions:
        return 'UNOBSERVED'
    structured = any(row['op'] in m4_yaml.YAML_OPS for row in assertions)
    parsed = m4_yaml.artifact_yaml(channels.get('artifact')) if structured else None
    details = []
    for index, row in enumerate(assertions):
        channel, op, expected = row['channel'], row['op'], row['value']
        if op in m4_yaml.YAML_OPS:
            detail = m4_yaml.evaluate_assertion(row, parsed)
        elif channel == 'exit_code':
            matches = exit_code == expected
            detail = {'state': 'PASS' if matches else 'FAIL', 'actual': exit_code, 'expected': expected,
                      'code': 'EXIT_STATUS_MATCH' if matches else 'EXIT_STATUS_MISMATCH'}
        elif not channels.get(channel):
            code = 'TEXT_CHANNEL_UNOBSERVED'
            if channel == 'artifact':
                code = 'ARTIFACT_EMPTY' if channel in channels else 'ARTIFACT_NOT_GENERATED'
            detail = {'state': 'UNOBSERVED', 'code': code}
        else:
            present = expected.encode() in channels[channel]
            matches = present if op == 'contains' else not present
            detail = {'state': 'PASS' if matches else 'FAIL', 'actual_contains': present,
                      'code': 'TEXT_MATCH' if matches else 'TEXT_MISMATCH'}
        details.append({'index': index, 'channel': channel, 'op': op, **detail})
    if observations is not None:
        observations.extend(details)
    states = {detail['state'] for detail in details}
    if 'FAIL' in states:
        return 'OBSERVED_ASSERTION_FAIL'
    if 'UNOBSERVED' in states:
        return 'UNOBSERVED'
    if all(row['channel'] == 'exit_code' for row in assertions):
        return 'EXIT_ONLY'
    if (not structured and exit_code != 0 and any(row['channel'] == 'exit_code' for row in assertions)
            and any(row['channel'] == 'stderr' and row['op'] == 'contains' for row in assertions)):
        return 'OBSERVED_EXPECTED_BUSINESS_ERROR'
    return 'OBSERVED_ASSERTION_PASS'


def check_assertions(assertions, *, secret=False):
    if not isinstance(assertions, list) or not 1 <= len(assertions) <= 8:
        raise ValueError('CLI checks require one to eight observation assertions')
    for row in assertions:
        if not isinstance(row, dict):
            raise ValueError('Invalid assertion shape')
        if row.get('op') == m4_yaml.SECRET_OP and not secret:
            raise ValueError('Secret equality is not enabled for this route')
        if row.get('op') in m4_yaml.YAML_OPS:
            m4_yaml.validate_assertion(row)
            continue
        if set(row) != {'channel', 'op', 'value'}:
            raise ValueError('Invalid assertion shape')
        channel, op, value = row['channel'], row['op'], row['value']
        if channel == 'exit_code':
            if op != 'equals' or type(value) is not int or not 0 <= value <= 124:
                raise ValueError('Invalid exit code assertion')
        elif (channel not in {'stdout', 'stderr', 'artifact'} or op not in {'contains', 'not_contains'}
              or not isinstance(value, str) or not 1 <= len(value) <= 4000):
            raise ValueError('Invalid text assertion')


def bind(path, target, writable=False):
    path = Path(path).resolve(strict=True)
    if any(char in str(path) for char in ',\r\n'):
        raise ValueError('Invalid bind path')
    return ['--mount', f'type=bind,src={path},dst={target}' + ('' if writable else ',readonly')]


def docker_ready(image):
    selected = os.environ.get('DOCKER_HOST', '')
    if not selected.startswith('unix:///') or not Path(selected[7:]).is_socket() or os.environ.get('DOCKER_CONTEXT'):
        raise ValueError('Select the local rootless Docker socket via DOCKER_HOST')
    options = subprocess.check_output(['docker', 'info', '--format', '{{json .SecurityOptions}}'], timeout=10)
    if 'name=rootless' not in json.loads(options):
        raise ValueError('A rootless daemon is required')
    if not re.fullmatch('sha256:[0-9a-f]{64}', image):
        raise ValueError('An immutable image ID is required')
    actual = subprocess.check_output(['docker', 'image', 'inspect', '--format', '{{.Id}}', image], timeout=10)
    if actual.decode().strip() != image:
        raise ValueError('The pinned image is unavailable')


def phase(out, name, route, argv, timeout, *, mounts=(), env=None, workdir='/tmp', scratch_writable=True):
    scratch = out / (name + '.scratch')
    scratch.mkdir()
    container = 'ce-m4-exec-' + uuid.uuid4().hex
    command = ['docker', 'run', '--rm', '--pull', 'never', '--name', container, '--network', 'none',
               '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
               '--pids-limit', '256', '--memory', '5g', '--cpus', '2',
               '--tmpfs', '/tmp:rw,nosuid,nodev,exec,size=256m', '--workdir', workdir,
               *bind(scratch, '/scratch', scratch_writable)]
    environment = {'HOME': '/tmp', 'GOTOOLCHAIN': 'local', 'GOPROXY': 'off',
                   'GOSUMDB': 'off', 'GOMAXPROCS': '2', 'CGO_ENABLED': '0', **(env or {})}
    for key, value in environment.items():
        command += ['--env', f'{key}={value}']
    for path, target, writable in mounts:
        command += bind(path, target, writable)
    command += [route['image'], *argv]
    m1.save(out / f'{name}.argv.json', command)
    start = time.monotonic()
    result = {'returncode': None, 'timeout': False}
    try:
        # The shell only configures the limit and executes positional argv.
        command = ['sh', '-c', 'ulimit -f 8192; exec "$@"', 'm4-log-limit', *command]
        with (out / f'{name}.stdout').open('xb') as stdout, (out / f'{name}.stderr').open('xb') as stderr:
            result['returncode'] = subprocess.run(command, stdout=stdout, stderr=stderr, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        result['timeout'] = True
    except OSError as exc:
        result['launcher_error'] = str(exc)
    finally:
        result['closure'] = cleanup_owned_containers([scratch])
        result['seconds'] = time.monotonic() - start
        result['stdout_sha256'] = file_sha(out / f'{name}.stdout')
        result['stderr_sha256'] = file_sha(out / f'{name}.stderr')
        m1.save(out / f'{name}.json', result)
    return result


def krusty_invocation(route, name):
    invocations = route['invocations']
    if not isinstance(name, str) or name not in invocations:
        raise ValueError('Krusty invocation is not registered')
    relative = invocations[name]
    if (not isinstance(relative, str) or not relative
            or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', component)
                   for component in relative.split('/'))):
        raise ValueError('Krusty input must be a registered relative directory')
    root = Path(route['fixture_root'])
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError('Krusty fixture root must be a canonical absolute directory')
    if any(path.is_symlink() for path in root.rglob('*')):
        raise ValueError('Krusty fixture roots cannot contain symlinks')
    if tree_sha(root) != route['fixture_tree_sha256']:
        raise ValueError('The Krusty fixture identity changed')
    if not (root / relative).is_dir():
        raise ValueError('The registered Krusty input directory is missing')
    mounts = [{'path': str(root), 'target': '/input'}]
    args = [f'/input/{relative}']
    if helm := route.get('helm'):
        executable = Path(helm['path'])
        if (not executable.is_absolute() or executable.resolve(strict=True) != executable
                or not executable.is_file() or not os.access(executable, os.X_OK)
                or file_sha(executable) != helm['sha256']):
            raise ValueError('The pinned local Helm identity changed')
        mounts.append({'path': str(executable), 'target': '/helm/helm'})
        args.append('--local-helm')
    return {'args': args, 'public_inputs': mounts}


def phase_status(result, out, name):
    if result['closure']['status'] != 'OWNED_CONTAINERS_CLOSED':
        return 'INFRA_CLEANUP_UNCONFIRMED'
    if result['timeout']:
        return 'BUILD_TIMEOUT' if name == 'build' else 'CHECK_TIMEOUT'
    if ('launcher_error' in result or result['returncode'] is None
            or result['returncode'] in (125, 126, 127, 137) or result['returncode'] < 0):
        return 'INFRA_EXECUTION'
    if name == 'build' and result['returncode'] != 0:
        stderr = (out / 'build.stderr').read_text(errors='replace')
        if any(message in stderr for message in ('no space left on device', 'read-only file system',
                                                  'GOPROXY=off', 'module lookup disabled')):
            return 'INFRA_BUILD_ENV'
        return 'CHECK_BUILD_FAILED'
    return None


def observe_cli(out, returncode, *, assertions=None, artifact_diagnostics=False):
    channels = {name: (out / f'run.{name}').read_bytes() for name in ('stdout', 'stderr')}
    result = {}
    observed = out / 'run.scratch' / 'rendered.yaml'
    if observed.is_file() and not observed.is_symlink() and observed.stat().st_size <= 8 * 1024**2:
        channels['artifact'] = observed.read_bytes()
        result['artifact_sha256'] = m1.sha(channels['artifact'])
    if artifact_diagnostics:
        result['yaml_status'] = m4_yaml.artifact_yaml(channels.get('artifact'))[0]
    if assertions is None:
        result['status'] = 'ENGINEERING_OUTPUT_CAPTURED' if any(channels.values()) else 'UNOBSERVED'
    else:
        observations = []
        result['status'] = cli_status(returncode, channels, assertions, observations=observations)
        if observations:
            result['assertion_observations'] = observations
    return result


def execute_candidate(source, source_sha, route, check, out, deadline):
    """Rebuild pinned Krusty from an action-bound, read-only source snapshot."""
    if shutil.disk_usage(out.parent).free < 2 * 1024**3:
        raise ValueError('Insufficient disk headroom for a candidate build')
    if tree_sha(source) != source_sha:
        raise ValueError('Candidate snapshot identity changed before execution')
    invocation = krusty_invocation(route, check['invocation'])
    out.mkdir(mode=0o700)
    build, cache, tmp, adapter = (out / name for name in ('build-products', 'build-cache', 'go-tmp', 'adapter'))
    for path in (build, cache, tmp, adapter):
        path.mkdir()
    path = adapter / 'main.go'
    path.write_bytes(files(__package__).joinpath('krusty_runner.go').read_bytes())
    mounts = [(source, '/work', False), (build, '/out', True), (cache, '/cache', True),
              (tmp, '/gotmp', True), (Path(route['modules']), '/modules', False), (adapter, '/adapter', False)]
    env = {'GOCACHE': '/cache', 'GOTMPDIR': '/gotmp', 'GOWORK': 'off', 'GOMODCACHE': '/modules'}
    build_command = ['go', 'build', '-p', '2', '-mod=readonly', '-buildvcs=false', '-o', '/out/program', '/adapter/main.go']

    def time_for(limit):
        seconds = min(limit, deadline-time.monotonic())
        if seconds <= 0:
            raise TimeoutError('Candidate check action window expired')
        return seconds

    record = phase(out, 'build', route, build_command, time_for(route['build_seconds']),
                   mounts=mounts, env=env, workdir='/work/api')
    result = {'source_sha256': source_sha, 'build': record, 'adapter_sha256': file_sha(path)}
    status = phase_status(record, out, 'build')
    if record['closure']['status'] == 'OWNED_CONTAINERS_CLOSED':
        shutil.rmtree(cache)
    binary = build / 'program'
    if status:
        result['status'] = status
    elif not binary.is_file() or binary.is_symlink():
        result['status'] = 'UNOBSERVED_NO_BINARY'
    else:
        run_mounts = [(build, '/binary', False)]
        run_mounts += [(asset['path'], asset['target'], False) for asset in invocation['public_inputs']]
        runtime = phase(out, 'run', route, ['/binary/program', *invocation['args']],
                        time_for(route['run_seconds']), mounts=run_mounts)
        status = phase_status(runtime, out, 'run')
        code = runtime['returncode']
        result.update(binary_sha256=file_sha(binary), run=runtime, production_exit=code)
        if status is None and code in (0, 1):
            result.update(observe_cli(out, code, assertions=check['checks'], artifact_diagnostics=True))
            result['production_status'] = 'KRUSTY_COMPLETED' if code == 0 else 'KRUSTY_INPUT_ERROR'
        else:
            result['status'] = status or 'CHECK_RUNTIME_ERROR'
    if tree_sha(source) != source_sha:
        raise ValueError('Candidate snapshot identity changed during execution')
    m1.save(out / 'RESULT.json', result)
    return result
