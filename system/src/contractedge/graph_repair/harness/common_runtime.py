"""Owned method-container lifecycle and explicit public-tool dispatch."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
import uuid

from minisweagent.agents.default import TerminatingException
from minisweagent.environments.docker import DockerEnvironment

from contractedge.execution.public import has_candidate_build_failure
from contractedge.graph_repair.harness import investigation, rerun_standard
from contractedge.graph_repair.state import append_jsonl, write_json
from contractedge.retrieval import live_source
from contractedge.source.snapshot import compute_snapshot


GO_METHOD_IMAGE = 'sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d'
GO_SHELL_ENVIRONMENT = 'pinned-go-tools-v1'


def shell_environment(tools, image):
    if 'shell_environment' not in tools:
        return None  # Historical profiles keep upstream login-shell behaviour.
    if tools['shell_environment'] != GO_SHELL_ENVIRONMENT or image != GO_METHOD_IMAGE:
        raise ValueError('Unsupported shell environment or method image')
    return GO_SHELL_ENVIRONMENT


PUBLIC_EXECUTION_FEEDBACK_FIELD = 'public_execution_feedback'
PUBLIC_EXECUTION_FEEDBACK_VERSION = 'public-execution-receipt-v1'
PUBLIC_EXECUTION_FEEDBACK_TEMPLATE = """{% if output.public_execution_receipt is defined %}

