"""Use the frozen public launcher in disposable runtime copies of candidate code."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import re
from collections import Counter
import yaml

from contractedge.dataset.benchmark import file_sha
from contractedge.execution.process_receipt import process_identity, write_receipt
from contractedge.contracts.failures import make_failure, project_terminal_status
from contractedge.source.snapshot import compute_snapshot


def _terminate_tool(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def run_tool(argv, output: Path, timeout: float) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    timed_out = False
    with (output / 'tool.stdout').open('wb') as stdout, (output / 'tool.stderr').open('wb') as stderr:
        process = subprocess.Popen(argv, stdout=stdout, stderr=stderr, start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            write_receipt(output / 'process-started.json',
                          {'argv':argv, 'timeout_seconds':timeout, 'process':process_identity(process.pid),
                           'controller':process_identity(os.getpid())})
        except OSError:
            _terminate_tool(process)
            raise
        try:
            code = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate_tool(process)
            code = process.returncode
    result = {'argv': argv, 'returncode': code, 'timed_out': timed_out,
              'stdout_sha256': file_sha(output / 'tool.stdout'),
              'stderr_sha256': file_sha(output / 'tool.stderr')}
    write_receipt(output / 'process-collected.json',
                  {**result, 'signal':-code if code < 0 else None})
    return result


def _link_or_copy(source, destination):
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def has_candidate_runtime_failure(report):
    """Current producer facts survive a separate aggregate timeout/cleanup outcome."""
    return bool(report.get('snapshot_id') and any(
        f.get('snapshot_id')==report['snapshot_id'] and f.get('status')=='FAILED' and (
            f.get('operation')=='PRODUCTION_PROCESS_START' and f.get('source_locations')
            or is_registered_readiness_failure(f))
        for f in _candidate_runtime_records(report)))


def _candidate_runtime_records(report):
    records = report.get('candidate_runtime_failures')
    return [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []


def is_registered_readiness_failure(failure):
    """Validate a finite public operation result without asserting code blame."""
    from contractedge.execution.probe_specs import registered_programs
    pid=failure.get('probe_id')
    if pid not in {'alertmanager-reload-v1','alertmanager-reload-v2','alertmanager-reload-v3','alertmanager-reload-v4'}:
        return False
    message='PROBE_ERROR: server readiness: \nexit status 2\n'
    return (failure.get('operation')=='PRODUCTION_PROCESS_READINESS'
        and failure.get('status')=='FAILED'
        and failure.get('producer')=='REGISTERED_PUBLIC_READINESS_WINDOW_V1'
        and failure.get('probe_sha256')==hashlib.sha256(registered_programs()[pid][0].encode()).hexdigest()
        and failure.get('scenario')=='method-'+pid
        and type(failure.get('observation_window_seconds')) is int and failure['observation_window_seconds']==20
        and failure.get('build_passed') is True and failure.get('process_started') is True
        and failure.get('before_scenario_injection') is True and failure.get('source_cause')=='UNKNOWN'
        and failure.get('source_locations')==[] and failure.get('stderr_truncated') is False
        and failure.get('stderr_excerpt')==message
        and failure.get('stderr_sha256')==hashlib.sha256(message.encode()).hexdigest())


def classify_candidate_build_failures(raw_root, snapshot):
    """Recognize finite Go compiler diagnostics against the unchanged source.

    This establishes a source-bound build error, not its semantic cause. Unknown
    tools, dependency errors and incomplete execution remain unclassified.
    """
    raw_root = Path(raw_root)
    execution = raw_root / 'public_execution.json'
    if (raw_root.is_symlink() or execution.is_symlink() or not execution.is_file()
            or execution.stat().st_size > 1024 * 1024):
        return []
    try:
        record = json.loads(execution.read_text())
    except (ValueError, OSError):
        return []
    if (not isinstance(record, dict) or record.get('status') != 'EXECUTION_FAILED'
            or not isinstance(record.get('scenarios'), list)
            or record.get('private_materials_loaded') is not False):
        return []
    root = Path(snapshot.source_root)
    pattern = re.compile(r'^(?:\./)?([^\s:]+\.go):([1-9]\d*):([1-9]\d*): (.+)$')
    messages = re.compile(r'^(?:cannot use\b|undefined:|syntax error:|unknown field\b|'
                          r'not enough arguments\b|too many arguments\b|'
                          r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+ undefined '
                          r'\(type .+ has no field or method [A-Za-z_]\w*\)$|'
                          r'.+ declared and not used$|.+ imported and not used$)')
    failures = []
    for scenario in record.get('scenarios', []):
        if not isinstance(scenario, dict):
            continue
        name = scenario.get('scenario')
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', name)
                or type(scenario.get('exit_code')) is not int or scenario['exit_code'] == 0
                or scenario.get('timed_out') is not False
                or scenario.get('output_limited') is not False):
            continue
        for stream in ['stderr', 'stdout']:
            path = raw_root / (name + '.' + stream)
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                continue
            data = path.read_bytes()
            locations, lines = [], []
            for line in data.decode('utf-8', errors='replace').splitlines():
                match = pattern.fullmatch(line)
                if not match or not messages.match(match[4]):
                    continue
                relative = Path(match[1])
                if relative.is_absolute() or '..' in relative.parts:
                    continue
                relative = relative.as_posix()
                target = root / relative
                if (relative not in snapshot.file_digests or target.is_symlink()
                        or not target.is_file() or target.stat().st_size > 1024 * 1024):
                    continue
                source = target.read_bytes()
                if hashlib.sha256(source).hexdigest() != snapshot.file_digests[relative]:
                    continue
                row, column = int(match[2]), int(match[3])
                source_lines = source.splitlines()
                if row > len(source_lines) or column > len(source_lines[row - 1]) + 1:
                    continue
                locations.append(dict(path=relative, line=row, column=column,
                    file_sha256=snapshot.file_digests[relative]))
                lines.append(line)
                if len(locations) == 8:
                    break
            if locations:
                excerpt = '\n'.join(lines)[:4000]
                failures.append(dict(operation='PRODUCTION_COMPILE', compiler='go', status='FAILED',
                    producer='FROZEN_PUBLIC_GO_COMPILER_DIAGNOSTIC_V1',
                    snapshot_id=snapshot.snapshot_id, scenario=name, source_locations=locations,
                    stderr_excerpt=excerpt, stderr_truncated=len('\n'.join(lines)) > 4000,
                    stderr_sha256=hashlib.sha256(data).hexdigest(),
                    diagnostic_sha256=hashlib.sha256(excerpt.encode()).hexdigest(),
                    locator={'path': 'raw/' + path.name},
                    interpretation='Source-bound compiler diagnostic; no behavioral verdict or proven root cause'))
                if len(failures) == 4:
                    return failures
    return failures


def _candidate_build_records(report):
    records = report.get('candidate_build_failures')
    return [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []


def has_candidate_build_failure(report):
    def valid(failure):
        locations = failure.get('source_locations')
        excerpt = failure.get('stderr_excerpt')
        return (failure.get('snapshot_id') == report.get('snapshot_id')
            and failure.get('operation') == 'PRODUCTION_COMPILE' and failure.get('compiler') == 'go'
            and failure.get('producer') == 'FROZEN_PUBLIC_GO_COMPILER_DIAGNOSTIC_V1'
            and failure.get('status') == 'FAILED' and isinstance(excerpt, str) and bool(excerpt)
            and hashlib.sha256(excerpt.encode()).hexdigest() == failure.get('diagnostic_sha256')
            and bool(re.fullmatch(r'[0-9a-f]{64}', str(failure.get('stderr_sha256', ''))))
            and isinstance(locations, list) and bool(locations) and all(
                isinstance(location, dict) and str(location.get('path', '')).endswith('.go')
                and not Path(location['path']).is_absolute() and '..' not in Path(location['path']).parts
                and all(type(location.get(key)) is int and location[key] > 0 for key in ['line', 'column'])
                and bool(re.fullmatch(r'[0-9a-f]{64}', str(location.get('file_sha256', ''))))
                for location in locations))
    return bool(report.get('snapshot_id')
                and any(valid(failure) for failure in _candidate_build_records(report)))


def has_candidate_execution_failure(report):
    return has_candidate_runtime_failure(report) or has_candidate_build_failure(report)


def public_failure_diagnostics(report):
    """Keep candidate execution failures distinct from adapter failures."""
    runtime=[f for f in _candidate_runtime_records(report) if has_candidate_runtime_failure(
        {**report, 'candidate_runtime_failures': [f]})]
    build=[f for f in _candidate_build_records(report) if has_candidate_build_failure(
        {**report, 'candidate_build_failures': [f]})]
    return [*report.get('observation_adapter_audit',[]),
        *[{'kind':'CANDIDATE_RUNTIME_FAILURE',**f} for f in runtime],
        *[{'kind':'CANDIDATE_BUILD_FAILURE',**f} for f in build],
        *([{'kind':'METHOD_PROBE_ERROR','status':'PROBE_ERROR'}]
            if report.get('method_probe_status')=='PROBE_ERROR' and not runtime and not build else [])]


def cleanup_owned_containers(roots):
    """Remove proven owned containers, then verify the complete daemon inventory.

    A successful rm is not an absence receipt. Unknown inspect results must
    not authorize deletion or a CLOSED result; other proven owned containers
    are still cleaned. Mount ownership remains limited to this invocation's
    disposable roots, including containers which have already stopped.
    """
    owned = [Path(p).resolve() for p in roots]
    errors, attempted, removed = [], [], []

    def inventory():
        result = subprocess.run(['docker', 'ps', '-aq', '--no-trunc'],
                                capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise ValueError('Container inventory unavailable')
        identifiers = result.stdout.split()
        if any(not re.fullmatch(r'[0-9a-f]{64}', cid) for cid in identifiers):
            raise ValueError('Container inventory did not return complete identities')
        return list(dict.fromkeys(identifiers))

    recheck = {}

    def is_owned(cid):
        argv = ['docker', 'inspect', '--format', '{{json .Mounts}}', cid]
        try:
            result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            # At most one read-only recovery per cleanup, including the final
            # inventory pass. Never repeat a mutation or trust a partial ID.
            if recheck:
                raise
            recheck['inspect_timeout_recheck'] = cid
            if cid not in inventory():
                return False
            result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        if result.returncode:
            # Another qualification may clean up while this snapshot is being
            # inspected. Only a fresh daemon inventory can confirm absence.
            if result.stderr.strip().lower() in {f'error: no such object: {cid}', f'error: no such container: {cid}'}:
                if cid not in inventory():
                    return False
            raise ValueError('Container mount inspection failed: ' + cid)
        mounts = json.loads(result.stdout)
        if not isinstance(mounts, list) or any(not isinstance(m, dict)
                or not isinstance(m.get('Type'), str) or not m['Type'] for m in mounts):
            raise ValueError('Invalid container mount inventory: ' + cid)
        sources = []
        for mount in mounts:
            if mount.get('Type') == 'bind':
                value = mount.get('Source')
                if not isinstance(value, str) or not Path(value).is_absolute():
                    raise ValueError('Invalid bind source: ' + cid)
                sources.append(Path(value).resolve())
        return any(path.is_relative_to(root) for path in sources for root in owned)

    try:
        identifiers = inventory()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {'status': 'DOCKER_UNAVAILABLE', 'removed': [], 'errors': [str(exc)]}
    removal_failed = False
    for cid in identifiers:
        try:
            if not is_owned(cid):
                continue
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            errors.append(str(exc))
            continue
        try:
            result = subprocess.run(['docker', 'rm', '-f', cid],
                                    capture_output=True, text=True, timeout=15)
            if result.returncode:
                raise ValueError('Owned container removal failed: ' + cid)
            attempted.append(cid)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            removal_failed = True
            errors.append(str(exc))
    try:
        remaining = inventory()
        removed = [cid for cid in attempted if cid not in remaining]
        for cid in remaining:
            try:
                if is_owned(cid):
                    errors.append('Owned container remains after cleanup: ' + cid)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                errors.append(str(exc))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        errors.append(str(exc))
    status = ('OWNED_CLEANUP_FAILED' if removal_failed else
              'CLEANUP_UNCONFIRMED' if errors else 'OWNED_CONTAINERS_CLOSED')
    return {'status': status, 'removed': removed, 'errors': list(dict.fromkeys(errors)), **recheck}


class BenchmarkPublicRunner:
    # Real benchmark trials use the same incumbent protection as the isolated
    # runner. This capability does not claim isolated observation support.
    candidate_guard_enabled = True

    def __init__(self, public_root: str | Path, tools_root: str | Path, *,
                 lock_root: str | Path, timeout_seconds: float = 1200, query: str = '',
                 method_probe_profiles=()):
        self.public_root = Path(public_root).resolve(strict=True)
        self.tools_root = Path(tools_root).resolve(strict=True)
        self.lock_root = Path(lock_root).resolve()
        self.timeout_seconds = timeout_seconds
        self.query = query
        self.kubebuilder_product = False
        self.method_probe_profiles = tuple(method_probe_profiles)
        self._method_probe_specs = {}
        self._observation_adapters = {}
        for name in ['prepare_case.py', 'collect_patch.py', 'launch_public_case.py']:
            if not (self.tools_root / name).is_file():
                raise ValueError('Missing frozen public tool: ' + name)

    def prepare(self, case_id: str, workspace: Path, log: Path) -> dict:
        command = [sys.executable, str(self.tools_root / 'prepare_case.py'),
                   '--public-root', str(self.public_root), '--case-id', case_id,
                   '--workspace', str(workspace), '--git']
        result = run_tool(command, log, self.timeout_seconds)
        if result['returncode'] or result['timed_out']:
            raise ValueError('Public workspace preparation failed; inspect ' + str(log))
        record = json.loads((workspace / 'workspace.json').read_text())
        source = Path(record['source_root']).resolve(strict=True)
        source.relative_to(workspace.resolve())
        if record['case_id'] != case_id or record.get('private_materials_loaded') is not False:
            raise ValueError('Invalid public preparation result')
        from contractedge.execution.probe_specs import select_probes
        self._method_probe_specs[str(workspace.resolve())] = select_probes(self.query, source, self.method_probe_profiles)
        from contractedge.execution.observations import select_observation_adapters
        self._observation_adapters[str(workspace.resolve())] = select_observation_adapters(self.public_root, case_id)
        return record

    def export(self, workspace: Path, patch: Path, log: Path) -> dict:
        command = [sys.executable, str(self.tools_root / 'collect_patch.py'),
                   '--workspace', str(workspace), '--output', str(patch)]
        result = run_tool(command, log, self.timeout_seconds)
        if result['returncode'] or not patch.is_file():
            raise ValueError('Candidate patch export failed; inspect ' + str(log))
        return {'patch_path': str(patch), 'patch_sha256': file_sha(patch),
                'patch_bytes': patch.stat().st_size, 'tool': result}

    def observe(self, workspace: Path, output: Path, *, fields=None) -> dict:
        observe_started = time.monotonic()
        workspace_record = json.loads((workspace / 'workspace.json').read_text())
        from contractedge.dataset.benchmark import public_task, checked_public_file
        comparison_identity={'input_digest':compute_snapshot(Path(workspace_record['inputs_root'])).snapshot_id,
                             'environment_digest':None}
        # Raw collection can be used independently (including fixture tests).
        # Without a pinned public manifest it supplies no comparable environment
        # identity, and the promotion guard must remain UNCOMPARABLE.
        if fields is not None:
            from contractedge.execution import field_observation
            pinned = field_observation.verified_spec(
                workspace_record, fields.manifest, Path(workspace_record['inputs_root']), fields.version)
            if (self.kubebuilder_product or workspace_record.get('public_helm_run') or fields != pinned
                    or self.tools_root != field_observation.tool_root()
                    or not (self.public_root / 'manifest.jsonl').is_file()):
                raise ValueError('Unregistered field observation route')
        if (self.public_root/'manifest.jsonl').is_file():
            row,task_directory,task,task_manifest=public_task(self.public_root,workspace_record['case_id'])
            if fields is not None and (task.get('public_self_check_runner') or row['task_manifest_sha256'] != fields.manifest):
                raise ValueError('Field observer requires the registered generic build route')
            dedicated = task.get('public_self_check_runner')
            if dedicated:
                from contractedge.execution.published_native import native_runner_path
                path=native_runner_path(task)
                manifest_path=self.tools_root.joinpath(*path.parts[1:-1], 'manifest.json')
                contract_file=checked_public_file(task_directory,task_manifest,'execution_contract.json')
            else:
                contract_file=checked_public_file(task_directory,task_manifest,'environment.json')
            comparison_identity['environment_digest']=hashlib.sha256(json.dumps({
                'environment_sha256':file_sha(contract_file),
                **({'dedicated_tool_manifest_sha256':file_sha(manifest_path)} if dedicated else {}),
                'public_tools':{name:file_sha(self.tools_root/name) for name in ('launch_public_case.py','run_public_case.py')},
                **({'public_fields': field_observation.binding(fields)} if fields is not None else {}),
                **({'product_check': 'kubebuilder-helm-product-v1'} if self.kubebuilder_product else {}),
                'method_probes':[{k:s[k] for k in ('id','sha256')} for s in self._method_probe_specs.get(str(workspace.resolve()),[])]},
                sort_keys=True).encode()).hexdigest()
        source = Path(workspace_record['source_root']).resolve(strict=True)
        before = compute_snapshot(source).snapshot_id
        output.mkdir(parents=True, exist_ok=False)
        # Public build commands may generate files. Run them on a copy so S1
        # always identifies the candidate edits, not compiler/cache side effects.
        with tempfile.TemporaryDirectory(prefix='ce-public-runtime-', dir=workspace.parent,
                                         ignore_cleanup_errors=True) as temporary:
            runtime = Path(temporary)
            runtime_source = runtime / 'source'
            shutil.copytree(source, runtime_source, symlinks=True,
                            ignore=shutil.ignore_patterns('.git', '.cache', '.contractedge-deps'))
            shutil.copytree(Path(workspace_record['inputs_root']), runtime / 'inputs',
                            copy_function=_link_or_copy, symlinks=False)
            clone_record = {**workspace_record, 'source_root': str(runtime_source), 'inputs_root': str(runtime / 'inputs')}
            if fields is not None:
                clone_record['research_field_binding'] = field_observation.binding(fields)
            (runtime / 'workspace.json').write_text(json.dumps(clone_record) + '\n')
            command = [sys.executable, str(self.tools_root / 'launch_public_case.py'),
                       '--public-root', str(self.public_root), '--workspace', str(runtime),
                       '--output', str(output / 'raw'), '--lock-root', str(self.lock_root), '--execute']
            if self.kubebuilder_product:
                command.append('--kubebuilder-product')
            if fields is not None:
                command.extend(['--tools-root', str(field_observation.runner().parent)])
            try:
                result = run_tool(command, output / 'launcher', self.timeout_seconds)
            finally:
                cleanup = cleanup_owned_containers([runtime, output / 'raw'])
        after = compute_snapshot(source).snapshot_id
        if after != before:
            raise ValueError('Public runtime unexpectedly changed the editable candidate tree')
        # Helm can emit hundreds of KiB of CRDs before the target resources.
        # Retain a complete resource index rather than treating a prefix as an
        # exhaustive observation. No expected values or private assertions enter it.
        derived_evidence = {}
        method_probe_report = None
        runtime_failures = []
        if (self.method_probe_profiles and result['returncode'] == 0 and not result['timed_out']
                and cleanup['status'] == 'OWNED_CONTAINERS_CLOSED'):
            from contractedge.execution.probes import run_method_probes, behavior_records, candidate_runtime_failures
            specs = self._method_probe_specs.get(str(workspace.resolve()))
            if specs is None:
                raise ValueError('Method probe selection requires the prepared Broken workspace')
            if specs:
                try:
                    method_probe_report = run_method_probes(workspace, output / 'method-probes', self.tools_root,
                        specs, timeout_seconds=max(0, self.timeout_seconds - (time.monotonic() - observe_started)))
                    derived_evidence.update(behavior_records(method_probe_report, output / 'method-probes'))
                    runtime_failures = candidate_runtime_failures(method_probe_report, output / 'method-probes', source)
                    if method_probe_report['status'] != 'COMPLETE':
                        failures = []
                        for probe in method_probe_report.get('probes', []):
                            stderr = output / 'method-probes' / probe['probe_id'] / 'stderr'
                            failures.append({'probe_id':probe['probe_id'],'returncode':probe['returncode'],
                                'timed_out':probe['timed_out'],'stderr_excerpt':stderr.read_text(errors='replace')[:4000] if stderr.exists() else ''})
                        (output / 'method-probe-error.json').write_text(json.dumps({'status':'PROBE_ERROR','failures':failures})+'\n')
                except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
                    method_probe_report = {'status':'PROBE_ERROR','error':str(exc),'observations':[]}
                    (output / 'method-probe-error.json').write_text(json.dumps(method_probe_report)+'\n')

        for path in sorted((output / 'raw').rglob('*.stdout')) if (output / 'raw').exists() else []:
            if result['returncode'] != 0 or result['timed_out']:
                continue  # A partial render cannot establish an exhaustive inventory.
            if path.stat().st_size > 8 * 1024 * 1024:
                continue
            text = path.read_text(errors='replace')
            if '# Source:' not in text:
                continue
            try:
                documents = []
                def collect(value, depth=0):
                    if not isinstance(value, dict) or not isinstance(value.get('kind'), str) or depth > 16:
                        raise ValueError('Incomplete public resource enumeration')
                    kind = value['kind']
                    if kind == 'List' or kind.endswith('List'):
                        if not isinstance(value.get('items'), list):
                            raise ValueError('Incomplete public List enumeration')
                        for item in value['items']:
                            collect(item, depth + 1)
                    else:
                        if not isinstance(value.get('metadata', {}), dict) or not isinstance(value.get('spec', {}), dict):
                            raise ValueError('Malformed public resource')
                        documents.append(value)
                for value in yaml.safe_load_all(text):
                    if value is not None:
                        collect(value)
            except (yaml.YAMLError, ValueError, RecursionError):
                continue
            counts = Counter(v['kind'] for v in documents)
            resources, pods = [], []
            for value in documents:
                metadata = value.get('metadata') or {}
                resource = {'kind': value['kind'], 'name': metadata.get('name'), 'namespace': metadata.get('namespace')}
                resources.append(resource)
                spec = value.get('spec') or {}
                pod = spec if value['kind'] == 'Pod' else (spec.get('template') or {}).get('spec')
                if isinstance(pod, dict):
                    fields = ['nodeSelector', 'tolerations', 'affinity', 'serviceAccountName', 'automountServiceAccountToken', 'containers']
                    pods.append({**resource, 'pod_spec_fields': {k: pod[k] for k in fields if k in pod},
                                 'absent_pod_spec_fields': [k for k in fields if k not in pod]})
            summary = {'source_file': path.relative_to(output).as_posix(), 'source_sha256': file_sha(path),
                       'observation_type': 'PARSED_PUBLIC_RENDER', 'all_documents_parsed': True,
                       'document_count': len(documents),
                       'resource_counts': {k: counts[k] for k in sorted(set(counts) | {'Job', 'Deployment', 'Pod'})},
                       'names_by_kind': {kind: [r['name'] for r in resources if r['kind'] == kind]
                                         for kind in sorted(counts)},
                       'resources': resources,
                       'pod_specs': pods, 'pod_specs_complete': True,
                       'interpretation': 'Raw resource identities and selected pod fields, no task correctness verdict.'}
            if len(json.dumps(summary).encode()) > 256 * 1024:
                summary['pod_specs'] = []
                summary['pod_specs_complete'] = False
            derived_evidence[path.with_suffix('.render-index.json')] = {
                'evidence_kind': 'PUBLIC_STRUCTURE', 'scenario': path.stem}
            path.with_suffix('.render-index.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
            # Compact, complete inventories keep controls observable within the
            # same context bound. In particular, an empty kind is affirmative
            # enumeration evidence only after the entire render parsed above.
            overview = {k: summary[k] for k in ('source_file', 'source_sha256',
                'all_documents_parsed', 'document_count', 'resource_counts')}
            overview['observation_type'] = 'PARSED_PUBLIC_RENDER_OVERVIEW'
            compact = {'.render-overview.json': overview}
            for kind in sorted(set(counts) | {'Job', 'Deployment', 'Pod'}):
                # Kubernetes kind identifiers cannot introduce output paths.
                if not re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', kind):
                    continue
                compact[f'.render-kind-{kind}.json'] = {
                    'source_file': summary['source_file'], 'source_sha256': summary['source_sha256'],
                    'observation_type': 'PARSED_PUBLIC_RESOURCE_INVENTORY',
                    'kind': kind, 'complete_inventory': True,
                    'resources': [r for r in resources if r['kind'] == kind]}
            for suffix, record in compact.items():
                body = json.dumps(record, ensure_ascii=False, indent=2) + '\n'
                if len(body.encode()) > 256 * 1024:
                    continue  # Never substitute a truncated absence proof.
                destination = path.with_suffix(suffix)
                destination.write_text(body)
                derived_evidence[destination] = {
                    'evidence_kind': 'PUBLIC_STRUCTURE', 'scenario': path.stem,
                    **({'adapter_id':'contractedge.render-inventory.v1','structured_complete':True,
                        'source_file':record['source_file'],'source_file_sha256':record['source_sha256']}
                       if record.get('observation_type')=='PARSED_PUBLIC_RESOURCE_INVENTORY' else {})}
            # Keep each pod-bearing resource independently quotable. A large
            # inventory prefix must not crowd target fields out of review context.
            for index, pod in enumerate(pods):
                record = {'source_file': summary['source_file'], 'source_sha256': summary['source_sha256'],
                          'observation_type': 'PARSED_PUBLIC_POD_SPEC', 'resource': pod,
                          'interpretation': 'Selected fields parsed from this public render; no correctness verdict.'}
                derived_evidence[path.with_suffix(f'.pod-spec-{index:04d}.json')] = {
                    'evidence_kind': 'PUBLIC_STRUCTURE', 'scenario': path.stem,
                    'resource_identity': {k: pod.get(k) for k in ('kind', 'name', 'namespace')}}
                path.with_suffix(f'.pod-spec-{index:04d}.json').write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
        from contractedge.execution.observations import derive_observations, select_observation_adapters
        adapters = self._observation_adapters.get(str(workspace.resolve()))
        if adapters is None:
            adapters = select_observation_adapters(self.public_root, workspace_record['case_id'])
            self._observation_adapters[str(workspace.resolve())] = adapters
        structured, adapter_audit = derive_observations(output/'raw', output/'structured', adapters)
        derived_evidence.update(structured)
        candidates = []
        raw_statuses = []
        for path in sorted(output.rglob('*')):
            if not path.is_file() or path.is_symlink():
                continue
            if 'method-probes' in path.relative_to(output).parts and path not in derived_evidence:
                continue  # Keep raw program/log/report artifacts without duplicating them in model context.
            if path.stat().st_size <= 1024 * 1024 and path.suffix == '.json':
                try:
                    value = json.loads(path.read_text())
                    if isinstance(value, dict):
                        raw_statuses.append(value.get('status'))
                except (ValueError, UnicodeError):
                    pass
            with path.open('rb') as stream:
                raw = stream.read(8 * 1024 * 1024)
            try:
                excerpt = raw.decode('utf-8')
            except UnicodeDecodeError:
                continue
            if not excerpt.strip():
                continue
            offset = 0
            digest = file_sha(path)
            # Typed JSON objects stay whole; splitting them destroys field comparison.
            width = len(excerpt) if path in derived_evidence else 6000
            for start in range(0, len(excerpt), width):
                fragment = excerpt[start:start + width]
                data = fragment.encode()
                candidates.append({'snapshot_id': before, 'kind': 'PUBLIC_OBSERVATION',
                    **derived_evidence.get(path, {'evidence_kind': 'EXECUTION_ONLY'}),
                    'locator': {'path': path.relative_to(output).as_posix(), 'file_sha256': digest,
                        'start_byte': offset, 'copied_bytes': len(data),
                        'truncated': len(data) < path.stat().st_size,
                        'whole_file_read': path.stat().st_size == len(raw)},
                    'content_digest': hashlib.sha256(data).hexdigest(), 'excerpt': fragment,
                    'origin': derived_evidence.get(path, {}).get('origin',
                        'Frozen public launcher; exact raw/derived public output, no hidden oracle')})
                offset += len(data)
        terms = {w for w in re.findall(r'[a-z][a-z0-9_-]{3,}', self.query.casefold())
                 if w not in {'when', 'must', 'with', 'from', 'both', 'should', 'their', 'that', 'into'}}
        candidates.sort(key=lambda o: (-sum(term in o['excerpt'].casefold() for term in terms),
            -int('render-index.json' in o['locator']['path']), o['locator']['path'], o['locator']['start_byte']))
        headers = [o for o in candidates if o['locator']['start_byte'] == 0
                   and (o['locator']['path'].endswith('.render-overview.json')
                        or '.render-kind-' in o['locator']['path'])]
        observations, used, selected_spans = [], 0, set()
        for record in headers + candidates:
            key = (record['locator']['path'], record['locator']['start_byte'])
            if key in selected_spans:
                continue
            if used + len(record['excerpt'].encode()) > 512 * 1024:
                continue
            used += len(record['excerpt'].encode())
            selected_spans.add(key)
            observations.append({'id': 'OBS' + str(len(observations) + 1), **record})
        # The classifier checks its own complete frozen producer record and
        # current source binding. A later timeout or cleanup failure must not
        # prevent retaining an already observed compiler fact.
        build_failures = classify_candidate_build_failures(output / 'raw', compute_snapshot(source))
        if result['timed_out']:
            process_status = 'BUDGET_EXCEEDED'
        elif any(s in {'INFRA_ERROR', 'INVALID_OBSERVATION', 'PREPARATION_FAILED'} for s in raw_statuses):
            process_status = 'INFRA_ERROR'
        elif runtime_failures or build_failures:
            process_status = 'EXECUTION_FAILED'
        elif result['returncode'] == 0 and observations:
            process_status = 'EXECUTION_PASS'
        elif 'EXECUTION_FAILED' in raw_statuses:
            process_status = 'EXECUTION_FAILED'
        else:
            process_status = 'INVALID_OBSERVATION'
        primary_failure = (make_failure('public_execution', process_status,
            failure_class='execution' if process_status == 'EXECUTION_FAILED' else 'infrastructure',
            dispatch_state='response_known', snapshot_id=before)
            if process_status != 'EXECUTION_PASS' else None)
        cleanup_failure = (make_failure('cleanup', 'CLEANUP_UNCONFIRMED',
            failure_class='infrastructure', dispatch_state='response_known', snapshot_id=before,
            secondary=True, message='Public runtime cleanup was not confirmed', details=cleanup)
            if cleanup['status'] != 'OWNED_CONTAINERS_CLOSED' else None)
        secondary_failures = [cleanup_failure] if cleanup_failure else []
        terminal = project_terminal_status(primary_failure, cleanup_failure, default=process_status)
        # Keep the frozen public-observation status dialect at its boundary.
        status = 'INFRA_ERROR' if terminal == 'INFRASTRUCTURE_ERROR' else terminal
        report = {'schema_version': 'ce.public_observation.v1', 'status': status,
                  'process_status': process_status, 'primary_failure': primary_failure,
                  'cleanup_failure': cleanup_failure, 'secondary_failures': secondary_failures,
                  'failure_records': ([primary_failure] if primary_failure else []) + secondary_failures,
                  **comparison_identity,
                  'case_id': workspace_record['case_id'], 'snapshot_id': before,
                  'observations': observations, 'launcher': result,
                  'raw_execution_statuses': raw_statuses,
                  'method_probe_status': method_probe_report.get('status') if method_probe_report else 'NOT_RUN',
                  'candidate_runtime_failures': runtime_failures,
                  'candidate_build_failures': build_failures,
                  'observation_adapter_audit': adapter_audit,
                  'runtime_cleanup': cleanup,
                  'source_unchanged_by_public_build': before == after,
                  'hidden_semantic_evaluation': 'NOT_RUN'}
        (output / 'observation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        return report
