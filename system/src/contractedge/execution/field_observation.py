"""Opt-in observations of production behavior on registered public inputs.

Run the unchanged published build first. The additional isolated test exercises
one production entry point using public examples. Parse the returned fields on
the host. A missing capture never means the case is correct.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import field_programs

OPTION = 'research_public_fields'
VERSION = 'public-fields-v1'
PREFIX = 'CE_PUBLIC_FIELDS '
MOUNT = '/opt/ce-observation'
VIRTUAL = 'zz_ce_public_fields_test.go'
MAX_WIRE = 1392
ATTEMPT_LIMIT = 2
# Keep unconfirmed offline probes available for qualification, never implicitly enable them in Live.
LIVE_CASES = frozenset({'R4-PROVIDER-AWS-2339'})


@dataclass(frozen=True)
class Spec:
    case: str
    scenario: str
    package: str
    manifest: str
    source: str
    environment: str
    requirement: str
    anchors: tuple
    scope: str
    program: str
    modes: dict
    compare: object

    @property
    def digest(self):
        return sha256(self.program.encode()).hexdigest()


def runner():
    return Path(__file__).resolve().with_name('field_runner') / 'run_public_case.py'


def tool_root():
    return (Path(__file__).resolve().parents[3] / 'release' / 'public-tools').resolve(strict=True)


def binding(spec):
    return {'version': VERSION, 'case': spec.case, 'manifest': spec.manifest,
            'program_sha256': spec.digest, 'runner_sha256': file_sha(runner()),
            'projection_sha256': file_sha(Path(__file__))}


def _exports(row, inputs):
    initial, desired = (set(items) for items in inputs)
    if (set(row) != {'id', 'calls', 'enable', 'disable', 'present'} or type(row['calls']) is not int
            or row['calls'] != 1 or type(row['present']) is not bool):
        raise ValueError('No unique public request')
    expected = {'enable': sorted(desired - initial), 'disable': sorted(initial - desired),
                'present': initial != desired}
    actual = {'present': row['present']}
    for field in ('enable', 'disable'):
        values = row[field]
        if (not isinstance(values, list) or len(values) > 6 or (values and not row['present'])
                or not all(type(x) is str and x in ('error', 'general', 'slowquery') for x in values)):
            raise ValueError('Unrecognized export data')
        actual[field] = sorted(values)
    return expected, actual


def _selector(row, expected):
    if (set(row) != {'id', *expected} or any(type(row[k]) is not str
            or row[k] not in ('', 'east', 'west', 'old', 'new', '20%', '40%') for k in expected)):
        raise ValueError('Unrecognized public selector observation')
    return expected, {key: row[key] for key in expected}


def _merge(row, expected):
    if (set(row) != {'id', 'option', 'revision'} or row['option'] not in ('absent', 'null', 'local', 'other')
            or row['revision'] not in ('old', 'new')):
        raise ValueError('Unrecognized merge observation')
    return expected, {key: row[key] for key in expected}


def catalog():
    specs = (
        Spec(
            'R3-KPT-4746', 'public-kpt-update-package-build', 'pkg/lib/update',
            '044c7236fa1e01b67eadc978ff5f181caa54d27b65a2dcc64cd13b1ff62bf83a',
            '9db137c9d22965c48af8f975cbe4e37dd27827d3f893b2306e6e3e45fe02823b',
            '28217c5dd55e096cbcf34f4c2bf4f24b2ceab9b9fa58ee02d54696b3b86df2d5',
            '778c6097bac62f74f10b5ad072215cd5d7641411f06205b893a92069e0706466',
            ('preserveExplicitNull', 'explicit YAML', 'resource-merge'),
            'Local resource-merge output only: explicit null, opt-out and local scalar with upstream revision',
            field_programs.MERGE, {
                'opt-in': {'option': 'null', 'revision': 'new'},
                'opt-out': {'option': 'absent', 'revision': 'new'},
                'ordinary-value': {'option': 'local', 'revision': 'new'}}, _merge),
        Spec(
            'R4-PROVIDER-AWS-2339', 'public-production-dbinstance-build', 'pkg/controller/rds/dbinstance',
            '0667038baa42b11bd4453e425e28339d7a099db775fde8918e87b17a966bd6f7',
            '78118551cd2567d86b908a206069ad67b74d8f8b9ac5c07e5367fc50fe75e19c',
            'acc3a05f3627e8581f4fe9d4ad3f9bb3e67378e2e794f3090bde8de2d1306979',
            '9d0fa4f3ac08ed389454dfb5dd1389481e985eb68e22e40c382b3ec6aac58da7',
            ('log-export', 'requested exports'), 'Offline DBInstance update request fields only, no AWS call',
            field_programs.EXPORTS, field_programs.EXPORT_INPUTS, _exports),
        Spec(
            'RW-ARGO-CD-27136', 'public-sync-controller-build', 'controller',
            'b2c6f1c638d7b7282492af397bbd589cb1820d5eb54f8ab771766aa909589d0e',
            '804895d7bd54db581614bd48cea73b5430ddb2d542d42f565aca319faefd4356',
            '56c70ad83a549adbcedb281db3e2c14f81b1e22bffa365099bf6dc180ef6e198',
            'e1a2000d638017b484bc9414a94559d6c2f5c6b6d4656f72771279c74a33eac8',
            ('RespectIgnoreDifferences', 'spec.selector', 'ignored fields'),
            'Offline PodDisruptionBudget selector labels and minAvailable after normalization',
            field_programs.SELECTORS, {
                'ignore-zone': {'zone': 'east', 'track': 'new', 'minAvailable': '40%'},
                'ignore-track': {'zone': 'west', 'track': 'old', 'minAvailable': '40%'},
                'no-ignore': {'zone': 'west', 'track': 'new', 'minAvailable': '40%'}}, _selector),
    )
    return {spec.case: spec for spec in specs}


def validate(profile):
    if OPTION not in profile:
        return None
    from contractedge.graph_repair.harness import investigation

    case = profile.get('case', {})
    spec = catalog().get(case.get('id'))
    if (not spec or spec.case not in LIVE_CASES or profile[OPTION] != VERSION or not profile.get('research_fusion')
            or profile.get(investigation.FIELD) not in investigation.ADAPTIVE_VERSIONS
            or profile.get('research_public_feedback') != 'public-feedback-v3'
            or profile.get('public_execution_feedback') != 'public-execution-receipt-v1'
            or profile.get('fusion_pair', {}).get('arm') != 'RESEARCH' or not profile.get('round_unit')
            or profile.get('research', {}).get('m4') != {'kind': 'unregistered'}
            or any(k in profile for k in ('post_edit_public_pair', 'post_edit_public_validation',
                                          'public_product_check', 'public_dependency_locator'))
            or case.get('source_sha256') != spec.source or case.get('task_manifest_sha256') != spec.manifest
            or profile.get('shared_public') != {'kind': 'published-build', 'scenario': spec.scenario,
                                                'environment_sha256': spec.environment}
            or profile.get('tools', {}).get('public_seconds') != 1200):
        raise ValueError('Unregistered research field observation')
    return spec


def select(profile, handoff, task):
    from contractedge.experiments import m1

    spec = validate(profile)
    if not spec:
        return None
    if sha256(task.encode()).hexdigest() != spec.requirement:
        raise ValueError('Public field observation task mismatch')
    docs = {'task': {'text': task, 'first_line': 1}}
    for item in handoff.get('clear_requirements', []):
        if item.get('type') != 'change':
            continue
        for src in item.get('sources', []):
            if (isinstance(src, dict) and src.get('document') == 'task' and m1._quoted(src, docs)
                    and any(word in src['quote'] for word in spec.anchors)):
                return spec
    return None


def evaluate(spec, rows):
    """Compare fields, never a status label from candidate-controlled code."""
    if type(rows) is not list or len(rows) != len(spec.modes):
        raise ValueError('Incomplete field observation')
    differences = {}
    for row, (mode, expected) in zip(rows, spec.modes.items()):
        if type(row) is not dict or row.get('id') != mode:
            raise ValueError('Unregistered observation mode')
        expected, actual = spec.compare(row, expected)
        missing = {k: {'expected': v, 'observed': actual[k]} for k, v in expected.items() if v != actual[k]}
        if missing:
            differences[mode] = missing
    result = {'status': 'MISMATCH' if differences else 'OBSERVED_MATCH', 'differences': differences,
              'modes': list(spec.modes)}
    if differences and spec.compare is _exports:
        # Show actual registered input, never a guessed field or a proposed patch.
        key = next(iter(differences))
        current, desired = spec.modes[key]
        result['sample_input'] = {'mode': key, 'current': list(current), 'desired': list(desired)}
    return result


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError('Duplicate public field')
    return dict(items)


def summarize(spec, output, success):
    """Only complete, unique, bounded public captures can give feedback."""
    lines = [line[len(PREFIX):] for line in output.splitlines() if line.startswith(PREFIX)]
    if success and len(lines) == 1 and len(lines[0].encode()) <= 4096:
        try:
            result = evaluate(spec, json.loads(lines[0], object_pairs_hook=_unique))
            if len(json.dumps(json.dumps(result)).encode()) <= MAX_WIRE:
                return result
        except (ValueError, RecursionError):
            pass
    return {'status': 'UNOBSERVED', 'reason': 'NO_COMPLETE_FIELD_OBSERVATION'}


def verified_spec(workspace, manifest, inputs):
    spec = catalog().get(workspace['case_id'])
    env = inputs / 'environment.json'
    if (spec is None or workspace['source_sha256'] != spec.source
            or manifest != spec.manifest or workspace['private_materials_loaded'] is not False
            or env.is_symlink() or file_sha(env) != spec.environment):
        raise ValueError('Unregistered public field input')
    return spec


START = '\nCE_OBSERVATION_AFTER_BUILD\n'
END = '\nCE_OBSERVATION_EXIT='


def augment(spec, driver, source, mounts, config, command):
    """Install one read-only Go overlay, only in the disposable public runtime."""
    if (len(config.get('scenarios', ())) != 1 or config['scenarios'][0]['name'] != spec.scenario
            or command != ['sh', '/work/.contractedge-deps/setup/build.sh']
            or config['scenarios'][0]['argv'] != command
            or config.get('timeout_seconds') != 1200
            or any(x.get('writable') for x in config['public_mounts'])
            or any(t == MOUNT for _, t in mounts)):
        raise ValueError('Unregistered field observation command')
    package = source / spec.package
    dest = package / VIRTUAL
    if package.resolve() != package or not package.is_dir() or dest.exists() or dest.is_symlink():
        raise ValueError('Unsafe public overlay target')
    driver.mkdir(mode=0o700)
    prefix = f'/work/{spec.package}/'
    # Do not load unrelated project test initializers, TestMain or their dependencies.
    # This overlay is used only after the unchanged public production build.
    overlay = {prefix + test.name: '' for test in sorted(package.glob('*_test.go'))}
    overlay[prefix + VIRTUAL] = MOUNT + '/capture.go'
    (driver / 'overlay.json').write_text(json.dumps({'Replace': overlay}))
    (driver / 'capture.go').write_text(spec.program)
    for path in driver.iterdir():
        path.chmod(0o444)
    driver.chmod(0o755)
    mounts.append((driver, MOUNT))
    # All executable arguments are controller constants. Keep the original command,
    # same wall deadline, process isolation, Go cache and locked module file.
    probe = ['go', 'test', '-p=2', '-vet=off', '-buildvcs=false',
             '-mod=readonly', '-modfile=/tmp/candidate.go.mod', '-overlay=' + MOUNT + '/overlay.json',
             '-count=1', '-timeout=30s', '-run=^TestContractEdgePublicFields$', '-v', './' + spec.package]
    body = ('"$@" || exit $?\n'
            'printf "\\nCE_OBSERVATION_AFTER_BUILD\\n"\n'
            'export GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOMAXPROCS=2 '
            'GOMODCACHE=/work/.contractedge-deps/gomod CGO_ENABLED=0\n'
            'rc=0\n'
            'timeout -k 3s 120s ' + ' '.join(probe) + ' 2>&1 || rc=$?\n'
            'printf "\\nCE_OBSERVATION_EXIT=%d\\n" "$rc"\n')
    return ['sh', '-eu', '-c', body, 'observe-public-fields', *command]


def split_output(spec, text, success):
    """Untrusted test diagnostics stay out of the public compiler stream."""
    raw, sep, payload = text.partition(START)
    body, tail, code = payload.rpartition(END)
    normal = (success and bool(sep and tail) and START not in payload and END not in body and code == '0\n')
    return raw, {'version': VERSION, 'case': spec.case, 'scope': spec.scope,
                 'program_sha256': spec.digest, 'stream_sha256': sha256(text.encode()).hexdigest(),
                 'capture_started': bool(sep), 'capture_finished': normal, 'hidden_semantic_evaluation': 'NOT_RUN',
                 **summarize(spec, body, normal)}


def collect(spec, directory, execution):
    """Write the raw witness outside the method container. Preserve the original build status."""
    text = execution.stdout
    (directory / 'public-fields.stream').write_text(text)
    success = not (execution.returncode or execution.timed_out or execution.output_limited)
    return split_output(spec, text, success)


def project(spec, directory, result, snapshot):
    """Recompute the small observation before exposing it on a matching paused snapshot."""
    root = directory / 'raw'
    record = root / 'public_execution.json'
    stream = root / 'public-fields.stream'
    compiler = root / (spec.scenario + '.stdout')
    if (directory.is_symlink() or root.is_symlink() or any(f.is_symlink() or not f.is_file() for f in (record, stream, compiler))
            or result['case_id'] != spec.case or result['snapshot_id'] != snapshot
            or result['status'] != 'EXECUTION_PASS' or result['process_status'] != 'EXECUTION_PASS'
            or result['launcher']['returncode'] != 0 or result['launcher']['timed_out'] is not False
            or result['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
            or result['hidden_semantic_evaluation'] != 'NOT_RUN'
            or result['source_unchanged_by_public_build'] is not True):
        raise ValueError('Public field observation missing or not closed')
    data = json.loads(record.read_bytes(), object_pairs_hook=_unique)
    build, proof = split_output(spec, stream.read_bytes().decode(), True)
    row, = data['scenarios']
    if (data['case_id'] != spec.case or data['status'] != 'EXECUTION_PASS'
            or data['private_materials_loaded'] is not False or data['hidden_semantic_evaluation'] != 'NOT_RUN'
            or row['scenario'] != spec.scenario or type(row['exit_code']) is not int or row['exit_code'] != 0
            or row['timed_out'] is not False or row['output_limited'] is not False
            or compiler.read_bytes() != build.encode()
            or json.dumps(data['public_fields'], sort_keys=True) != json.dumps(proof, sort_keys=True)):
        raise ValueError('Public field observation does not match the registered build')
    return {**proof, 'snapshot_id': snapshot}


def admission(path, attempts, calls, space, remaining):
    """No extra deadline, reservation or model call. Keep a full public slot and a follow-up."""
    import os
    import shutil

    if attempts >= ATTEMPT_LIMIT:
        return 'FIELD_LIMIT'
    if calls < 2 or space < 16000:
        return 'INSUFFICIENT_FOLLOW_UP'
    if remaining < 1320:
        return 'ACTION_TIME'
    if shutil.disk_usage(path).free < 3 * 1024**3 or os.statvfs(path).f_favail < 60000:
        return 'DISK_RESERVE'
    return 'ADMITTED'


def compilation_failed_before_probe(spec, directory, receipt):
    """Count an ambiguous launch against the limit. A confirmed early compiler exit is free."""
    raw = directory / 'raw'
    stream = raw / 'public-fields.stream'
    compiler = raw / (spec.scenario + '.stdout')
    if (directory.is_symlink() or raw.is_symlink()
            or any(p.is_symlink() or not p.is_file() for p in (stream, compiler))
            or receipt['case_id'] != spec.case or receipt['status'] != 'EXECUTION_FAILED'
            or receipt.get('hidden_semantic_evaluation') != 'NOT_RUN'):
        return False
    scenario, = receipt['scenarios']
    text = stream.read_bytes()
    _, proof = split_output(spec, text.decode(), False)
    return (scenario['scenario'] == spec.scenario and type(scenario['exit_code']) is int
            and scenario['exit_code'] != 0 and not scenario['timed_out'] and not scenario['output_limited']
            and not proof['capture_started'] and text == compiler.read_bytes()
            and json.dumps(proof, sort_keys=True) == json.dumps(receipt.get('public_fields'), sort_keys=True))