<public_execution_receipt>
{{ output.public_execution_receipt | tojson }}
</public_execution_receipt>
This receipt applies only to the named candidate snapshot and the published scenario.
{% endif %}"""


def public_execution_template(template, profile):
    if profile.get(PUBLIC_EXECUTION_FEEDBACK_FIELD) == PUBLIC_EXECUTION_FEEDBACK_VERSION:
        # Jinja already strips one trailing newline from the legacy template.
        return template.removesuffix('\n') + PUBLIC_EXECUTION_FEEDBACK_TEMPLATE
    return template


class ToolStop(TerminatingException):
    """The admitted tool timed out or could not complete safely."""


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError('Run deadline exhausted')
    return seconds


class CommonEnvironment(DockerEnvironment):
    """Use the upstream Live shell executor, with controller-owned lifecycle."""

    def __init__(self, *, image, source, inputs, runner, workspace, out, shell_env, profile,
                 action_deadline, final_deadline, candidate_checks=None, source_reader=None, source_writable=True, literal_policy=None,
                 recovery_task=None):
        self.name = 'ce-common-' + uuid.uuid4().hex
        self.source, self.inputs = source, inputs
        self.runner, self.workspace, self.out = runner, workspace, out
        self.action_deadline, self.final_deadline = action_deadline, final_deadline
        self.public_seconds = profile['tools']['public_seconds']
        self.shell_policy = shell_environment(profile['tools'], image)
        if self.shell_policy == GO_SHELL_ENVIRONMENT:
            # The root filesystem is read-only. Use only the existing per-container tmpfs.
            shell_env = {**shell_env, 'GOMODCACHE': '/tmp/go-mod', 'GOCACHE': '/tmp/go-build-cache'}
        self.case_id = profile.get('case', {}).get('id')
        self.show_public_execution_receipt = (
            profile.get(PUBLIC_EXECUTION_FEEDBACK_FIELD) == PUBLIC_EXECUTION_FEEDBACK_VERSION
        )
        self.accepting = False
        self.public_closure_confirmed = True
        self.tool_count = 0
        self.candidate_checks = candidate_checks
        self.source_reader = source_reader
        self.present_m2_reads = (profile.get(live_source.READ_PRESENTATION_FIELD) == live_source.READ_PRESENTATION_VERSION)
        investigation.validate(profile)
        self.window = None
        self.recovery = None
        self.loop_fold = None
        self.progress = None
        self.submit_review = None
        self.reply_trim = None
        self.turn = None
        if investigation.FIELD in profile:
            version = profile[investigation.FIELD]
            self.window = investigation.Window(out / 'tools.jsonl', efficient=version == investigation.EFFICIENT,
                                               adaptive=version in investigation.ADAPTIVE_VERSIONS,
                                               wide=version in investigation.GROUNDED_VERSIONS)
            if version in investigation.RECOVERIES:
                from contractedge.graph_repair.harness.source_recovery import Recovery
                if (not isinstance(recovery_task, str) or not recovery_task.strip() or source_reader is None
                        or source_writable or candidate_checks is None or literal_policy is None):
                    raise ValueError('Recovery requires a public task, read-only shell, M2 and checked literal edits')
                if version in investigation.EVIDENCE_VERSIONS:
                    from contractedge.graph_repair.harness.evidence_recovery import EvidenceRecovery
                    self.recovery = EvidenceRecovery(recovery_task)
                else:
                    self.recovery = Recovery(recovery_task)
            if version == investigation.FOLDED:
                from contractedge.graph_repair.harness.loop_fold import LoopFold
                self.loop_fold = LoopFold()
            elif version in (investigation.REVISIT, *investigation.GROUNDED_VERSIONS):
                from contractedge.graph_repair.harness.loop_fold import RevisitFold
                self.loop_fold = (RevisitFold(start=3) if version in investigation.REVIEW_VERSIONS else RevisitFold())
            if version in investigation.GROUNDED_VERSIONS:
                from contractedge.graph_repair.harness.progress import Progress
                self.progress = Progress()
            if version in investigation.REVIEW_VERSIONS:
                from contractedge.graph_repair.harness.submit_review import SubmitReview
                self.submit_review = SubmitReview(recovery_task, source)
                from contractedge.graph_repair.harness.reply_trim import ReplyTrim
                self.reply_trim = ReplyTrim()
        self.literal_policy = literal_policy
        if literal_policy is not None and (source_writable or candidate_checks is None):
            raise ValueError('Literal actions require a read-only Shell and checked candidate boundary')
        if source_reader is not None and candidate_checks is None:
            raise ValueError('M2 requires the formal research candidate identity boundary')
        self.candidate_paused = False
        self.post_edit_public = None
        self.rerun_standard = rerun_standard.enabled(profile)
        self.mounts = {
            '/testbed': (source, source_writable),
            '/testbed/.git': (source / '.git', False),
            '/inputs': (inputs, False),
        }
        resources = profile['resources']
        extra_env = {}
        self.cache_root = None
        tmpfs = 'size=256m'
        if self.rerun_standard:
            # Build caches live on a disposable per-run disk directory outside
            # /testbed and the output tree, never on the memory-backed /tmp.
            self.cache_root = out.parent / (out.name + '.method-cache')
            self.cache_root.mkdir(mode=0o700)
            self.cache_root = self.cache_root.resolve(strict=True)
            for name in rerun_standard.CACHE_DIRS:
                (self.cache_root / name).mkdir()
                # The image user may differ from the rootless daemon owner.
                (self.cache_root / name).chmod(0o777)
            self.cache_root.chmod(0o755)
            self.mounts[rerun_standard.CACHE_MOUNT] = (self.cache_root, True)
            extra_env = {**rerun_standard.GO_ENV, **rerun_standard.CACHE_ENV, **rerun_standard.PYTHON_ENV}
            tmpfs = f"size={resources['tmp_bytes']}"
        args = ['--pull=never', '--network=none', '--read-only', '--cap-drop=ALL', '--no-healthcheck',
                '--security-opt=no-new-privileges:true', '--ipc=private',
                f'--tmpfs=/tmp:rw,nosuid,nodev,{tmpfs},mode=1777',
                f"--memory={resources['memory_bytes']}", f"--cpus={resources['cpus']}",
                f"--pids-limit={resources['pids']}"]
        self.main_pid = None
        if self.rerun_standard:
            # docker-init becomes PID 1 and reaps killed or orphaned processes,
            # which the bare `sleep infinity` entrypoint never does.
            args.insert(0, '--init')
        for target, (path, writable) in self.mounts.items():
            if ',' in str(path):
                raise ValueError('Method mount paths may not contain commas')
            suffix = '' if writable else ',readonly'
            args.extend(['--mount', f'type=bind,src={path},dst={target}{suffix}'])
        super().__init__(
            image=image, cwd='/testbed', run_args=args, executable='docker', forward_env=[],
            timeout=profile['tools']['shell_seconds'],
            # Imports used by verification tools must not create candidate files.
            env={**shell_env, 'HOME': '/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'GIT_CONFIG_COUNT': '1',
                 'GIT_CONFIG_KEY_0': 'safe.directory', 'GIT_CONFIG_VALUE_0': '/testbed', **extra_env},
        )

    def _start_container(self):
        # Starting is explicit so the controller owns cleanup even on partial startup.
        pass

    def __del__(self):
        # The controller closes this container synchronously and records the result.
        pass

    def docker(self, *args, deadline, check=True):
        command = [self.config.executable, *args]
        result = subprocess.run(command, timeout=min(20, remaining(deadline)), check=False,
                                capture_output=True, text=True)
        append_jsonl(self.out / 'lifecycle.jsonl', {
            'at_monotonic': time.monotonic(), 'command': command, 'exit_code': result.returncode,
            'stderr': result.stderr,
        })
        if check:
            result.check_returncode()
        return result.stdout

    def probe_platform(self, deadline):
        try:
            return json.loads(self.docker(
                'exec', self.container_id, 'python3', '-c',
                'import json, platform; print(json.dumps(platform.uname()._asdict()))', deadline=deadline,
            ))
        except subprocess.CalledProcessError as exc:
            missing_python = r'exec: ["\']python3["\']: executable file not found in \$PATH'
            diagnostic = '\n'.join(part for part in (exc.stderr, exc.output) if part)
            if exc.returncode not in (126, 127) or not re.search(missing_python, diagnostic):
                raise
            reason = exc.returncode
        fields = self.docker('exec', self.container_id, 'sh', '-c',
                             'set -eu; uname -s; uname -n; uname -r; uname -v; uname -m',
                             deadline=deadline).splitlines()
        if len(fields) != 5 or any(not field.strip() for field in fields):
            raise ValueError('The method container did not report its platform')
        system, node, release, version, machine = fields
        write_json(self.out / 'container_platform_probe.json', {
            'source':'uname', 'fallback_reason':'PYTHON3_EXECUTABLE_NOT_FOUND', 'python_exit_code':reason,
        })
        return dict(system=system, node=node, release=release, version=version, machine=machine, processor='')

    def start(self):
        end = self.action_deadline
        self.container_id = self.docker(
            'create', '--name', self.name, '--label', 'contractedge.common=' + self.name,
            '-w', '/testbed', '--entrypoint=/bin/sleep', *self.config.run_args,
            self.config.image, 'infinity', deadline=end,
        ).strip()
        if not re.fullmatch('[0-9a-f]{64}', self.container_id):
            self.container_id = None
            raise ValueError('The daemon did not return a container identity')
        inspected = json.loads(self.docker('inspect', self.container_id, deadline=end))[0]
        host = inspected['HostConfig']
        mounts = inspected['Mounts']
        actual = {m['Destination']: (Path(m['Source']), m['RW']) for m in mounts if m['Type'] == 'bind'}
        if (len(mounts) != len(self.mounts) or actual != self.mounts or inspected['Image'] != self.config.image
                or host['NetworkMode'] != 'none' or host['Privileged'] or not host['ReadonlyRootfs']):
            raise ValueError('The method container does not match its frozen sandbox')
        write_json(self.out / 'container.json', {'id': self.container_id, 'image': inspected['Image'],
                                                'mounts': mounts, 'network': host['NetworkMode'],
                                                'readonly_root': host['ReadonlyRootfs']})
        self.docker('start', self.container_id, deadline=end)
        if self.rerun_standard:
            if not inspected['HostConfig'].get('Init'):
                raise ValueError('The rerun method container must run under docker-init')
            self.main_pid = self.resident_pid(end)
            write_json(self.out / 'container_init.json', {'init': True, 'resident_pid': self.main_pid})
        platform_info = self.probe_platform(end)
        write_json(self.out / 'container_platform.json', platform_info)
        self.accepting = True
        return platform_info

    def stop(self):
        self.accepting = False
        deadline = self.final_deadline
        # Name and label are chosen in this run. The lookup also covers an
        # acknowledged creation whose client did not receive the result.
        selector = ['--filter', 'label=contractedge.common=' + self.name]
        before = self.docker('ps', '-aq', '--no-trunc', *selector, deadline=deadline).split()
        if len(before) > 1 or any(not re.fullmatch('[0-9a-f]{64}', cid) for cid in before):
            raise ValueError('Ambiguous method-container ownership')
        if before:
            if self.container_id is not None and before != [self.container_id]:
                raise ValueError('The owned container identity changed')
            if self.cache_root is not None:
                self.clear_cache(before[0], deadline)
            self.docker('rm', '-f', before[0], deadline=deadline)
        after = self.docker('ps', '-aq', '--no-trunc', *selector, deadline=deadline).split()
        if after or not self.public_closure_confirmed:
            raise ValueError('Writer closure not confirmed')
        self.container_id = None
        if self.cache_root is not None:
            # Disposable build cache; never part of the delivery or evidence.
            shutil.rmtree(self.cache_root, ignore_errors=True)
            write_json(self.out / 'method_cache_cleanup.json',
                       {'path': str(self.cache_root), 'removed': not self.cache_root.exists()})
        record = {'status': 'CONFIRMED', 'dispatch_closed': True, 'removed': before, 'remaining': after,
                  'confirmed_at_monotonic': time.monotonic()}
        write_json(self.out / 'writer_closure.json', record)
        return record

    def clear_cache(self, container_id, deadline):
        """Remove cache contents as the image user that created them (best effort)."""
        self.docker('unpause', container_id, deadline=deadline, check=False)
        self.docker('exec', container_id, 'sh', '-c',
                    f'find {rerun_standard.CACHE_MOUNT} -mindepth 2 -delete', deadline=deadline, check=False)

    # Children of PID 1 right after start: only the resident `sleep infinity`.
    RESIDENT_SCRIPT = ('for d in /proc/[0-9]*; do p=${d#/proc/}; '
                       'set -- $(cat "$d/stat" 2>/dev/null); [ "$4" = 1 ] && echo "$p"; done; exit 0')

    def resident_pid(self, deadline):
        found = self.docker('exec', self.container_id, 'sh', '-c', self.RESIDENT_SCRIPT, deadline=deadline).split()
        if len(found) != 1 or not found[0].isdigit():
            raise ValueError('Could not identify the resident method-container process')
        return int(found[0])

    def kill_timed_out(self, deadline):
        """Terminate every process the timed-out command left in the container.

        Killing the ``docker exec`` client does not stop the command itself.
        Every process except docker-init (PID 1), the resident sleep and the
        killing shell receives SIGKILL; docker-init reaps them.
        """
        if self.main_pid is None:
            raise ValueError('The resident process is unknown')
        script = ('for d in /proc/[0-9]*; do p=${d#/proc/}; '
                  f'[ "$p" = 1 ] || [ "$p" = {self.main_pid} ] || [ "$p" = "$$" ] || kill -KILL "$p" 2>/dev/null; '
                  'done; exit 0')
        return self.docker('exec', self.container_id, 'sh', '-c', script, deadline=deadline, check=False)

    def public_execution_receipt(self, output, result):
        path = output / 'observation.json'
        if path.is_symlink():
            raise ValueError('Invalid public execution receipt path')
        receipt = json.loads(path.read_text())
        if (not isinstance(receipt, dict) or receipt != result
                or receipt.get('schema_version') != 'ce.public_observation.v1'
                or not isinstance(self.case_id, str) or not self.case_id or receipt.get('case_id') != self.case_id
                or receipt.get('status') not in ('EXECUTION_PASS', 'EXECUTION_FAILED',
                                                'INVALID_OBSERVATION', 'INFRA_ERROR')
                or receipt.get('process_status') != receipt['status']
                or (receipt['status'] == 'EXECUTION_PASS' and receipt['launcher']['returncode'] != 0)
                or receipt.get('source_unchanged_by_public_build') is not True
                or receipt.get('hidden_semantic_evaluation') != 'NOT_RUN'):
            raise ValueError('Invalid public execution receipt')
        if receipt.get('snapshot_id') != compute_snapshot(self.source).snapshot_id:
            raise ValueError('Public execution receipt identifies another candidate')
        projection = {
            'execution_status': receipt['status'], 'process_status': receipt['process_status'],
            'snapshot_id': receipt['snapshot_id'],
            'independent_semantic_evaluation': receipt['hidden_semantic_evaluation'],
        }
        if receipt['status'] == 'EXECUTION_FAILED' and has_candidate_build_failure(receipt):
            projection['candidate_build_failure_observed'] = True
        if getattr(self.runner, 'kubebuilder_product', False):
            from contractedge.execution import kubebuilder_product
            if (output / 'raw/public_execution.json').is_file():
                projection['product_check'] = kubebuilder_product.project(output, result)
            else:
                projection['product_check'] = {'status': 'UNOBSERVED', 'snapshot_id': receipt['snapshot_id']}
        return projection

    def public_check(self, output, deadline, *, already_paused=False):
        # The published runner builds on a disposable copy. Pausing makes the
        # input to that copy consistent even if an earlier shell left a writer.
        if not already_paused:
            self.docker('pause', self.container_id, deadline=deadline)
        self.public_closure_confirmed = False
        self.runner.timeout_seconds = remaining(deadline)
        result = self.runner.observe(self.workspace, output)
        cleanup = result.get('runtime_cleanup') if isinstance(result, dict) else None
        self.public_closure_confirmed = (
            isinstance(cleanup, dict) and cleanup.get('status') == 'OWNED_CONTAINERS_CLOSED'
        )
        if not self.public_closure_confirmed:
            raise ToolStop('Public runtime writer closure is unconfirmed')
        launcher = result.get('launcher')
        if (not isinstance(launcher, dict) or type(launcher.get('returncode')) is not int
                or type(launcher.get('timed_out')) is not bool):
            raise ValueError('Public execution launcher has no terminal receipt')
        if launcher['timed_out'] or time.monotonic() >= deadline:
            raise ToolStop('Public check reached its deadline')
        feedback = {'returncode': launcher['returncode']}
        if self.show_public_execution_receipt:
            feedback['public_execution_receipt'] = self.public_execution_receipt(output, result)
        streams = sorted((output / 'raw').rglob('*.stdout')) + sorted((output / 'raw').rglob('*.stderr'))
        text = ''.join(path.read_text(errors='replace') for path in streams)
        if not text:
            text = result['status'] + '\n'
        if not already_paused:
            self.docker('unpause', self.container_id, deadline=deadline)
        return {'output': text, **feedback}

    def observe_candidate(self, record, result, *, deadline):
        self.public_closure_confirmed = False
        note, closed = self.candidate_checks.observe(self.tool_count, deadline)
        self.public_closure_confirmed = closed
        if not closed:
            raise ToolStop('Candidate check writer closure is unconfirmed')
        if note is not None:
            result['system_observation'] = note
            record['system_observation'] = note

    def investigation_result(self, record, result, *, shell=False):
        budget = self.investigation_budget()
        visible = (self.window.shell(record, self.candidate_checks.previous_source, budget[1])
                   if shell else result['output'])
        if record['output'] != visible:
            record['model_output'] = visible
        note = self.window.note(record, *budget)
        if getattr(self, 'recovery', None):
            note += self.recovery.observe(
                record, shell=shell, source=self.candidate_checks.previous_source,
                reader=self.source_reader, refs=self.window.refs, budget=budget)
        if getattr(self, 'progress', None):
            note += self.progress.observe(record, self.candidate_checks.previous_source, budget[0])
        record['investigation_budget'] = note
        if getattr(self, 'loop_fold', None):
            self.turn = {'identity': (self.candidate_checks.previous_source, record['command'],
                                      record.get('returncode'), record['output']),
                         'evidence': record.get('recovery', {}).get('evidence')}
        return {**result, 'output': visible, 'investigation_budget': note}

    def execute(self, command, cwd='', *, timeout=None, finish_reason=None):
        if not self.accepting:
            raise ToolStop('Tool dispatch is closed')
        self.turn = None
        self.tool_count += 1
        started = time.monotonic()
        record = {'sequence': self.tool_count, 'command': command, 'start_monotonic': started}
        public = command.strip() == 'ce-public'
        try:
            limit = self.public_seconds if public else self.config.timeout
            if timeout is not None:
                limit = min(limit, timeout)
            deadline = min(self.action_deadline, started + limit)
            record['deadline_monotonic'] = deadline
            clean_command = command.strip()
            feedback = getattr(self, 'public_feedback', None)
            window = getattr(self, 'window', None)
            if window and clean_command.split(maxsplit=1)[:1] == [investigation.COMMAND]:
                record['page_request'] = True
                result = window.read(clean_command, self.candidate_checks.previous_source)
                record.update(result)
                return self.investigation_result(record, result)
            if self.source_reader is not None and (
                    clean_command == live_source.PREFIX or clean_command.startswith(live_source.PREFIX + ' ')):
                # Previous non-M2 actions already leave the live writer paused
                # and record its identity. Before the first read no action has run.
                if not self.candidate_paused:
                    self.docker('pause', self.container_id, deadline=deadline)
                    self.candidate_paused = True
                response = self.source_reader.execute(clean_command, self.candidate_checks.previous_source, deadline)
                output = live_source.encode(response)
                record.update(m2={'status': response['status'], 'source': response['source'],
                                  'response_bytes': len(output.encode())})
                result = {'output': output, 'returncode': 0}
                record.update(result)
                if ((window or self.present_m2_reads) and response.get('op') == 'read'
                        and response.get('status') == 'TEXT_RANGE'):
                    query = json.loads(clean_command.partition(' ')[2])
                    size = (window.limit(self.investigation_budget()[1]) if window and window.adaptive
                            else live_source.READ_PRESENTATION_BYTES)
                    rendered = live_source.encode(live_source.present_read(
                        response, query.get('byte_offset', 0), max_bytes=size))
                    if rendered != output:
                        record['model_output'] = rendered
                    result['output'] = rendered
                if window:
                    if window.adaptive:
                        window.remember(response)
                    if response.get('op') == 'find':
                        result['output'] = live_source.encode(investigation.search_view(response, window.page))
                    elif window.adaptive and response.get('op') == 'uses':
                        result['output'] = live_source.encode(investigation.index_view(response))
                    return self.investigation_result(record, result)
                return result
            literal = self.literal_policy is not None and (clean_command == 'ce-edit' or clean_command.startswith('ce-edit '))
            if literal:
                from contractedge.graph_repair.harness import research_fusion
                if not self.candidate_paused:
                    self.docker('pause', self.container_id, deadline=deadline)
                    self.candidate_paused = True
                if research_fusion.source_tree_sha(self.source) != self.candidate_checks.previous_source:
                    raise ValueError('Literal candidate identity changed before application')
                verdict = research_fusion.edit(self.source, self.literal_policy, clean_command[len(research_fusion.EDIT):].lstrip(),
                                               finish_reason=finish_reason)
                result = {'output': json.dumps(verdict, ensure_ascii=False),
                          'returncode': 0 if verdict['edits_applied'] else 1}
                record['literal'] = verdict
                record.update(result)
                if verdict['edits_applied']:
                    if window and verdict['candidate_snapshot'] != verdict['before_snapshot']:
                        window.edited()
                        if getattr(self, 'recovery', None):
                            self.recovery.edited()
                        if getattr(self, 'progress', None):
                            self.progress.edited()
                    self.observe_candidate(record, result, deadline=min(
                        self.action_deadline, time.monotonic() + self.public_seconds))
                    if self.post_edit_public is not None and feedback and feedback.block_auto:
                        self.post_edit_public.event('NOT_RUN', reason='MISSING_PUBLIC_TASK_CITATION',
                                                    snapshot_id=verdict['candidate_snapshot'])
                    elif self.post_edit_public is not None:
                        automatic = self.post_edit_public.after_edit(verdict, result)
                        if automatic is not None:
                            if window and window.adaptive:
                                automatic = window.public(record, self.candidate_checks.previous_source,
                                                          automatic, automatic=True)
                            from contractedge.graph_repair.harness import post_edit_public_pair as post
                            profile = getattr(self.post_edit_public, 'profile', {})
                            if profile.get(post.OPTION) in post.HELM_POLICIES:
                                from contractedge.graph_repair.harness import helm_inspection
                                automatic = helm_inspection.project(
                                    record, automatic, profile, self.runner.public_root,
                                    self.out / 'public-checks' / str(self.tool_count), inputs=self.inputs)
                            result['automatic_public_feedback'] = automatic
                            record['automatic_public_observation'] = str(
                                self.out / 'public-checks' / str(self.tool_count) / 'observation.json')
                    if feedback:
                        feedback.observe(record, result, self.candidate_checks.previous_source)
                elif window and window.adaptive:
                    hint = window.rejection(record, self.candidate_checks.previous_source)
                    if hint:
                        record['decision_hint'] = 'anchor'
                        record['investigation_budget'] = result['investigation_budget'] = hint
                return result
            if self.candidate_paused:
                self.docker('unpause', self.container_id, deadline=deadline)
                self.candidate_paused = False
            if public:
                output = self.out / 'public-checks' / str(self.tool_count)
                record['public_observation'] = str(output / 'observation.json')
                result = self.public_check(output, deadline)
                if self.post_edit_public is not None:
                    self.post_edit_public.record_explicit(output, result, started=started)
            else:
                if self.shell_policy == GO_SHELL_ENVIRONMENT:
                    # Upstream uses bash -lc, whose /etc/profile replaces Docker's PATH.
                    # A static, separate line preserves the original command and its quoting.
                    record['shell_environment'] = self.shell_policy
                    command = 'export PATH="/usr/local/go/bin:$PATH"\n' + command
                result = super().execute(command, cwd, timeout=remaining(deadline))
            record.update(result)
            if self.candidate_checks is not None:
                # Keep the owned writer paused through the check and next model
                # request. Only another authorized Live action resumes it.
                check_deadline = min(self.action_deadline, time.monotonic() + self.public_seconds)
                self.docker('pause', self.container_id, deadline=check_deadline)
                self.candidate_paused = True
                self.observe_candidate(record, result, deadline=check_deadline)
            if public and feedback:
                feedback.observe(record, result, self.candidate_checks.previous_source)
            if public and window and window.adaptive:
                source = self.candidate_checks.previous_source
                visible = window.public(record, source, result, automatic=False)
                from contractedge.graph_repair.harness import post_edit_public_pair as post
                profile = getattr(self.post_edit_public, 'profile', {})
                if profile.get(post.OPTION) in post.HELM_RECHECK_POLICIES and 'public_log_page' in record:
                    from contractedge.graph_repair.harness import helm_inspection
                    return helm_inspection.project_recheck(
                        record, visible, profile, self.runner.public_root, output,
                        source=source, source_root=self.source, inputs=self.inputs)
                return visible
            if window and not public:
                from contractedge.graph_repair.agent import ContractGraphAgent
                if not ContractGraphAgent._marked(result):
                    return self.investigation_result(record, result, shell=True)
            return result
        except subprocess.TimeoutExpired as exc:
            partial = exc.stdout or b''
            record['output'] = partial.decode(errors='replace') if isinstance(partial, bytes) else partial
            record['status'] = 'TOOL_TIMEOUT'
            if self.rerun_standard and not public and time.monotonic() < self.action_deadline:
                # Upstream Live behavior: report the timeout and keep the loop
                # running. The command's processes are terminated first.
                try:
                    cleanup = min(self.action_deadline, time.monotonic() + 20)
                    self.kill_timed_out(cleanup)
                    if self.candidate_checks is not None:
                        check_deadline = min(self.action_deadline, time.monotonic() + self.public_seconds)
                        self.docker('pause', self.container_id, deadline=check_deadline)
                        self.candidate_paused = True
                        self.observe_candidate(record, {}, deadline=check_deadline)
                except (OSError, ValueError, subprocess.SubprocessError, ToolStop) as cleanup_error:
                    self.accepting = False
                    record['error'] = f'timeout cleanup failed: {cleanup_error}'
                    raise ToolStop('Tool timeout cleanup failed and further dispatch was closed') from exc
                record['status'] = 'TOOL_TIMEOUT_CONTINUED'
                raise
            self.accepting = False
            raise ToolStop('Tool timed out and further dispatch was closed') from exc
        except (OSError, ValueError, subprocess.CalledProcessError, ToolStop) as exc:
            self.accepting = False
            record['error'] = str(exc)
            raise ToolStop('Tool infrastructure or deadline failure') from exc
        finally:
            append_jsonl(self.out / 'tools.jsonl', {**record, 'end_monotonic': time.monotonic()})
