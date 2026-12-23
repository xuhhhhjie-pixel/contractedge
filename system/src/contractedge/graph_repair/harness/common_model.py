"""Formal Live model adapter using the shared request and settlement path."""
from contextlib import contextmanager, suppress
from dataclasses import asdict, replace
from http.client import HTTPConnection, HTTPException
import hashlib
import math
import os
import socket
import threading
import time
from urllib.parse import urlsplit

from minisweagent.agents.default import TerminatingException

from contractedge.experiments.conditional_capacity import preflight
from contractedge.experiments.m1 import AuditedProvider, RecordedResponse
from contractedge.graph_repair.harness import rerun_standard
from contractedge.graph_repair.harness.common_paid import durable_json
from contractedge.graph_repair.state import append_jsonl, write_json
from contractedge.model.admission import context_fits
from contractedge.model.budget import BudgetExceeded, BudgetedProvider
from contractedge.model.money import MoneyBudget
from contractedge.model.provider import ModelRequest, OpenAICompatibleProvider
from contractedge.tokenizers import utf8_byte_token_bound


class BudgetStop(TerminatingException):
    """No further agent actions fit the common run budget."""


class ProviderStop(TerminatingException):
    """The current response could not authorize another action."""


class LiveText:
    """Use the existing single Bash action protocol in either transport mode."""

    def _format(self, request):
        if request.prompt_version == 'contractedge-m1-evidence-role-v1':
            return super()._format(request)
        if request.output_schema is not None:
            raise ValueError('The Live text protocol cannot enforce a JSON schema')
        _, metadata, _ = super()._format(request)
        metadata.update(output_mode_requested='text', output_mode_effective='text')
        return None, metadata, None


class LocalChatProvider(LiveText, OpenAICompatibleProvider):
    """One direct loopback HTTP exchange with a single absolute deadline."""

    def __init__(self, endpoint, trace, action_deadline, **options):
        url = urlsplit(endpoint)
        if (url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port
                or url.netloc != f'127.0.0.1:{url.port}' or url.path != '/v1' or url.query or url.fragment):
            raise ValueError('The formal local transport requires http://127.0.0.1:PORT/v1')
        self.port = url.port
        self.trace = trace
        self.action_deadline = action_deadline
        super().__init__(endpoint, '', model_identity_policy='require_match', **options)

    def _api_key(self):
        return 'contractedge-local-only'

    @contextmanager
    def _open_request(self, request, timeout):
        start = time.monotonic()
        deadline = min(start + timeout, self.action_deadline)
        timeout = deadline - start
        record = {'start_monotonic': start, 'deadline_monotonic': deadline, 'timeout_seconds': timeout}
        if timeout <= 0:
            raise TimeoutError('Local model request deadline expired before connecting')
        append_jsonl(self.trace, {**record, 'event': 'transport_entered'})
        client = HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        response = timer = None
        expired = threading.Event()
        try:
            client.connect()
            sock = client.sock

            def abort():
                expired.set()
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Local model request deadline expired')
            timer = threading.Timer(remaining, abort)
            timer.daemon = True
            timer.start()
            client.request(request.get_method(), '/v1/chat/completions', request.data,
                           dict(request.header_items()))
            response = client.getresponse()
            record['http_status'] = response.status
            if response.status != 200:
                raise HTTPException(f'Local model HTTP status {response.status}')
            yield response
            if expired.is_set() or time.monotonic() >= deadline:
                raise TimeoutError('Local model request deadline expired')
        except (OSError, HTTPException, ValueError) as exc:
            if expired.is_set() or isinstance(exc, socket.timeout):
                record['error'] = 'TimeoutError'
                raise TimeoutError('Local model request deadline expired') from exc
            record['error'] = type(exc).__name__
            raise
        finally:
            if timer is not None:
                timer.cancel()
            if response is not None:
                response.close()
            client.close()
            append_jsonl(self.trace, {**record, 'event': 'transport_ended', 'end_monotonic': time.monotonic()})


class DurableResponse(RecordedResponse):
    def read(self, size=None):
        block = super().read(size)
        os.fsync(self.stream.fileno())
        return block


