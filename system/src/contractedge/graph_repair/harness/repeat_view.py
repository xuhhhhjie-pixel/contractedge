"""Optional, append-only presentation of byte-identical repeated replies.

Only the newly received assistant copy can be replaced on the next wire.
The full local conversation, each observation and each paid turn are retained.
"""
from hashlib import sha256
import json
import re

from contractedge.model.budget import BudgetExceeded


def _digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


class RepeatView:
    """Collect trusted runtime events. Never interpret text in command output as a receipt."""

    def __init__(self):
        self.pending = self.previous = self.end = self.request = self.sequence = None
        self.count = 0
        self.references = {}

    def shell(self, record, source):
        self.pending = None
        if (
            not isinstance(source, str)
            or not re.fullmatch('[0-9a-f]{64}', source)
            or any(
                k in record
                for k in (
                    'system_observation',
                    'status',
                    'literal',
                    'm2',
                    'automatic_public_output',
                    'public_execution_receipt',
                    'page_request',
                    'public_observation',
                )
            )
            or type(record.get('sequence')) is not int
            or record['sequence'] < 1
            or type(record.get('returncode')) is not int
            or not isinstance(record.get('command'), str)
            or not isinstance(record.get('output'), str)
        ):
            return
        self.pending = (
            'shell',
            (source, _digest(record['command']), record['returncode'], _digest(record['output'])),
            record['sequence'],
        )

    def rejected(self, response):
        self.pending = None
        text = response.get('content')
        if response.get('finish_reason') == 'length' and isinstance(text, str) and text.strip():
            self.pending = ('length', _digest(text), None)

    def visible(self, messages):
        """Pure projection, also used for capacity previews. Preserve roles of all original evidence."""
        result = list(messages)
        checked = {}
        for index, (first, digest, reason, marker) in self.references.items():
            # Check all intervening originals once per projection, including any
            # prior duplicates retained because the full estimate was too large.
            if index + 1 >= len(messages):
                raise ValueError('Missing repeat history')
            for i in range(checked.get(first, first), index + 1, 2):
                msg = messages[i]
                if (
                    msg.get('role') != 'assistant'
                    or msg.get('finish_reason') != reason
                    or messages[i + 1].get('role') != 'user'
                    or not isinstance(msg.get('content'), str)
                    or _digest(msg['content']) != digest
                ):
                    raise ValueError('The original and repeated assistant messages must remain identical')
            checked[first] = index + 2
            # A receipt is a controller message. Never attribute its text to the model.
            result[index] = {'role': 'user', 'content': marker}
        return result

    def prepare(self, messages, calls, preview):
        """Advance once per main query. Stage calls and quotations never advance the streak."""
        end = len(messages)
        pending, self.pending = self.pending, None
        adjacent = self.end == end - 2 and self.request == calls - 1
        self.end, self.request = end, calls
        if (
            not adjacent
            or pending is None
            or end < 2
            or messages[-2]['role'] != 'assistant'
            or messages[-1]['role'] != 'user'
        ):
            self.previous = None
            return None
        kind, proof, sequence = pending
        text = messages[-2]['content']
        reason = messages[-2].get('finish_reason')
        digest = _digest(text)
        if (
            not text.strip()
            or (kind == 'shell' and reason != 'stop')
            or (kind == 'length' and (reason != 'length' or proof != digest))
        ):
            self.previous = None
            return None
        signature = kind, proof, digest
        consecutive = sequence is None or (self.sequence is not None and self.sequence + 1 == sequence)
        self.count = self.count + 1 if self.previous == signature and consecutive else 1
        self.previous, self.sequence = signature, sequence
        if self.count < 4:
            return None
        first = calls - self.count + 1
        note = (
            'No tool ran. Return one shorter complete Bash block now.'
            if kind == 'length'
            else 'The command ran. Use a different source of evidence.'
        )
        marker = (
            f'[Controller: reply {calls} exactly repeated reply {first} ({self.count} in a row). '
            f'Duplicate text omitted. {note}]'
        )
        event = dict(
            kind=kind,
            count=self.count,
            first_request=first,
            for_request=calls + 1,
            reply_sha256=digest,
            reply_bytes=len(text.encode()),
            marker_sha256=_digest(marker),
            reference_bytes=len(marker.encode()),
            decision='KEEP_SHORT',
        )
        if event['reference_bytes'] >= event['reply_bytes'] or len(json.dumps(marker).encode()) >= len(
            json.dumps(text, ensure_ascii=False).encode()
        ):
            return event
        index = end - 2
        self.references[index] = (end - 2 * self.count, digest, reason, marker)
        try:
            # The latest response is missing on this wire. Do not reuse an old usage
            # anchor. Test the stricter full quote without reserving or dispatching.
            preview(messages)
        except BudgetExceeded:
            event['decision'] = 'KEEP_CAPACITY'
        else:
            event['decision'] = 'REFERENCE'
        finally:
            if event['decision'] != 'REFERENCE':
                del self.references[index]
        return event
