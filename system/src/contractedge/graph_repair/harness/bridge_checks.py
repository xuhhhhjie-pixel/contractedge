"""Candidate-bound assertions over one already-published observation bridge."""
import hashlib
import json
from pathlib import Path
import tarfile

from contractedge.dataset.benchmark import checked_public_file, confined, file_sha
from contractedge.experiments import m4_yaml
from contractedge.graph_repair.harness import public_basis_binding
from contractedge.graph_repair.harness.common_checks import checked_asset, source_tree_sha
from contractedge.graph_repair.state import append_jsonl, write_json
from contractedge.source.snapshot import compute_snapshot

KIND = 'registered-public-bridge-v1'
MODE = 'public-bridge-pair'
CASE = 'R3-KUSTOMIZE-6237'
CHECK_ID = 'kustomize-6237-secret-merge-v1'
ARMS = frozenset({'CONTROL', 'TREATMENT'})
CONFIG = Path(__file__).resolve().parents[4] / 'configs/live-research-6237'
CHECK = CONFIG / 'secret-merge-v1.json'
PACKET = CONFIG / 'public-m1.json'
BASIS = CONFIG.parent / 'kustomize-6237-public-basis-ranges-v1.json'
SCHEMA = 'contractedge.public-bridge-check.v1'
MATRIX_SCHEMA = 'contractedge.production_generation_observation.v1'
MODES = {'control', 'control_configmap', 'trigger', 'override'}


def basis_reference(filename):
    return {'policy': public_basis_binding.POLICY, 'file': filename, 'sha256': file_sha(BASIS)}


def pair_identity(policy=None):
    identity = {'policy': KIND, 'case_id': CASE, 'check_id': CHECK_ID, 'check_sha256': file_sha(CHECK),
            'packet_sha256': file_sha(PACKET), 'implementation_sha256': file_sha(Path(__file__)),
            'yaml_reader_sha256': file_sha(Path(m4_yaml.__file__))}
    if policy == public_basis_binding.POLICY:
        identity['basis_binding'] = {**basis_reference(BASIS.name),
                                     'implementation_sha256': file_sha(Path(public_basis_binding.__file__))}
    elif policy is not None:
        raise ValueError('Unknown public bridge basis policy')
    return identity


def pair_policy(identity):
    if not isinstance(identity, dict) or not isinstance(identity.get('basis_binding', {}), dict):
        raise ValueError('The public bridge pair identity is malformed')
    binding = identity.get('basis_binding', {})
    policy = binding.get('policy')
    if identity != pair_identity(policy):
        raise ValueError('The public bridge pair identity is not registered')
    return policy


def profile_policy(profile):
    binding = profile['research']['m4'].get('basis_binding')
    return binding.get('policy') if isinstance(binding, dict) else None


def arm_identity(arm, policy=None):
    if arm not in ARMS:
        raise ValueError('Unknown public bridge arm')
    return (policy or KIND) if arm == 'TREATMENT' else None


def verify_profile(profile, arm, policy=None):
    check = profile['research']['m4']
    expected = ({'kind': 'unregistered'} if arm_identity(arm) is None else
                {'kind': KIND, 'id': CHECK_ID, 'file': check.get('file'), 'sha256': file_sha(CHECK)})
    if arm == 'TREATMENT' and policy is not None:
        if policy != public_basis_binding.POLICY:
            raise ValueError('Unknown public bridge basis policy')
        expected['basis_binding'] = basis_reference(BASIS.name)
    if profile['case']['id'] != CASE or check != expected or (arm == 'TREATMENT' and not check['file']):
        raise ValueError('The public bridge profile does not match the registered arm')


def verify_paid_freeze(profile, profile_path, out, freeze_path, authorization):
    arm = profile['fusion_pair']['arm']
    frozen = json.loads(freeze_path.read_bytes())
    policy = pair_policy(frozen.get('public_bridge', {}))
    verify_profile(profile, arm, policy)
    slot = frozen.get('slots', {}).get(f'{CASE}.{arm}', {}).get('slot', {})
    digest = authorization.get('comparison_freeze_sha256')
    files = authorization['files']
    if (frozen['mode'] != MODE or frozen.get('qualification_only', False) is not False
            or files.get(str(freeze_path)) != digest or file_sha(freeze_path) != digest
            or slot.get('profile') != str(profile_path.resolve()) or slot.get('live_out') != str(out)
            or slot.get('arm') != arm or slot.get('bridge_pair') != arm_identity(arm, policy)
            or slot.get('bridge_basis_policy') != policy):
        raise ValueError('The public bridge authorization lacks its frozen arm, policy or output')
    if arm_identity(arm):
        spec = profile['research']['m4']
        contract = confined(profile_path.resolve().parent, spec['file'])
        if files.get(str(contract)) != spec['sha256'] or file_sha(contract) != spec['sha256']:
            raise ValueError('The public bridge authorization lacks its registered check')
        if policy is not None:
            basis = confined(profile_path.resolve().parent, spec['basis_binding']['file'])
            if files.get(str(basis)) != spec['basis_binding']['sha256'] or file_sha(basis) != spec['basis_binding']['sha256']:
                raise ValueError('The public bridge authorization lacks its registered basis binding')