class OfficialLiveProvider(LiveText, AuditedProvider):
    """Reuse the qualified HTTP reader and money settlement with native Live text."""

    def __init__(self, profile, endpoint, money, *, binding=None, fixture=False):
        if fixture == (binding is not None):
            raise ValueError('Use either a local transport fixture or a bound paid run')
        super().__init__({'request_seconds': profile['model']['request_seconds']},
                         endpoint, 'fixture' if fixture else 'paid', money)
        self.binding = binding
        self.endpoint = endpoint
        self.entered = 0

    def _api_key(self):
        return self.binding.credential() if self.binding else super()._api_key()

    @contextmanager
    def _open_request(self, request, timeout):
        expected = self.endpoint + '/chat/completions'
        if request.full_url != expected:
            raise ValueError('Prepared request targets an unexpected endpoint')
        began = time.monotonic()
        details = {'expected_url': expected, 'start_monotonic': began, 'timeout_seconds': timeout,
                   'mode': self.mode, 'body_sha256': hashlib.sha256(request.data).hexdigest(),
                   'final_url': None, 'headers': None}
        durable_json(self.slot / 'transport_entry.json', details)
        self.entered += 1
        try:
            with super()._open_request(request, timeout) as audited:
                details['final_url'] = audited.geturl()
                details['headers'] = {k: audited.headers.get(k) for k in (
                    'Content-Type','Content-Encoding','Transfer-Encoding','Content-Length','x-request-id')}
                if details['final_url'] != expected:
                    raise ValueError('Unexpected response URL')
                yield DurableResponse(audited.response, audited.stream)
            if time.monotonic() - began >= timeout:
                raise TimeoutError('The audited Live response exceeded its request deadline')
        finally:
            raw = self.slot / 'response.body'
            if raw.is_file():
                with raw.open('rb') as body:
                    os.fsync(body.fileno())
                    details['response_sha256'] = hashlib.sha256(body.read()).hexdigest()
                details['response_bytes'] = raw.stat().st_size
            durable_json(self.slot / 'transport_result.json',
                         {**details, 'elapsed_seconds': time.monotonic() - began})


