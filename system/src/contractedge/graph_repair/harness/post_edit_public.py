"""Single-shot public bridge attached to a successfully changed literal edit."""
import hashlib
import json
import os
from pathlib import Path
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import frozen_scratch
from contractedge.execution.process_receipt import write_receipt
from contractedge.graph_repair.state import append_jsonl
from contractedge.model.budget import BudgetExceeded
from contractedge.source.snapshot import compute_snapshot


COMPLETE = frozenset({'EXECUTION_PASS', 'EXECUTION_FAILED'})
START = Path('launcher/process-started.json')
FEEDBACK_LABEL = 'Controller-initiated public bridge observation:\n'


def admission_reason(*, calls_left, seconds_left, public_seconds, request_seconds, shell_seconds):
    if calls_left < 3:
        return 'REQUEST_RESERVE'
    if seconds_left < public_seconds + 60 + 3 * request_seconds + 2 * shell_seconds:
        return 'TIME_RESERVE'
    return None


def follow_up_seconds(limit):
    """Keep time for the next turns, not for every one of them to hit its own timeout."""
    return min(limit, 60)


def claim_intent(path, record):
    """Commit an intent before dispatch. A partial intent also closes the slot."""
    try:
        stream = path.open('xb')
    except FileExistsError:
        return False
    with stream:
        stream.write(json.dumps(record, sort_keys=True).encode() + b'\n')
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    return True


