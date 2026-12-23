"""ContractGraphAgent: mini-swe-agent DefaultAgent with two overridden methods.

execute_action: automatic checkpoints, failure attribution, the 85% wall-clock forced submission.
has_finished:   the submission marker triggers `ce-submit --check`; unmet items go back to the model;
                two identical unmet results in a row force submission of the best candidate.
run:            only with the behaviour method on: requirements are prepared before the first step and
                a summary of the submitted version is written after the last (behavior_loop.py).
The step loop, parsing, templates and model calls are DefaultAgent's.
"""
from __future__ import annotations

import calendar
import json
import re
import subprocess
import time
from pathlib import Path

from minisweagent.agents.default import (DefaultAgent, ExecutionTimeoutError, FormatError, LimitsExceeded,
                                         NonTerminatingException, Submitted)

from contractedge.graph_repair import attribution, m2
from contractedge.graph_repair.behavior_loop import BehaviorLoop
from contractedge.graph_repair.checkpoint import checkpoint_script, parse, score
from contractedge.graph_repair.config import Variant
from contractedge.retrieval.live_source import PREFIX as M2_PREFIX

MARKERS = ('MINI_SWE_AGENT_FINAL_OUTPUT', 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT')
PLAIN_PUBLIC = re.compile(r'^\s*(?:cd\s+\S+\s*&&\s*)?ce-public(?:\s+[\w.:/-]+)*\s*(?:2>&1)?\s*$')
CHECKED_COMMAND = re.compile(r'(?<![\w./-])(?:ce-public|ce-run|ce-probe\s+run|go\s+(?:build|test|vet)|make\b|helm\s+'
                             r'(?:template|lint)|kustomize\s+build|kubectl\s+kustomize|npm\s+(?:test|run)|pytest|cargo\s+(?:build|test))')
SUBMIT_JSON = re.compile(r'^CE_SUBMIT_CHECK_JSON=(\{.*\})\s*$', re.M)
DSML_COMMAND = re.compile(r'parameter name="command"[^>]*>(.*?)</[^<>]*parameter>', re.S)


class SubmitBlocked(NonTerminatingException):
    """The stop rule is not met yet; the message lists what is missing."""


class ContractGraphAgent(DefaultAgent):
    def __init__(self, model, env, *, ce_variant: Variant, ce_state: Path, ce_wire_usage: Path | None = None,
                 ce_tool_timeout: int = 600, ce_baseline_tree: str | None = None,
                 ce_behavior_dir: Path | None = None, ce_behavior_gold: dict | None = None,
                 ce_initial_retrieval: bool = False, **kwargs):
        super().__init__(model, env, **kwargs)
        self.ce = ce_variant
        self.ce_state = Path(ce_state)
        self.ce_wire = Path(ce_wire_usage) if ce_wire_usage else None
        self.ce_tool_timeout = ce_tool_timeout
        self.ce_baseline_tree = ce_baseline_tree
        self.ce_started: float | None = None
        self.ce_steps = 0
        self.ce_probe_calls = 0
        self.ce_last_tree: str | None = ce_baseline_tree
        self.ce_checkpoints: list[dict] = []
        self.ce_last_unmet: str | None = None
        self.ce_forced: dict | None = None
        self.ce_force_declined = False
        self.ce_seen_files: set[str] = set()
        # Host-only directory (not mounted into the container), so the model cannot edit behaviour state.
        self.ce_behavior_dir = Path(ce_behavior_dir) if ce_behavior_dir else self.ce_state.parent / 'ce-behavior'
        self.ce_behavior: BehaviorLoop | None = None
        self.ce_behavior_gold = ce_behavior_gold          # ceiling experiments only (BehaviorLoop.gold)
        self.ce_retrieval_active = ce_initial_retrieval
        self.ce_retrieval_first_call = getattr(model, 'n_calls', 0)
        self.ce_retrieval_handoff = False

    # ------------------------------------------------------------ bookkeeping
    def _log(self, event: str, **value) -> None:
        self.ce_state.mkdir(parents=True, exist_ok=True)
        with (self.ce_state / 'agent-events.jsonl').open('a') as stream:
            stream.write(json.dumps({'event': event, 'at': time.time(), 'step': self.ce_steps,
                                     'elapsed': round(self.elapsed(), 1), **value}, default=str) + '\n')

    def _write(self, name: str, value) -> None:
        self.ce_state.mkdir(parents=True, exist_ok=True)
        tmp = self.ce_state / (name + '.tmp')
        tmp.write_text(json.dumps(value, indent=1, sort_keys=True))
        tmp.replace(self.ce_state / name)

    def _read(self, name: str, default):
        try:
            return json.loads((self.ce_state / name).read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return default

    def started(self) -> float:
        """Same clock as the supervisor: the first request_started in the wire ledger."""
        if self.ce_started is None and self.ce_wire and self.ce_wire.exists():
            for line in self.ce_wire.read_text().splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get('phase') == 'request_started':
                    self.ce_started = calendar.timegm(time.strptime(row['request_started_utc'], '%Y-%m-%dT%H:%M:%SZ'))
                    break
        if self.ce_started is None:
            self.ce_started = time.time()
        return self.ce_started

    def elapsed(self) -> float:
        return time.time() - self.started()

    def token_pressure(self) -> bool:
        """True when the transport's cumulative token/request budget cannot cover two more requests.

        The baseline transport stops a run (BUDGET_EXHAUSTED, no submission) once the remaining token
        budget cannot reserve the next request; the stop rule submits the best candidate before that.
        """
        if not self.ce_wire or not self.ce_wire.exists():
            return False
        try:
            from deepseek_transport import MAX_REQUESTS, MAX_TOTAL_TOKENS
        except ImportError:
            MAX_REQUESTS, MAX_TOTAL_TOKENS = 300, 5_000_000
        finished, started = [], 0
        for line in self.ce_wire.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            started += row.get('phase') == 'request_started'
            if row.get('phase') == 'request_finished':
                finished.append(row.get('usage', {}).get('total_tokens', 0))
        if not finished:
            return False
        used, last = sum(finished), finished[-1]
        return used + 2 * (last + 16384) >= MAX_TOTAL_TOKENS or started + 2 >= MAX_REQUESTS

    def remaining(self) -> float:
        return self.ce.wall_seconds - (time.time() - self.started())

    def _run(self, command: str, timeout: int) -> dict:
        try:
            return self.env.execute(command, timeout=max(5, int(timeout)))
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            out = exc.output.decode('utf-8', 'replace') if isinstance(getattr(exc, 'output', None), bytes) else ''
            return {'output': out, 'returncode': 124, 'timed_out': True}

    # ------------------------------------------------------------ checkpoints
    def _checkpoint(self, step_command: str) -> str | None:
        n = len(self.ce_checkpoints) + 1
        # Only commits and moves a ref when the tree differs from the last checkpoint.
        result = self._run(checkpoint_script(n, self.ce_last_tree), 90)
        tree, commit = parse(result['output'], 'TREE'), parse(result['output'], 'COMMIT')
        if not tree:
            self._log('checkpoint_failed', output=result['output'][-400:])
            return None
        if commit:
            row = {'n': n, 'commit': commit, 'tree': tree, 'step': self.ce_steps, 'at': time.time(),
                   'changed': tree != self.ce_baseline_tree, 'after': step_command[:200]}
            self.ce_checkpoints.append(row)
            self._write('checkpoints.json', self.ce_checkpoints)
            self._log('checkpoint', n=n, tree=tree)
        self.ce_last_tree = tree
        return tree

    def _auto_graph(self, previous: str | None, tree: str) -> str:
        """First edit of a file: seed nodes, the consumed declaration and same-declaration consumers."""
        listed = self._run(f'cd /testbed && git -c safe.directory=* diff --name-only {previous or self.ce_baseline_tree} {tree}', 30)
        files = [f for f in listed.get('output', '').split() if f and f not in self.ce_seen_files]
        if not files or listed.get('returncode') != 0:
            return ''
        self.ce_seen_files.update(files)
        quoted = ' '.join("'" + f.replace("'", "'\\''") + "'" for f in files[:3])
        result = self._run(f'cd /testbed && ce-graph auto --files {quoted}', 90)
        text = result.get('output', '').strip()
        self._log('auto_graph', files=files[:3], returncode=result.get('returncode'), chars=len(text))
        return text if result.get('returncode') == 0 and text.startswith('[ce-auto]') else ''

    def _record_public(self, tree: str, command: str, output: dict) -> None:
        if tree and PLAIN_PUBLIC.match(command) and not output.get('timed_out'):
            results = self._read('results.json', {})
            results.setdefault(tree, {})['public'] = {'exit_code': output.get('returncode'), 'by': 'agent'}
            self._write('results.json', results)

    def _best(self) -> dict | None:
        rows = [c for c in self.ce_checkpoints if c.get('changed')]
        if not rows:
            return None
        results = self._read('results.json', {})
        behaviour = self.ce_behavior.rank if self.ce_behavior is not None else (lambda tree: ())
        # Public check first, then confirmed behaviour (fewer preserve failures, more target passes), then probes.
        return max(rows, key=lambda c: (score(c['tree'], results)[:1], behaviour(c['tree']),
                                        score(c['tree'], results)[1:], c['n']))

    def _force_submit(self, reason: str):
        """Restore the best candidate (when there is one) and submit it."""
        current = self.ce_last_tree
        if self.ce.checkpoint:
            best = self._best()
            if best is None and (current is None or current == self.ce_baseline_tree):
                # Nothing to submit yet; checked again at the next step.
                if not self.ce_force_declined:
                    self._log('force_declined', reason=reason, why='no change to submit')
                self.ce_force_declined = True
                return
            if best is not None and best['tree'] != current:
                restored = self._run(f'ce-rollback {best["n"]}', 120)
                self._log('force_rollback', checkpoint=best['n'], output=restored['output'][-300:])
        if self.ce.force_clean:
            # A forced submission skips the submission check; drop what the rules would reject the patch for.
            cleaned = self._run('ce-submit --clean --json', 60)
            match = re.search(r'^CE_SUBMIT_CLEAN_JSON=(\{.*\})\s*$', cleaned.get('output', ''), re.M)
            self._log('force_clean', result=json.loads(match.group(1)) if match else cleaned.get('output', '')[-300:])
        self.ce_forced = {'reason': reason, 'tree': current, 'at_elapsed': round(self.elapsed(), 1)}
        self._log('forced_submission', **self.ce_forced)
        raise Submitted(f'FORCED_SUBMISSION ({reason}): best candidate submitted by the stop rule.\n')

    # ------------------------------------------------------------ overrides
    def run(self, task: str, **kwargs) -> tuple[str, str]:
        if not self.ce.behavior_requirements:
            return super().run(task, **kwargs)
        image = getattr(getattr(self.env, 'config', None), 'image', None) or 'local'
        self.ce_behavior = BehaviorLoop(self.ce, model=self.model, run=self._run, directory=self.ce_behavior_dir,
                                        remaining=self.remaining, baseline_tree=self.ce_baseline_tree,
                                        env_identity=str(image), log=self._log, gold=self.ce_behavior_gold)
        try:
            self.ce_behavior.prepare(task)
        except Exception as exc:            # the executor runs as without the method
            self.ce_behavior.disabled = f'PREPARE_ERROR: {type(exc).__name__}: {exc}'
            self._log('behavior_disabled', reason=self.ce_behavior.disabled[:300])
        status = 'ERROR'
        try:
            status, message = super().run(task, **kwargs)
            return status, message
        finally:
            self.ce_behavior.finish(status)

    def _end_initial_retrieval(self, reason: str) -> None:
        self.ce_retrieval_active = False
        self.ce_retrieval_handoff = True
        self._log('initial_retrieval_ended', reason=reason, requests=self.model.n_calls - self.ce_retrieval_first_call)

    def query(self) -> dict:
        if self.ce_retrieval_active and self.model.n_calls - self.ce_retrieval_first_call >= m2.INITIAL_RETRIEVAL_CALLS:
            self._end_initial_retrieval('request_limit')
        if self.ce_retrieval_handoff:
            self.add_message('user', m2.INITIAL_RETRIEVAL_HANDOFF)
            self.ce_retrieval_handoff = False
        view = self.request_view()
        if view is self.messages:
            return super().query()
        if (0 < self.config.step_limit <= self.model.n_calls
                or 0 < self.config.cost_limit <= self.model.cost):
            raise LimitsExceeded()
        response = self.model.query(view)
        self.add_message('assistant', **response)
        return response

    def request_view(self):
        """Messages for the next request. The stored conversation is never shortened."""
        fold = getattr(self.env, 'loop_fold', None)
        trim = getattr(self.env, 'reply_trim', None)
        view = trim.view(self.messages, self.env.window.has_edit) if trim else self.messages
        trimmed = view is not self.messages
        # Folding works on stored positions, so omitted replies stay as None until both views are applied.
        view = fold.view(view) if fold else view
        if trimmed:
            view = [message for message in view if message is not None]
        if view is not self.messages:
            from contractedge.model.budget import BudgetExceeded
            try:
                self.model.admit_preview(view)
            except BudgetExceeded:
                # A changed prefix is priced at the full byte bound. Keep the anchored history instead.
                return self.messages
        return view

    def render_automatic_public(self, output):
        from contractedge.graph_repair.harness.post_edit_public import FEEDBACK_LABEL
        from contractedge.graph_repair.harness import post_edit_public_pair as post
        profile = getattr(getattr(self.env, 'post_edit_public', None), 'profile', {})
        label = ('Controller-initiated public Helm render:\n'
                 if profile.get(post.OPTION) in post.HELM_POLICIES else FEEDBACK_LABEL)
        return label + self.render_template(self.config.action_observation_template, output=output)

    def quote_automatic_public(self, edit, snapshot):
        # The frozen native template shows at most 10,000 log characters. A
        # NUL occupies six JSON bytes, the largest escape in this UTF-8 wire.
        # Add room for a 64-bit log length and the longest receipt fields.
        envelope = {
            'output': chr(0) * 10001, 'returncode': -2147483648,
            'public_execution_receipt': {
                'execution_status': 'INVALID_OBSERVATION', 'process_status': 'INVALID_OBSERVATION',
                'snapshot_id': snapshot, 'independent_semantic_evaluation': 'NOT_RUN',
                'candidate_build_failure_observed': True,
            },
        }
        if getattr(getattr(self.env, 'window', None), 'adaptive', False):
            # This view is bounded *after* JSON escaping. Padding with ASCII covers
            # the context estimate and wire cost, including control-heavy logs.
            from contractedge.graph_repair.harness.investigation import PUBLIC_WIRE_BYTES
            envelope['output'] = '0' * PUBLIC_WIRE_BYTES
        observation = self.render_template(self.config.action_observation_template, output=edit)
        if getattr(self.env, 'public_feedback', None):
            observation += '0' * self.env.public_feedback.preview_bytes
        public = self.render_automatic_public(envelope) + '9' * 20
        sent = self.request_view() if getattr(self.model, 'measured_density', False) else self.messages
        messages = [*sent, {'role': 'user', 'content': observation}, {'role': 'user', 'content': public}]
        if self.ce_retrieval_active or self.ce_retrieval_handoff:
            messages.append({'role': 'user', 'content': m2.INITIAL_RETRIEVAL_HANDOFF})
        self.model.admit_preview(messages)

    def get_observation(self, response: dict) -> dict:
        position = len(self.messages)
        result = super().get_observation(response)
        fold = getattr(self.env, 'loop_fold', None)
        if fold:
            turn = self.env.turn or {'identity': None}
            folded = fold.observe(turn['identity'], position - 1, position, evidence=turn.get('evidence'),
                                  has_edit=self.env.window.has_edit)
            if folded:
                from contractedge.graph_repair.state import append_jsonl
                append_jsonl(self.env.out / 'loop-folds.jsonl', {'action': self.env.tool_count, **folded})
        if 'public_feedback_note' in result:
            self.env.public_feedback.project(self.messages[-1]['content'], result['public_feedback_note'])
        if 'automatic_public_feedback' in result:
            text = self.render_automatic_public(result['automatic_public_feedback'])
            # Include the optional controller summary in the actual delivery digest.
            if ('automatic_matrix_summary' in result
                    and getattr(self.env.public_feedback, 'matrix_summary', False)):
                text += result['automatic_matrix_summary']
            self.env.post_edit_public.rendered_feedback(text)
            self.add_message('user', text)
        return result

    def parse_action(self, response: dict) -> dict:
        try:
            return super().parse_action(response)
        except FormatError:
            if getattr(self.env, 'reply_trim', None):
                self.env.reply_trim.rejected(len(self.messages) - 1)
            if not self.ce.salvage_dsml:
                raise
            commands = DSML_COMMAND.findall(response.get('content', '') or '')
            if len(commands) != 1 or not commands[0].strip():
                raise
            self._log('dsml_salvaged', chars=len(commands[0]))
            return {'action': commands[0].strip(), **response}

    @staticmethod
    def _marked(output: dict) -> bool:
        lines = output.get('output', '').lstrip().splitlines()
        return bool(lines) and lines[0].strip() in MARKERS and output.get('returncode', 0) == 0

    def execute_action(self, action: dict) -> dict:
        command = action['action']
        if getattr(self.env, 'literal_policy', None) is not None and (
                command == 'ce-edit' or command.startswith('ce-edit ')):
            before = self.env.candidate_checks.previous_source
            output = self.env.execute(command, finish_reason=action.get('finish_reason'))
            if self.ce_retrieval_active and self.env.candidate_checks.previous_source != before:
                self._end_initial_retrieval('candidate_changed')
            return {**output, 'action': command}
        if not self.ce.any_mechanism:
            if not self.ce_retrieval_active:
                return super().execute_action(action)
            # The existing parser has already accepted the single action. Shell
            # syntax is not a reliable way to classify whether it edits source.
            command = action['action']
            is_m2 = command == M2_PREFIX or command.startswith(M2_PREFIX + ' ')
            preamble = action['content'].split('```', 1)[0]
            if not is_m2 and re.search(r'^THOUGHT:[ \t]*EDIT\b', preamble, re.M):
                self._end_initial_retrieval('declared_edit')
                return super().execute_action(action)
            checks = self.env.candidate_checks
            before = checks.previous_source
            try:
                return super().execute_action(action)
            finally:
                if checks.previous_source != before:
                    self._end_initial_retrieval('candidate_changed')
        command = action['action']
        self.ce_steps += 1
        if 'ce-probe' in command:
            self.ce_probe_calls += 1
        self._write('budget.json', {'elapsed': round(self.elapsed(), 1), 'n_calls': self.model.n_calls,
                                    'probe_calls': self.ce_probe_calls, 'steps': self.ce_steps})
        if self.ce.stop_rule and time.time() - self.started() >= self.ce.force_fraction * self.ce.wall_seconds:
            self._force_submit(f'WALL_{int(self.ce.force_fraction * 100)}')
        if self.ce.stop_rule and self.token_pressure():
            self._force_submit('TOKEN_BUDGET')
        timeout = None
        if self.ce.stop_rule:
            # Leave room to restore and export before the supervisor's wall-clock stop.
            limit = self.remaining() - 90
            default = self.ce_tool_timeout if CHECKED_COMMAND.search(command) or 'ce-' in command else \
                getattr(self.env.config, 'timeout', 120)
            if limit < default:
                timeout = max(15, int(limit))
        try:
            output = self.env.execute(command, timeout=timeout) if timeout else self.env.execute(command)
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            text = exc.output.decode('utf-8', errors='replace') if getattr(exc, 'output', None) else ''
            if self.ce.checkpoint:
                self._checkpoint(command)
            raise ExecutionTimeoutError(self.render_template(self.config.timeout_template, action=action, output=text))
        if (self.ce_state / 'calibration-in-progress.json').exists():
            self._log('resume_calibration', output=self._run('ce-rollback --resume-calibration', 120)['output'][-300:])
        previous = self.ce_last_tree
        tree = self._checkpoint(command) if self.ce.checkpoint else None
        if tree:
            self._record_public(tree, command, output)
            if tree != previous and self.ce.graph and self.ce.linkers:
                note = self._auto_graph(previous, tree)
                if note:
                    output = {**output, 'output': output.get('output', '') + '\n' + note}
        if self.ce.attribution and output.get('returncode', 0) != 0 and CHECKED_COMMAND.search(command):
            rows = attribution.attribute(output.get('output', ''), self._read('graph.json', None),
                                         self._read('probes.json', []))
            if rows:
                note = attribution.render(rows)
                output = {**output, 'output': output.get('output', '') + '\n' + note}
                self._log('attribution', rows=attribution.to_json(rows))
        if self.ce_behavior is not None and tree and not self._marked(output):
            # A submission is recognised first; behaviour notes never precede the marker line.
            note = self.ce_behavior.after_action(command, output, previous, tree)
            if note:
                output = {**output, 'output': output.get('output', '') + '\n' + note}
        self.has_finished(output)
        return output | {'action': command}

    def has_finished(self, output: dict):
        lines = output.get('output', '').lstrip().splitlines(keepends=True)
        marked = bool(lines) and lines[0].strip() in MARKERS and output.get('returncode', 0) == 0
        review = getattr(self.env, 'submit_review', None)
        if marked and review is not None:
            text = review.before_submit(self.env.investigation_budget()[0], self.model.deadline - time.monotonic())
            if text:
                self._log('submit_review')
                raise SubmitBlocked(text)
        if marked and self.ce_behavior is not None:
            reminder = self.ce_behavior.before_submit(self.ce_last_tree)
            if reminder:
                self._log('behavior_submit_reminder')
                raise SubmitBlocked(reminder)
        if not marked or not self.ce.stop_rule:
            return super().has_finished(output)
        submission = ''.join(lines[1:])
        result = self._run('ce-submit --check --json', max(60, min(self.remaining() - 60, 2 * self.ce_tool_timeout)))
        match = SUBMIT_JSON.search(result.get('output', ''))
        if not match:
            # A broken check must not trap the run: submit and keep the evidence.
            self._log('submit_check_unavailable', output=result.get('output', '')[-600:])
            raise Submitted(submission)
        value = json.loads(match.group(1))
        self._log('submit_check', passed=value['passed'], unmet=value['unmet'])
        if value['passed']:
            raise Submitted(submission)
        signature = json.dumps(sorted((u['kind'], u['id']) for u in value['unmet']))
        if signature == self.ce_last_unmet:
            self._force_submit('REPEATED_UNMET')
        self.ce_last_unmet = signature
        items = '\n'.join(f"- [{u['kind']}] {u['id']}: {u['detail']}" for u in value['unmet'][:20])
        notes = '\n'.join(value.get('notes', []))
        raise SubmitBlocked(
            'Submission not accepted yet: the stop rule found unmet items.\n' + items +
            (('\nNotes:\n' + notes) if notes else '') +
            '\nFix them and submit again. If an item cannot be met, explain why in your reasoning; submitting again '
            'with the same unmet items submits the best candidate as is.')