class LiveModel:
    """Map the existing Agent model protocol to the shared budgeted provider."""

    def __init__(self, profile, endpoint, out, action_deadline, *, binding=None, transport_fixture=False):
        self.profile = profile
        self.out = out
        self.deadline = action_deadline
        model = profile['model']
        pricing = profile['pricing']
        self.registered_capacity = profile.get('request_capacity')
        paid = pricing['usage_kind'] == 'PROVIDER_REPORTED'
        if paid != (binding is not None) or (transport_fixture and paid):
            raise ValueError('The accounting identity and transport binding disagree')
        self.binding = binding
        self.audited = paid or transport_fixture
        self.journal = durable_json if self.audited else write_json
        self.standard = rerun_standard.enabled(profile)
        # Usage anchor of the main Live conversation: messages covered by the
        # last response's usage, and that usage's prompt + completion tokens.
        self.anchor = None
        self.money = MoneyBudget(out / 'money.json', model=model['id'], limit_cny=pricing['limit_cny'],
                                 input_cny_per_million=pricing['input_cny_per_million'],
                                 output_cny_per_million=pricing['output_cny_per_million'],
                                 cache_hit_cny_per_million=pricing.get('cache_hit_cny_per_million')
                                 if self.standard else None)
        if self.audited:
            self.attempts = out / 'provider-attempts'
            self.attempts.mkdir(mode=0o700)
            provider = OfficialLiveProvider(profile, endpoint, self.money, binding=binding, fixture=transport_fixture)
        else:
            provider = LocalChatProvider(endpoint, out / 'transport.jsonl', action_deadline,
                                         timeout_seconds=model['request_seconds'], money_budget=self.money)
        self.provider = provider
        limits = profile['budget']
        self.budget = BudgetedProvider(
            provider, utf8_byte_token_bound, max_tokens=limits['tokens'], max_calls=limits['calls'],
            max_seconds=max(0.001, action_deadline - time.monotonic()),
            reconcile_observed_input=True, reconcile_observed_output=True,
            on_update=lambda calls: self.journal(out / 'requests.json', calls),
        )
        self.journal(out / 'requests.json', [])

    @property
    def n_calls(self):
        return len(self.budget.calls)

    @property
    def cost(self):
        return self.money.summary()['committed_micro_cny'] / 1_000_000

    def get_template_vars(self):
        return {'n_model_calls': self.n_calls, 'model_cost': self.cost}

    def check_capacity(self, quote, *, record=True):
        if self.registered_capacity is None:
            return
        monetary = self.money.summary()
        available = monetary['limit_micro_cny'] - monetary['committed_micro_cny']
        price = self.profile['pricing']
        capacity = preflight(quote, **self.registered_capacity, remaining_authorization_micro_cny=available,
                             input_cny_per_million=price['input_cny_per_million'],
                             output_cny_per_million=price['output_cny_per_million'])
        if record:
            append_jsonl(self.out / 'capacity.jsonl', {**asdict(capacity),
                         'action_seconds_left': self.deadline-time.monotonic(),
                         'delivery_reserve_seconds': self.profile['budget']['finalization_seconds']})
        if capacity.rejections:
            raise BudgetExceeded('Live request capacity refusal: ' + ', '.join(capacity.rejections))

    def request_for(self, messages):
        # Agent messages carry local timestamps. Only the chat wire fields go out.
        wire_messages = tuple({key: message[key] for key in ('role', 'content')} for message in messages)
        model = self.profile['model']
        return ModelRequest(model['id'], 'common-live-v1', wire_messages, model['max_output_tokens'],
                            model['temperature'], thinking=model.get('thinking'),
                            metadata={'action_deadline_monotonic': self.deadline})

    def admit_preview(self, messages):
        request = self.request_for(messages)
        quote = self.budget.quote_request(request)
        if self.standard and self.measured_density:
            tokens = min(self.anchored_estimate(request)[0], quote.input_tokens)
            quote = replace(quote, input_tokens=tokens, total_tokens=tokens + quote.output_tokens)
        self.budget.require_admission(quote, deadline=self.deadline)
        self.check_capacity(quote, record=False)

    # Per-message framing allowance for the anchored estimate (role and
    # separators); deliberately generous.
    MESSAGE_OVERHEAD_TOKENS = 16

    def anchored_estimate(self, request):
        """Rerun standard: usage-anchored input estimate for the main conversation.

        Returns (estimate, method). The base is the last response's reported
        prompt + completion tokens when the new request only appends to the
        anchored messages and reply; otherwise every message is estimated at
        one token per UTF-8 byte.
        """
        messages = request.messages
        full = sum(len(m['content'].encode('utf-8')) + self.MESSAGE_OVERHEAD_TOKENS for m in messages)
        anchor = self.anchor
        if anchor is not None:
            covered, reply, tokens = anchor
            n = len(covered)
            if (len(messages) > n and tuple(messages[:n]) == covered
                    and messages[n].get('role') == 'assistant' and messages[n].get('content') == reply):
                tail = messages[n + 1:]
                return tokens + sum(len(m['content'].encode('utf-8')) + self.MESSAGE_OVERHEAD_TOKENS
                                    for m in tail), 'USAGE_ANCHORED'
            if getattr(self, 'measured_density', False):
                size = sum(len(m['content'].encode('utf-8')) for m in covered) + len(reply.encode('utf-8'))
                if size:
                    return min(full, math.ceil(full * tokens / size * self.DENSITY_MARGIN)), 'MEASURED_DENSITY'
        return full, 'FULL_BYTE_BOUND'

    # investigation-window-v14: after folding or trimming, price the changed history by the tokens per byte
    # measured on the last request, with a margin. Off for every other version and for the ordinary arm.
    measured_density = False
    DENSITY_MARGIN = 1.3

    def measured_tokens(self, messages):
        """Size of the next request, for observation pages and notes. Admission makes its own estimate."""
        return self.anchored_estimate(self.request_for(messages))[0]

    def query(self, messages, **kwargs):
        request = self.request_for(messages)
        response = self._query_request(request, main_session=True)
        reply = {'content': response.content}
        if 'research_fusion' in self.profile:
            reply['finish_reason'] = response.metadata.get('finish_reason')
        return reply

    def query_stage(self, request, context_ceiling):
        request = replace(request, metadata={**request.metadata, 'action_deadline_monotonic': self.deadline})
        return self._query_request(request, context_ceiling=context_ceiling)

    def _query_request(self, request, *, context_ceiling=None, main_session=False):
        estimate = None
        try:
            quote = self.budget.quote_request(request)
            if self.standard:
                # Context and cumulative-token admission use the anchored
                # estimate. Stage calls of other sessions keep the full bound.
                estimate, method = (self.anchored_estimate(request) if main_session
                                    else (quote.input_tokens, 'FULL_BYTE_BOUND'))
                estimate = min(estimate, quote.input_tokens)
                quote = replace(quote, input_tokens=estimate, total_tokens=estimate + quote.output_tokens)
                estimate = {'input_tokens_estimated': estimate, 'estimate_method': method,
                            'byte_bound_input_tokens': quote._inner_quote.input_tokens}
            if (self.binding is not None and not self.n_calls and self.binding.initial_request_sha256
                    and hashlib.sha256(quote.prepared.body).hexdigest() != self.binding.initial_request_sha256):
                raise ProviderStop('The first Live request differs from its frozen identity')
            try:
                self.budget.require_admission(quote, deadline=self.deadline)
                self.check_capacity(quote)
                if context_ceiling is not None and not context_fits(quote, context_ceiling, context_ceiling):
                    raise BudgetExceeded('M1 staged context capacity refusal')
            except BudgetExceeded as exc:
                write_json(self.out / 'admission_stop.json', {
                    'state': 'not_sent', 'reason': str(exc), 'input_tokens': quote.input_tokens,
                    'output_tokens': quote.output_tokens, 'deadline_monotonic': self.deadline,
                    'request_digest': quote.request_digest,
                })
                raise
            if self.audited:
                slot = self.attempts / f'{self.n_calls + 1:02d}'
                slot.mkdir(mode=0o700)
                parent = os.open(self.attempts, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
                self.provider.slot = slot
                with (slot / 'request.body').open('xb') as wire:
                    wire.write(quote.prepared.body)
                    wire.flush()
                    os.fsync(wire.fileno())
                self.journal(slot / 'attempt.json', {'sequence': self.n_calls+1,
                    'mode': self.provider.mode, 'request_digest': quote.request_digest,
                    'body_sha256': hashlib.sha256(quote.prepared.body).hexdigest()})
            response = self.budget.complete_quoted(request, quote)
        except BudgetExceeded as exc:
            raise BudgetStop(str(exc)) from exc
        except ProviderStop:
            raise
        except Exception as exc:
            raise ProviderStop(f'{type(exc).__name__}: model response unavailable') from exc
        usage = response.metadata.get('usage')
        if not isinstance(usage, dict) or any(type(usage.get(key)) is not int or usage[key] < 0
                                               for key in ('prompt_tokens', 'completion_tokens')):
            write_json(self.out / 'provider_stop.json', {'reason': 'UNKNOWN_USAGE_RESERVATION_RETAINED',
                                                        'request_digest': quote.request_digest})
            raise ProviderStop('Response usage unknown; reservation retained and further actions closed')
        if usage['prompt_tokens'] > len(quote.prepared.body) + 1024 or usage['completion_tokens'] > quote.output_tokens:
            write_json(self.out / 'provider_stop.json', {'reason': 'PROVIDER_USAGE_EXCEEDS_RESERVATION',
                                                        'request_digest': quote.request_digest})
            raise ProviderStop('Reported usage exceeded the reservation')
        if not response.content.strip():
            raise ProviderStop('Empty local model response')
        if self.standard:
            metadata = response.metadata
            if main_session:
                self.anchor = (tuple(request.messages), response.content,
                               usage['prompt_tokens'] + usage['completion_tokens'])
            append_jsonl(self.out / 'request_audit.jsonl', {
                'sequence': self.n_calls, 'main_session': main_session,
                'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'request_id': metadata.get('request_id'), 'model': metadata.get('response_model', metadata.get('model')),
                'system_fingerprint': metadata.get('system_fingerprint'),
                'finish_reason': metadata.get('finish_reason'),
                'usage': {k: usage.get(k) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens',
                                                    'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens')},
                **(estimate or {}),
                'estimate_minus_actual': (estimate['input_tokens_estimated'] - usage['prompt_tokens']
                                          if estimate else None),
                'reserved_tokens_after': self.budget.reserved_tokens,
            })
        return response
