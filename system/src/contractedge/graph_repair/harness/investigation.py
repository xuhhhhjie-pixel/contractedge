"""Optional research-only presentation of controller-held investigation receipts."""
from hashlib import sha256
import json
import re

from contractedge.retrieval import live_source

FIELD = 'research_investigation'
VERSION = 'investigation-window-v1'
EFFICIENT = 'investigation-window-v2'
VERSIONS = (VERSION, EFFICIENT)
PAGE = live_source.READ_PRESENTATION_BYTES
COMMAND = 'ce-page'
GUIDE = (
    '\n\nInvestigation budget: prefer targeted symbol/text searches and narrow line ranges. '
    'A declaration miss does not exclude text matches. Large shell results show head and tail. '
    'Use the exact ce-page command alone in a Bash fence for missing bytes, or ce-m2 with next_read '
    'for source. Pages cost another turn. Reserve turns for a literal edit, diagnostics and correction. '
    'A public check covers only its recorded snapshot.'
)


EFFICIENT_GUIDE = (
    '\n\nSearch narrowly. A declaration miss does not rule out text matches. '
    'Use ce-page alone for omitted shell bytes or ce-m2 with next_read for source. '
    'Each page costs a turn. Once grounded, make a minimal complete edit, preserve unrelated '
    'lines and interfaces, verify the latest diff and stop when done.'
)


def validate(profile):
    if FIELD not in profile:
        return
    if (profile[FIELD] not in VERSIONS or profile.get('fusion_pair', {}).get('arm') != 'RESEARCH'
            or not profile.get('research_fusion') or not profile.get('round_unit')
            or live_source.READ_PRESENTATION_FIELD in profile):
        raise ValueError('Investigation windows require a new ordered RESEARCH profile')


def budget_before_observation(model, messages):
    # No provider preparation, reservation or additional request. The actual
    # admission check includes the forthcoming observation and all wire overhead.
    profile = model.profile
    available = profile['request_capacity']['context_limit'] - profile['model']['max_output_tokens']
    return (max(0, profile['budget']['calls'] - model.n_calls),
            max(0, available - sum(len(m['content'].encode()) for m in messages)))


def budget_note(calls, space):
    hint = ' Prioritize the patch and verification.' if calls <= 4 or space < 16000 else ''
    return f'Calls left including next: {calls}. Context bytes before this observation: {space}.{hint}'


NOTE_TEMPLATE = """
{% if output.investigation_budget is defined %}
<investigation_budget>{{ output.investigation_budget }}</investigation_budget>
{% endif %}"""


def search_view(response):
    """Keep native cursors and scope. Defer only an attached large declaration."""
    material = response.get('material')
    if (response.get('op') != 'find' or not material or 'text' not in material
            or len(live_source.encode(response).encode()) <= PAGE):
        return response
    # A material ID and repeat flag describe the full text, never its location alone.
    view = {k: v for k, v in material.items()
            if k not in ('text', 'repeat', 'material_id', 'content_sha256')}
    view.update(complete_declaration=False, omitted_bytes=len(material['text'].encode()),
                next_read={'op': 'read', 'source': response['source'], 'path': material['path'],
                           'start': material['start_line'], 'end': material['end_line'],
                           'file_sha256': material['file_sha256']})
    return {**response, 'material': view}


def tail_text(raw):
    return raw[-640:].decode('utf-8', errors='ignore')


def part(raw, start, end, size):
    # Only a trailing incomplete character can be lost on a valid boundary.
    return raw[start:min(end, start + size)].decode('utf-8', errors='ignore')


def shell_view(raw, key, start=0, limit=PAGE):
    tail = tail_text(raw)
    stop = len(raw) - len(tail.encode())
    text = part(raw, start, stop, limit - 900)
    end = start + len(text.encode())
    more = f' Next: {COMMAND} {key} {end}' if end < stop else ''
    label = f'[Shell bytes {start}:{end} of {len(raw)}.{more}]\n'
    if start == 0:
        return label + text + f'\n[Tail bytes {stop}:{len(raw)}]\n' + tail
    return label + text


