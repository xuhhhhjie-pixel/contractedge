"""Opt-in, action-bound reuse of a sealed public Krusty check and M1 handoff."""
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import shutil

from contractedge.dataset.benchmark import confined, file_sha
from contractedge.execution.public import cleanup_owned_containers
from contractedge.experiments import krusty_runtime as runtime
from contractedge.graph_repair.state import append_jsonl, write_json
from contractedge.source.snapshot import compute_snapshot


# DefaultAgent retains its normal tool output projection. This separately keeps
# the structured check even when the original shell output exceeds its renderer.
OBSERVATION_TEMPLATE = """
{% if output.system_observation is defined %}
<public_candidate_check>
{{ output.system_observation }}
</public_candidate_check>
{% endif %}
"""


def checked_asset(base, entry):
    path = confined(base, entry['file'])
    if file_sha(path) != entry['sha256']:
        raise ValueError('Offline asset digest differs: ' + entry['file'])
    return json.loads(path.read_text())


def source_tree_sha(root):
    return runtime.tree_sha(root, exclude_root={'.git'})


class CandidateChecks:
    """Check revisions during the existing Live tool boundary, with no model call."""

    def __init__(self, profile_path, spec, *, source, modules, helm, out, handoff=None):
        expected = ('native-shell', 'offline-b-prime') if handoff is None else ('literal-c', 'live-b-prime')
        if (spec['editing'], spec['m1']['kind']) != expected:
            raise ValueError('The research profile requires native Live edits and an offline B-prime handoff')
        if modules is None or helm is None:
            raise ValueError('A pinned --check-modules directory and --check-helm executable are required')
        base = profile_path.resolve().parent
        self.source = source
        self.handoff_is_offline = handoff is None
        self.handoff = checked_asset(base, spec['m1']) if handoff is None else handoff
        if set(self.handoff) != {'clear_requirements', 'pending_requirements', 'unresolved_questions'}:
            raise ValueError('Invalid B-prime handoff')
        check_spec = spec['m4']
        if check_spec['kind'] != 'offline-krusty':
            raise ValueError('Unsupported candidate check route')
        self.check = checked_asset(base, check_spec)
        runtime.check_assertions(self.check['checks'])
        if self.check['invocation'] != 'trigger':
            raise ValueError('The research profile registers only the trigger invocation')
        fixture = confined(base, check_spec['fixture_root'], directory=True)
        if any(p.is_symlink() for p in fixture.rglob('*')):
            raise ValueError('Public fixture must not contain symlinks')
        if {p.relative_to(fixture).as_posix(): file_sha(p) for p in fixture.rglob('*') if p.is_file()
                } != check_spec['fixture_files']:
            raise ValueError('Public fixture file set or identity changed')
        self.route = {'fixture_root': str(fixture), 'fixture_tree_sha256': runtime.tree_sha(fixture),
                      'invocations': {'trigger': 'trigger'}, 'image': check_spec['image'],
                      'helm': {'path': str(helm.resolve(strict=True)), 'sha256': check_spec['helm_sha256']},
                      'modules': str(modules.resolve(strict=True)), 'build_seconds': check_spec['build_seconds'],
                      'run_seconds': check_spec['run_seconds']}
        self.modules_sha = check_spec['modules_sha256']
        self.check_id = check_spec['id']
        self.verify_inputs()
        runtime.docker_ready(self.route['image'])
        self.runtime_identity = {
            'route': self.route, 'dependency_sha256': self.modules_sha,
            'adapter_sha256': hashlib.sha256(files(runtime.__package__).joinpath('krusty_runner.go').read_bytes()).hexdigest(),
            'runtime_sha256': file_sha(Path(runtime.__file__)),
            'yaml_reader_sha256': file_sha(Path(runtime.m4_yaml.__file__)), 'check_sha256': check_spec['sha256'],
        }
        self.out = out / 'candidate-checks'
        self.out.mkdir()
        self.previous_source = source_tree_sha(source)
        self.cache = {}
        write_json(self.out / 'registration.json', {**self.runtime_identity, 'check_id': self.check_id,
            'm1_mode': 'OFFLINE_PREGENERATED_B_PRIME' if handoff is None else 'LIVE_B_PRIME',
            'm1_sha256': spec['m1']['sha256'],
            'm4_mode': 'OFFLINE_PREGENERATED_CHECK', 'initial_source_sha256': self.previous_source})

    def verify_inputs(self):
        runtime.krusty_invocation(self.route, 'trigger')
        if runtime.tree_sha(Path(self.route['modules'])) != self.modules_sha:
            raise ValueError('Pinned dependency tree identity changed')

    def task(self, requirement, *, disclose_check=False):
        label = 'Offline' if self.handoff_is_offline else 'Verified'
        task = (requirement + f'\n\n{label} B-prime requirements from the registered public task. '
                'Pending requirements are uncertainties.\n' + json.dumps(self.handoff, ensure_ascii=False))
        if disclose_check:
            public = {name: self.check[name] for name in ('behavior','condition','observation','basis')}
            task += ('\n\nRegistered public Krusty/Helm check. Runs after source changes. '
                     'This check covers the local rendered artifact. No independent preservation check '
                     'or live-cluster behavior is observed.\n' + json.dumps(public, ensure_ascii=False))
        return task

    def observe(self, sequence, deadline):
        """Caller keeps the candidate writer paused through this action boundary."""
        source_sha = source_tree_sha(self.source)
        event = {'action': sequence, 'source_sha256': source_sha}
        events = self.out / 'actions.jsonl'
        if source_sha == self.previous_source:
            append_jsonl(events, {**event, 'status': 'UNCHANGED'})
            return None, True
        self.verify_inputs()
        key_fields = {'candidate_sha256': source_sha, **self.runtime_identity}
        key = hashlib.sha256(json.dumps(key_fields, sort_keys=True).encode()).hexdigest()
        if key in self.cache:
            result, folder = self.cache[key]
            action = 'REUSED_IDENTICAL'
            closed = True
        else:
            folder = self.out / f'{sequence}-{key}'
            folder.mkdir(mode=0o700)
            snapshot = folder / 'source'
            shutil.copytree(self.source, snapshot, symlinks=True, ignore=lambda path, _:
                            {'.git'} if Path(path) == self.source else set())
            write_json(folder / 'identity.json', {**key_fields, 'check_id': self.check_id})
            execution = folder / 'execution'
            try:
                result = runtime.execute_candidate(snapshot, source_sha, self.route, self.check, execution, deadline)
                receipts = [result[k] for k in ('build', 'run') if k in result]
                closed = all(r['closure']['status'] == 'OWNED_CONTAINERS_CLOSED' for r in receipts)
                if not result['status'].startswith('INFRA') and result['status'] not in {'BUILD_TIMEOUT','CHECK_TIMEOUT'}:
                    self.cache[key] = (result, folder)
            except (OSError, TimeoutError, ValueError) as exc:
                cleanup = cleanup_owned_containers([folder])
                closed = cleanup['status'] == 'OWNED_CONTAINERS_CLOSED'
                result = {'status': 'INFRA_CHECK_EXECUTION', 'error_type': type(exc).__name__,
                          'source_sha256': source_sha, 'closure': cleanup}
                write_json(folder / 'execution_error.json', result)
            action = 'EXECUTED'
        self.previous_source = source_sha
        projected = {k: result[k] for k in ('source_sha256', 'status', 'assertion_observations',
                                            'production_exit', 'production_status', 'yaml_status') if k in result}
        if result['status'] == 'CHECK_BUILD_FAILED':
            projected['compiler_stderr'] = (folder / 'execution/build.stderr').read_text(errors='replace')
        detail = {'check_id': self.check_id, **{k: self.check[k] for k in ('behavior','condition','basis')},
                  'result': projected}
        append_jsonl(events, {**event, 'status': action, 'key': key, 'receipt': str(folder.relative_to(self.out)), 'observation': projected, 'closure_confirmed': closed})
        return json.dumps(detail, ensure_ascii=False), closed