class PostEditPublic:
    def __init__(self, env, model, profile, resource_check, quote_feedback):
        self.env = env
        self.model = model
        self.profile = profile
        self.resource_check = resource_check
        self.quote_feedback = quote_feedback
        self.out = env.out
        self.intent = self.out / 'automatic-public-intent.json'
        from contractedge.graph_repair.harness import post_edit_public_pair as post
        self.repeat = profile.get(post.OPTION) in post.REPEAT_POLICIES
        self.suffix = ''
        self.check_identity = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()

    def event(self, status, **details):
        append_jsonl(self.out / 'automatic-public-events.jsonl', {
            'status': status, 'at_monotonic': time.monotonic(),
            'tool_sequence': self.env.tool_count, 'check_identity': self.check_identity, **details,
        })

    def record_explicit(self, output, result, *, started):
        path = output / 'observation.json'
        receipt = result['public_execution_receipt']
        self.event('EXPLICIT_COMPLETED', started=(output / START).is_file(),
                   seconds=time.monotonic()-started, snapshot_id=receipt['snapshot_id'])
        if receipt['execution_status'] in COMPLETE and (output / START).is_file():
            write_receipt(output / 'explicit-complete.json', {
                'check_identity': self.check_identity, 'snapshot_id': receipt['snapshot_id'],
                'observation_sha256': file_sha(path), 'start_sha256': file_sha(output / START),
            })

    def equivalent_observation(self, snapshot):
        for evidence in (self.out / 'public-checks').glob('*/explicit-complete.json'):
            binding = json.loads(evidence.read_bytes())
            if binding['check_identity'] != self.check_identity or binding['snapshot_id'] != snapshot:
                continue
            path = evidence.with_name('observation.json')
            started = evidence.parent / START
            if (file_sha(path) != binding['observation_sha256']
                    or file_sha(started) != binding['start_sha256']):
                raise ValueError('Previous explicit public evidence changed')
            receipt = json.loads(path.read_bytes())
            if (receipt['status'] not in COMPLETE or receipt['launcher']['timed_out']
                    or receipt['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
                    or receipt['snapshot_id'] != snapshot):
                raise ValueError('Invalid previous explicit public evidence')
            self.env.public_execution_receipt(path.parent, receipt)
            return path
        return None

    def after_edit(self, verdict, output):
        snapshot = verdict['candidate_snapshot']
        if not self.env.candidate_paused or compute_snapshot(self.env.source).snapshot_id != snapshot:
            raise ValueError('Automatic public validation candidate or writer identity differs')
        if snapshot == verdict['before_snapshot']:
            return None
        if self.repeat and not self.suffix and (self.out / 'automatic-public-complete.json').is_file():
            # The first run closed. A later candidate may use the second and last slot.
            if json.loads(self.intent.read_bytes())['snapshot_id'] != snapshot:
                self.suffix = '-2'
                self.intent = self.out / 'automatic-public-intent-2.json'
        if self.intent.exists():
            old = json.loads(self.intent.read_bytes())['snapshot_id']
            self.event('NOT_RUN', reason='INTENT_ALREADY_RECORDED', snapshot_id=snapshot,
                       prior_snapshot_id=old, prior_feedback_stale=(old != snapshot))
            return None

        def reserve():
            return self.profile['budget']['calls'] - self.model.n_calls, self.env.action_deadline - time.monotonic()

        def gate(calls, seconds):
            tools = self.profile['tools']
            request, shell = self.profile['model']['request_seconds'], tools['shell_seconds']
            if self.repeat:
                request, shell = follow_up_seconds(request), follow_up_seconds(shell)
            return admission_reason(calls_left=calls, seconds_left=seconds, public_seconds=tools['public_seconds'],
                request_seconds=request, shell_seconds=shell)

        calls, seconds = reserve()
        reason = gate(calls, seconds)
        evidence = None
        if reason is None:
            evidence = self.equivalent_observation(snapshot)
            if evidence:
                reason = 'SAME_CHECK_ALREADY_OBSERVED'
        if reason is None:
            try:
                resources = self.resource_check()
            except frozen_scratch.InsufficientCapacity as failure:
                self.event('CAPACITY_SHORTFALL', snapshot_id=snapshot, detail=str(failure))
                reason = 'RESOURCE_RESERVE'
        if reason is None:
            try:
                self.quote_feedback(output, snapshot)
            except BudgetExceeded:
                reason = 'NEXT_REQUEST_CAPACITY'
        calls, seconds = reserve()
        reason = reason or gate(calls, seconds)
        details = {'snapshot_id': snapshot, 'requests_left': calls, 'action_seconds_left': seconds}
        if reason is not None:
            self.event('NOT_RUN', reason=reason, **details,
                       **({'reused_observation': str(evidence), 'observation_sha256': file_sha(evidence)}
                          if evidence else {}))
            return None

        directory = self.out / 'public-checks' / str(self.env.tool_count)
        binding = {**details, 'case_id': self.env.case_id, 'check_identity': self.check_identity,
                   'tool_sequence': self.env.tool_count, 'observation': str(directory / 'observation.json'),
                   'resources': resources}
        if not claim_intent(self.intent, binding):
            self.event('NOT_RUN', reason='INTENT_ALREADY_RECORDED', **details)
            return None
        started = time.monotonic()
        closed = False
        try:
            result = self.env.public_check(directory, started + self.env.public_seconds, already_paused=True)
            if not (directory / START).is_file():
                raise ValueError('Automatic public validation has no launch receipt')
            closed = True
        finally:
            self.event('RUN_CLOSED' if closed else 'RUN_INTERRUPTED',
                       started=(directory / START).is_file(), seconds=time.monotonic()-started, **details)
        write_receipt(self.out / f'automatic-public-complete{self.suffix}.json', {
            **binding, 'observation_sha256': file_sha(directory / 'observation.json'),
            'start_sha256': file_sha(directory / START),
        })
        return result

    def rendered_feedback(self, content):
        write_receipt(self.out / f'automatic-public-projection{self.suffix}.json', {
            'next_request': self.model.n_calls + 1,
            'content_sha256': hashlib.sha256(content.encode()).hexdigest(),
        })

    def delivery(self):
        for suffix in ('', '-2') if self.repeat else ('',):
            self._delivery(suffix)

    def _delivery(self, suffix):
        projection = self.out / f'automatic-public-projection{suffix}.json'
        if not projection.is_file():
            return
        record = json.loads(projection.read_bytes())
        attempt = self.out / 'provider-attempts' / f"{record['next_request']:02d}"
        body_path = attempt / 'request.body'
        transport = attempt / 'transport_entry.json'
        response = attempt / 'transport_result.json'
        receipt = {**record, 'state': 'PERSISTED_ONLY'}
        if body_path.is_file() and transport.is_file():
            body = body_path.read_bytes()
            digest = hashlib.sha256(body).hexdigest()
            if (json.loads(transport.read_bytes())['body_sha256'] == digest
                    and any(m['role'] == 'user' and hashlib.sha256(m['content'].encode()).hexdigest()
                            == record['content_sha256'] for m in json.loads(body)['messages'])):
                confirmed = response.is_file() and bool(json.loads(response.read_bytes()).get('response_sha256'))
                receipt.update(state='RESPONSE_RECORDED' if confirmed else 'TRANSPORT_ENTERED',
                               body_sha256=digest, request=str(body_path))
        write_receipt(self.out / f'automatic-public-delivery{suffix}.json', receipt)