class Window:
    """Index only paged shell actions in this run's private append-only tool journal."""

    def __init__(self, journal, *, efficient=False):
        self.journal = journal
        self.refs = {}
        self.efficient = efficient
        self.shown = {}
        self.has_edit = False
        self.prompts = set()

    def edited(self):
        self.has_edit = True
        self.shown.clear()

    def note(self, record, calls, space):
        if not self.efficient:
            return budget_note(calls, space)
        # Advisory only. Never execute, deny a read, or force a submission here.
        left = max(0, space - len(record.get('model_output', record['output']).encode()))
        base = f"#{record['sequence']} calls left {calls}, pre-result {space} B."
        pressure = left < 16000
        if calls <= 2 or left < 5000:
            action = 'finish'
            hint = 'Review the diff and submit if ready. Avoid broad reads.'
        elif not self.has_edit and (calls <= 6 or pressure):
            action = 'reserve'
            hint = 'Reserve a turn for feedback. If the cause is clear, use ce-edit now.'
        elif not self.has_edit and 'reserve' not in self.prompts and (calls <= 12 or 'same_output_as' in record):
            action = 'focus'
            hint = 'If grounded, use ce-edit for the smallest complete fix. Otherwise locate one missing anchor.'
        elif self.has_edit and (calls <= 6 or pressure):
            action = 'verify'
            hint = 'Check the latest diff against the task and controls. Avoid unrelated changes.'
        else:
            return base
        if action in self.prompts or 'finish' in self.prompts:
            return base
        self.prompts.add(action)
        record['decision_hint'] = action
        return base + ' ' + hint

    def _repeat(self, record, source, raw):
        # Only successful, identical bytes on the same candidate. The shell
        # already ran. Keep the new receipt, including its original exit code.
        if not self.efficient or record.get('returncode') != 0 or len(raw) < 384:
            return None
        key = (source, record['command'], sha256(raw).digest())
        if key not in self.shown:
            self.shown[key] = record['sequence']
            return None
        record['same_output_as'] = self.shown[key]
        return f"Already shown at action {self.shown[key]} (same command, output and source)."

    def shell(self, record, source, space):
        raw = record['output'].encode()
        repeated = self._repeat(record, source, raw)
        if repeated:
            return repeated
        limit = 2000 if space < 16000 else PAGE
        if len(raw) <= limit:
            return record['output']
        digest = sha256(raw).hexdigest()
        key = f"{record['sequence']}-{digest[:16]}"
        offset = self.journal.stat().st_size if self.journal.exists() else 0
        self.refs[key] = (source, offset, digest, record['sequence'])
        record['shell_page'] = {'key': key, 'sha256': digest, 'source': source, 'bytes': len(raw)}
        return shell_view(raw, key, limit=limit)

    def read(self, command, source):
        match = re.fullmatch(r'ce-page ([1-9][0-9]*-[a-f0-9]{16}) ([0-9]{1,18})', command)
        if not match or match[1] not in self.refs:
            return {'output': 'INVALID_PAGE_REFERENCE', 'returncode': 1}
        key, start = match[1], int(match[2])
        original, offset, digest, sequence = self.refs[key]
        if original != source:
            return {'output': 'STALE_PAGE_REPEAT_ON_CURRENT_CANDIDATE', 'returncode': 1}
        with self.journal.open('rb') as stream:
            stream.seek(offset)
            row = json.loads(stream.readline())
        if not isinstance(row, dict) or not isinstance(row.get('output'), str):
            raise ValueError('Invalid investigation receipt')
        raw = row['output'].encode()
        expected = {'key': key, 'sha256': digest, 'source': original, 'bytes': len(raw)}
        if (row.get('sequence') != sequence or row.get('shell_page') != expected
                or sha256(raw).hexdigest() != digest):
            raise ValueError('Investigation receipt identity changed')
        stop = len(raw) - len(tail_text(raw).encode())
        if start >= stop or raw[start] & 0xc0 == 0x80:
            return {'output': 'INVALID_PAGE_UTF8_OFFSET', 'returncode': 1}
        return {'output': shell_view(raw, key, start), 'returncode': 0}