def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate bridge JSON key')
    return obj


def validate_check(check, spec, binding, fixture_members):
    if (set(check) != {'schema', 'id', 'kind', 'binding', 'members', 'behavior', 'condition',
                       'observation', 'basis', 'unsupported', 'checks'}
            or check['schema'] != SCHEMA or check['id'] != spec['id'] or check['kind'] != 'target'
            or check['binding'] != binding or check['members'] != fixture_members):
        raise ValueError('The registered public bridge check or fixture identity differs')
    checks = check['checks']
    if not isinstance(checks, list) or not 1 <= len(checks) <= 8:
        raise ValueError('Expected one to eight bridge assertions')
    seen = set()
    for row in checks:
        if set(row) != {'scenario', 'assertion'} or row['scenario'] not in {'trigger', 'override'}:
            raise ValueError('Expected a registered Secret trigger or override assertion')
        assertion = row['assertion']
        if assertion['op'] != m4_yaml.SECRET_OP:
            raise ValueError('This registration uses typed Secret value assertions')
        m4_yaml.validate_assertion(assertion)
        key = json.dumps([row['scenario'], assertion['selector'], assertion['path']], sort_keys=True)
        if key in seen:
            raise ValueError('Duplicate bridge assertion')
        seen.add(key)


def load_registration(profile, spec, case, shared, directory, manifest, requirement, environment):
    check = checked_asset(profile.resolve().parent, spec)
    if 'basis_binding' in spec:
        basis = spec['basis_binding']
        if basis != basis_reference(BASIS.name):
            raise ValueError('The public bridge profile has an unregistered basis binding')
        checked_asset(profile.resolve().parent, basis)
    archives = {filename: checked_public_file(directory, manifest, filename)
                for filename in ('behavior-bridge-v2.tar.gz', 'gomod-v2.tar.gz')}
    binding = {'case_id': case['id'], 'task_manifest_sha256': case['task_manifest_sha256'],
               'broken_archive_sha256': case['source_sha256'], 'requirement_sha256': hashlib.sha256(requirement).hexdigest(),
               'environment_sha256': shared['environment_sha256'], 'scenario': shared['scenario'],
               'bridge_sha256': file_sha(archives['behavior-bridge-v2.tar.gz']),
               'modules_sha256': file_sha(archives['gomod-v2.tar.gz'])}
    if (shared['scenario'] != 'production-manifest-matrix'
            or environment['scenarios'][0]['argv'] != ['sh', '/work/.contractedge-deps/bridge/run.sh']
            or type(environment.get('max_observation_bytes')) is not int
            or not 0 < environment['max_observation_bytes'] <= 1024**2):
        raise ValueError('Unexpected matrix executable or observation bound')
    members = {}
    with tarfile.open(archives['behavior-bridge-v2.tar.gz'], 'r:gz') as archive:
        for member in archive:
            if member.isdir():
                continue
            prefix, sep, relative = member.name.partition('/')
            if (not member.isfile() or not sep or prefix != 'behavior-bridge-v2'
                    or relative not in check['members'] or relative in members or member.size > 64 * 1024):
                raise ValueError('Unexpected bridge member')
            with archive.extractfile(member) as stream:
                members[relative] = hashlib.sha256(stream.read()).hexdigest()
    validate_check(check, spec, binding, members)
    from contractedge.experiments import m1
    documents = {'task': {'text': requirement.decode('utf-8'), 'first_line': 1}}
    if not check['basis'] or not all(m1._quoted(citation, documents) for citation in check['basis']):
        raise ValueError('A bridge check must be grounded in located public task text')
    return check