class PublishedBuildChecks:
    """Report an existing build-scenario result on a paused candidate."""

    def __init__(self, *, source, workspace, out, runner, environment, environment_sha256, scenario, bind_receipts=False):
        self.source = source
        self.workspace = workspace
        self.runner = runner
        self.environment = environment
        self.environment_sha256 = environment_sha256
        self.scenario = scenario
        self.bind_receipts = bind_receipts
        self.fields = None
        self.field_attempts = 0
        self.out = out / 'candidate-checks'
        self.out.mkdir()
        (self.out / 'actions.jsonl').touch(exist_ok=False)
        self.initial_source = self.previous_source = source_tree_sha(source)
        write_json(self.out / 'registration.json', {
            'kind': 'published-build', 'initial_source_sha256': self.previous_source,
            'environment_sha256': environment_sha256, 'scenario': scenario,
        })

    def task(self, requirement, policy):
        allowed = ', '.join(f'`{path}`' for path in policy['allowed_paths'])
        forbidden = ', '.join(f'`{path}`' for path in policy['forbidden_paths']) or '(none listed)'
        text = (f'{requirement}\n\n'
                f'The automatic check after candidate changes and the standalone `ce-public` command both run '
                f'only the registered production package build (`{self.scenario}`). '
                'A successful build confirms compilation only. '
                'No self-authored Go test execution entry is registered for this route. '
                'Independent behavioral scoring is performed separately by the controller after verified sealing '
                'when authorized. It is unavailable as a model tool.\n\n'
                f'Allowed implementation paths: {allowed}.\n'
                f'Forbidden paths: {forbidden}.\n'
                'Do not create or modify files in forbidden paths, including test files.')
        if getattr(self, 'fields', None):
            text = text.replace(
                f'only the registered production package build (`{self.scenario}`). '
                'A successful build confirms compilation only.',
                f'the registered production package build (`{self.scenario}`). '
                'Up to two changed candidates may additionally be observed after compilation. '
                f'{self.fields.scope}. Standalone ce-public still checks compilation only.')
        if getattr(getattr(self, 'runner', None), 'kubebuilder_product', False):
            text = text.replace(
                f'only the registered production package build (`{self.scenario}`). '
                'A successful build confirms compilation only.',
                f'the registered production package build (`{self.scenario}`), then generate one Helm chart '
                'and render it with networkPolicy.enable=false and true. The observations cover the '
                'published chart conditions.')
        return text

    def observe(self, sequence, deadline):
        from contractedge.graph_repair.harness.common_runtime import remaining

        source_sha = source_tree_sha(self.source)
        event = {'action': sequence, 'source_sha256': source_sha}
        events = self.out / 'actions.jsonl'
        if source_sha == self.previous_source:
            append_jsonl(events, {**event, 'status': 'UNCHANGED'})
            return None, True
        if file_sha(self.environment) != self.environment_sha256:
            raise ValueError('Published build environment identity changed')
        if shutil.disk_usage(self.out).free < 2 * 1024**3:
            raise ValueError('Insufficient disk headroom for a candidate build')
        snapshot = compute_snapshot(self.source).snapshot_id
        output = self.out / str(sequence)
        self.runner.timeout_seconds = remaining(deadline)
        active = None
        if getattr(self, 'fields', None):
            from contractedge.execution import field_observation
            reason = field_observation.admission(self.out, self.field_attempts, *self.field_budget())
            # A complete rollback still needs a fresh build, but is not a repair candidate.
            if reason == 'ADMITTED' and source_sha == self.initial_source:
                reason = 'RESTORED_INITIAL_SOURCE'
            event['field_admission'] = reason
            if reason == 'ADMITTED':
                self.field_attempts += 1
                active = self.fields
        kwargs = {'fields': active} if active else {}
        result = self.runner.observe(self.workspace, output, **kwargs)
        self.previous_source = source_sha
        closed = result['runtime_cleanup']['status'] == 'OWNED_CONTAINERS_CLOSED'
        if result['snapshot_id'] != snapshot or source_tree_sha(self.source) != source_sha:
            raise ValueError('Published build receipt does not bind the current candidate')
        raw = output / 'raw/public_execution.json'
        projected = {
            'scope': 'PUBLISHED_BUILD_ONLY', 'source_sha256': source_sha,
            'public_snapshot_id': snapshot, 'environment_sha256': self.environment_sha256,
            'status': result['status'],
            'launcher': {k: result['launcher'][k] for k in ('returncode', 'timed_out')},
            'registered_scenario': self.scenario, 'behavior_assertions': 'NOT_RUN',
        }
        if result['status'] == 'EXECUTION_PASS' and not raw.is_file():
            raise ValueError('Published build success is missing its scenario receipt')
        if raw.is_file():
            receipt = json.loads(raw.read_bytes())
            scenarios = receipt.get('scenarios', [])
            if (receipt.get('private_materials_loaded') is not False
                    or [s['scenario'] for s in scenarios] != [self.scenario]):
                raise ValueError('Unexpected published build receipt')
            scenario = scenarios[0]
            if result['status'] == 'EXECUTION_PASS' and (scenario['exit_code'] != 0
                    or scenario['timed_out'] or scenario['output_limited']):
                raise ValueError('Published build status does not match its scenario receipt')
            projected['scenarios'] = scenarios
            projected['raw_receipt_sha256'] = file_sha(raw)
            stderr = output / 'raw' / (self.scenario + '.stderr')
            if stderr.is_file() and projected['status'] != 'EXECUTION_PASS':
                with stderr.open('rb') as stream:
                    excerpt = stream.read(4001)
                projected['stderr_excerpt'] = excerpt[:4000].decode(errors='replace')
                projected['stderr_truncated'] = len(excerpt) > 4000
        if active and closed and result['status'] == 'EXECUTION_PASS':
            proof = field_observation.project(active, output, result, snapshot)
            projected.update(scope='PUBLISHED_BUILD_AND_FIELDS', public_fields=proof,
                             behavior_assertions='PUBLIC_FIELDS_ONLY' if proof['status'] != 'UNOBSERVED' else 'NOT_RUN')
        elif (active and closed and result['status'] == 'EXECUTION_FAILED' and raw.is_file()
              and field_observation.compilation_failed_before_probe(active, output, receipt)):
            self.field_attempts -= 1
            event['field_admission'] = 'BUILD_FAILED_BEFORE_PROBE'
        elif getattr(self, 'fields', None) and not active:
            projected['public_fields_skipped'] = reason
        if getattr(self, 'fields', None):
            # Use the reconciled counter, including builds that failed before the probe.
            left = field_observation.ATTEMPT_LIMIT - self.field_attempts
            projected['public_field_checks_left'] = left
            if left == 0:
                projected['public_field_notice'] = (
                    'No field checks remain in this run. Edits, waiting and ce-public cannot restore them.')
            elif reason == 'RESTORED_INITIAL_SOURCE':
                projected['public_field_notice'] = 'Restored the initial source. This build used no field check.'
        if getattr(self.runner, 'kubebuilder_product', False) and closed:
            from contractedge.execution import kubebuilder_product
            if raw.is_file():
                projected['scope'] = 'PUBLISHED_BUILD_AND_PRODUCT'
                projected['product_check'] = kubebuilder_product.project(output, result)
                projected['behavior_assertions'] = 'PUBLIC_PRODUCT_CONDITIONS_ONLY'
            else:
                projected['product_check'] = {'status': 'UNOBSERVED', 'snapshot_id': snapshot}
        if self.bind_receipts:
            event['observation_sha256'] = file_sha(output/'observation.json')
        append_jsonl(events, {**event, 'status': 'EXECUTED', 'receipt': str(sequence),
                              'observation': projected, 'closure_confirmed': closed})
        return json.dumps(projected, ensure_ascii=False), closed