def evaluate_matrix(check, raw):
    if raw is None:
        return {'status': 'UNOBSERVED', 'artifact_status': 'ARTIFACT_NOT_GENERATED'}
    try:
        matrix = json.loads(raw, object_pairs_hook=unique_object)
        scenarios = matrix['observations']
        if (matrix['schema'] != MATRIX_SCHEMA or matrix['case_id'] != check['binding']['case_id']
                or type(scenarios) is not dict or set(scenarios) != MODES
                or any(type(row) is not dict or set(row) != {'manifest', 'error'}
                       or any(type(value) is not str for value in row.values()) for row in scenarios.values())):
            raise ValueError('Unexpected bridge matrix schema, case or scenario set')
    except (ValueError, KeyError, TypeError, RecursionError):
        return {'status': 'CHECK_ARTIFACT_INVALID', 'artifact_status': 'INVALID_BRIDGE_MATRIX'}
    details = []
    parsed = {}
    for index, row in enumerate(check['checks']):
        scenario, assertion = row['scenario'], row['assertion']
        output = scenarios[scenario]
        if scenario not in parsed:
            manifest = output['manifest']
            try:
                artifact = (('SCENARIO_RENDER_ERROR', None) if output['error'] else
                            m4_yaml.artifact_yaml(manifest.encode('utf-8')) if manifest.strip() else
                            ('ARTIFACT_NOT_GENERATED', None))
            except (UnicodeEncodeError, RecursionError):
                artifact = ('YAML_PARSE_ERROR', None)
            if artifact[0] == 'PARSED' and any(
                    doc is not None and (not isinstance(doc, dict) or not isinstance(doc.get('apiVersion'), str)
                                         or not isinstance(doc.get('kind'), str) or doc['kind'] == 'List')
                    for doc in artifact[1]):
                artifact = ('INVALID_MANIFEST_OBJECT', None)
            parsed[scenario] = artifact
        detail = m4_yaml.evaluate_assertion(assertion, parsed[scenario], public_fixture=True)
        # Parser errors can include long input lines. Raw output is retained.
        detail.pop('error', None)
        details.append({'index': index, 'scenario': scenario, **assertion, **detail,
                        'expected': assertion['value']})
    states = {row['state'] for row in details}
    codes = {row['code'] for row in details}
    if 'SCENARIO_RENDER_ERROR' in codes:
        status = 'CHECK_RUNTIME_ERROR'
    elif any(row['state'] == 'UNOBSERVED' and row['code'] != 'ARTIFACT_NOT_GENERATED' for row in details):
        status = 'CHECK_ARTIFACT_INVALID'
    elif 'FAIL' in states:
        status = 'OBSERVED_ASSERTION_FAIL'
    elif 'UNOBSERVED' in states:
        status = 'UNOBSERVED'
    else:
        status = 'OBSERVED_ASSERTION_PASS'
    return {'status': status, 'assertion_observations': details}


def interpret_execution(check, raw_execution, payload, launcher):
    scenario = check['binding']['scenario']
    if launcher['timed_out']:
        return {'status': 'CHECK_TIMEOUT'}
    if (type(raw_execution) is not dict or raw_execution.get('case_id') != check['binding']['case_id']
            or raw_execution.get('private_materials_loaded') is not False
            or raw_execution.get('hidden_semantic_evaluation') != 'NOT_RUN'):
        return {'status': 'INFRA_BRIDGE_RECEIPT'}
    rows = raw_execution.get('scenarios')
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or rows[0].get('scenario') != scenario
            or type(rows[0].get('exit_code')) is not int
            or type(rows[0].get('timed_out')) is not bool
            or type(rows[0].get('output_limited')) is not bool):
        return {'status': 'INFRA_BRIDGE_RECEIPT'}
    row = rows[0]
    info = {'production_exit': row['exit_code'], 'launcher_exit': launcher['returncode']}
    if row['timed_out']:
        return {**info, 'status': 'CHECK_TIMEOUT'}
    if row['output_limited']:
        return {**info, 'status': 'CHECK_OUTPUT_LIMIT'}
    if row['exit_code']:
        return {**info, 'status': 'CHECK_BUILD_FAILED' if row['exit_code'] == 83 else 'CHECK_EXECUTION_FAILED'}
    if launcher['returncode'] or raw_execution.get('status') != 'EXECUTION_PASS':
        return {**info, 'status': 'INFRA_BRIDGE_RECEIPT'}
    return {**info, **evaluate_matrix(check, payload)}


class BridgeChecks:
    """Run the existing public launcher on the paused current candidate."""

    def __init__(self, *, source, out, handoff, runner, workspace, check, digest, tools_sha, limit):
        self.source, self.handoff = source, handoff
        self.runner, self.workspace, self.check, self.limit = runner, workspace, check, limit
        self.previous_source = source_tree_sha(source)
        self.out = out / 'candidate-checks'
        self.out.mkdir()
        self.cache = {}
        self.identity = {
            'binding': check['binding'], 'check_id': check['id'], 'check_sha256': digest,
            'public_tools_sha256': tools_sha, 'public_runner_sha256': file_sha(Path(__file__)),
            'yaml_reader_sha256': file_sha(Path(m4_yaml.__file__)), 'output_limit_bytes': limit,
        }
        write_json(self.out / 'registration.json', {**self.identity, 'initial_source_sha256': self.previous_source})

    def task(self, requirement, *, disclose_check=False):
        text = (requirement + '\n\nMechanically verified B-prime (pending means uncertainty):\n'
                + json.dumps(self.handoff, ensure_ascii=False))
        if disclose_check:
            text += ('\n\nRegistered public Secret merge check. Runs on changed candidates. '
                     'Only the registered local rendered fixture assertions are observed.\n'
                     + json.dumps({k: self.check[k] for k in ('id', 'behavior', 'condition', 'observation',
                                                             'basis', 'unsupported')}, ensure_ascii=False))
        return text

    def observe(self, sequence, deadline):
        from contractedge.graph_repair.harness.common_runtime import remaining

        source = source_tree_sha(self.source)
        event = {'action': sequence, 'source_sha256': source}
        journal = self.out / 'actions.jsonl'
        if source == self.previous_source:
            append_jsonl(journal, {**event, 'status': 'UNCHANGED'})
            return None, True
        snapshot = compute_snapshot(self.source).snapshot_id
        binding = {**self.identity, 'candidate_sha256': source, 'snapshot_id': snapshot}
        key = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
        if key in self.cache:
            folder, result = self.cache[key]
            state, closed = 'REUSED_IDENTICAL', True
        else:
            state = 'EXECUTED'
            folder = self.out / f'{sequence}-{key}'
            folder.mkdir(mode=0o700)
            write_json(folder / 'identity.json', binding)
            output = folder / 'execution'
            self.runner.timeout_seconds = remaining(deadline)
            observed = self.runner.observe(self.workspace, output)
            closed = observed['runtime_cleanup']['status'] == 'OWNED_CONTAINERS_CLOSED'
            raw_dir = output / 'raw'
            stream = raw_dir / f"{self.check['binding']['scenario']}.stdout"
            payload = None
            too_large = stream.is_file() and stream.stat().st_size > self.limit
            if stream.is_file() and not stream.is_symlink() and not too_large:
                payload = stream.read_bytes()
            try:
                receipt = json.loads((raw_dir / 'public_execution.json').read_bytes(), object_pairs_hook=unique_object)
            except (OSError, ValueError):
                receipt = None
            if (not closed or observed['snapshot_id'] != snapshot
                    or observed['case_id'] != self.check['binding']['case_id']
                    or source_tree_sha(self.source) != source):
                result = {'status': 'INFRA_BRIDGE_IDENTITY_OR_CLOSURE'}
                closed = False
            elif too_large:
                result = {'status': 'CHECK_OUTPUT_LIMIT'}
            else:
                result = interpret_execution(self.check, receipt, payload, observed['launcher'])
            result.update(source_sha256=source, snapshot_id=snapshot,
                          raw_observation_sha256=file_sha(output / 'observation.json'),
                          bridge_payload_sha256=hashlib.sha256(payload).hexdigest() if payload is not None else None)
            write_json(folder / 'result.json', result)
            if closed and result['status'] in {'OBSERVED_ASSERTION_PASS', 'OBSERVED_ASSERTION_FAIL'}:
                if all(row['state'] != 'UNOBSERVED' for row in result['assertion_observations']):
                    self.cache[key] = (folder, result)
        self.previous_source = source
        append_jsonl(journal, {**event, 'status': state, 'key': key, 'receipt': folder.name,
                              'closure_confirmed': closed, 'observation': result})
        detail = {k: self.check[k] for k in ('behavior', 'condition', 'basis', 'unsupported')}
        return json.dumps({**detail, 'check_id': self.check['id'], 'result': result}, ensure_ascii=False), closed
