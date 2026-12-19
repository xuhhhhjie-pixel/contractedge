"""Optional research-only presentation of controller-held investigation receipts."""
from hashlib import sha256
import json
import re

from contractedge.retrieval import live_source

FIELD = 'research_investigation'
VERSION = 'investigation-window-v1'
EFFICIENT = 'investigation-window-v2'
ADAPTIVE = 'investigation-window-v3'
RECOVER = 'investigation-window-v5'
TRACE = 'investigation-window-v5-path'
RECOVERY_VERSIONS = (RECOVER, TRACE)
ADAPTIVE_VERSIONS = (ADAPTIVE, *RECOVERY_VERSIONS)
VERSIONS = (VERSION, EFFICIENT, *ADAPTIVE_VERSIONS)
PUBLIC_WIRE_BYTES = 3072
PUBLIC_TAIL = 320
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


ADAPTIVE_GUIDE = (
    '\n\nTrace change and control narrowly. Try text after a symbol miss. '
    'Use unique anchors for a minimal complete ce-edit. Review the diff and recheck. '
    'Pages cost turns. Use ce-page alone for shell/logs or ce-m2 with next_read for source.'
)


PATH_GUIDE = (
    ' Before editing, follow the production caller to the actual output. For updates, check where '
    'the current state comes from, what changes the write, and what must stay unchanged. '
    'A build cannot confirm these effects.'
)


def configure(settings, version, *, build_only=False):
    if version not in VERSIONS:
        raise ValueError('Unknown investigation window')
    if version in ADAPTIVE_VERSIONS:
        settings['action_observation_template'] = settings['action_observation_template'].replace(
            'Use this observation to check your repair hypothesis or refine the permitted implementation.', '')
        guide = ADAPTIVE_GUIDE + (PATH_GUIDE if build_only and version == TRACE else '')
    else:
        guide = EFFICIENT_GUIDE if version == EFFICIENT else GUIDE
    settings['action_observation_template'] += NOTE_TEMPLATE
    return guide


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


def index_view(response):
    """Factor repeated metadata without losing any hit, order or native continuation."""
    hits = response.get('hits')
    if (response.get('op') != 'uses' or not hits or len(hits) < 2 or 'hit_groups' in response):
        return response
    groups = []
    previous = None
    for hit in hits:
        if (set(hit) != {'path', 'file_sha256', 'parser', 'start_line', 'end_line'}
                or type(hit['start_line']) is not int or type(hit['end_line']) is not int
                or hit['start_line'] != hit['end_line']):
            return response
        shared = {k: hit[k] for k in ('path', 'file_sha256', 'parser')}
        if shared != previous:
            groups.append({**shared, 'lines': []})
            previous = shared
        groups[-1]['lines'].append(hit['start_line'])
    view = {k: v for k, v in response.items() if k != 'hits'}
    view['hit_groups'] = groups
    return view if len(live_source.encode(view).encode()) < len(live_source.encode(response).encode()) else response


def wire_bytes(text):
    return len(json.dumps(text, ensure_ascii=False).encode()) - 2


def tail_text(raw, count=640):
    return raw[-count:].decode('utf-8', errors='ignore')


def part(raw, start, end, size):
    # Only a trailing incomplete character can be lost on a valid boundary.
    return raw[start:min(end, start + size)].decode('utf-8', errors='ignore')


def shell_view(raw, key, start=0, limit=PAGE, *, public=False):
    tail = tail_text(raw, PUBLIC_TAIL if public else 640)
    stop = len(raw) - len(tail.encode())
    text = part(raw, start, stop, limit - 900)
    end = start + len(text.encode())
    more = f' Next: {COMMAND} {key} {end}' if end < stop else ''
    kind = 'Public log' if public else 'Shell'
    label = f'[{kind} bytes {start}:{end} of {len(raw)}.{more}]\n'
    if start == 0:
        return label + text + f'\n[Tail bytes {stop}:{len(raw)}]\n' + tail
    return label + text


def public_view(raw, key, start=0):
    # Bound both the UTF-8 context estimate and the escaped provider wire.
    # The first 320 tail bytes fit even at six wire bytes per character.
    limit = PUBLIC_WIRE_BYTES
    while limit > 900:
        view = shell_view(raw, key, start=start, limit=limit, public=True)
        if wire_bytes(view) <= PUBLIC_WIRE_BYTES:
            return view
        limit = 900 + (limit - 900) // 2
    raise ValueError('Public log page exceeds the reserved wire budget')


class Recovery:
    """Opt-in presentation changes only. No action synthesis, execution, history rewrite or extra call."""

    def __init__(self):
        self.rejected_at = None
        self.rejected_digest = None
        self.rejections = 0
        self.receipt = None
        self.streak = 0
        self.last_action = None
        self.cursors = {}

    def format_error(self, response, position):
        # Called only on a real rejected parse, after any enabled parser fallback.
        # The next consecutive rejection advances past the error and the reply.
        content = response.get('content')
        if response.get('finish_reason') != 'length' or not isinstance(content, str) or not content.strip():
            self.rejected_at = self.rejected_digest = None
            return ''
        digest = sha256(content.encode()).digest()
        repeated = (self.rejected_at is not None and position == self.rejected_at + 2
                    and self.rejected_digest == digest)
        self.rejections = self.rejections + 1 if repeated else 1
        self.rejected_at, self.rejected_digest = position, digest
        if self.rejections < 2:
            return ''
        return (
            f'The last {self.rejections} identical replies hit the output limit without one valid action. '
            'No tool ran on those turns. Give one short, complete step now. '
            'Use one fenced Bash block starting with ```bash and close with ``` on its own line. '
            'Split a large edit into smaller valid edits.'
        )

    def page(self, key, raw, limit):
        # Derive the offset from our own projection, never parse text from stdout.
        stop = len(raw) - len(tail_text(raw).encode())
        self.cursors[key] = len(part(raw, 0, stop, limit - 900).encode())

    def shell(self, record, source, visible, calls, space):
        sequence = record['sequence']
        raw = record['output'].encode()
        digest = sha256(raw).hexdigest()
        identity = source, sha256(record['command'].encode()).digest(), record['returncode'], digest
        if 'system_observation' in record:
            self.receipt = None
            return visible
        repeat = self.receipt == identity and self.last_action == sequence - 1
        self.streak = self.streak + 1 if repeat else 1
        self.receipt, self.last_action = identity, sequence
        if self.streak not in (3, 5, 9) or calls <= 2 or space < 8000:
            return visible
        incident = record['recovery'] = {'count': self.streak, 'kind': 'repeat', 'source': source}
        # Only an already executed successful shell command with a bound, paginated
        # original receipt can show more bytes. Never start another action here.
        if self.streak == 9 or 'same_output_as' not in record:
            return visible
        key = f"{record['same_output_as']}-{digest[:16]}"
        start = self.cursors.get(key)
        stop = len(raw) - len(tail_text(raw).encode())
        if start is None or start >= stop:
            return visible
        end = start + len(part(raw, start, stop, 1024).encode())
        view = shell_view(raw, key, start=start, limit=1924)
        if wire_bytes(view) > PAGE:
            return visible
        self.cursors[key] = end
        incident.update(kind='slice', key=key, start=start, end=end)
        return view

    @staticmethod
    def note(record, edited):
        item = record['recovery']
        prefix = f"Same command, same result {item['count']} times in a row. "
        if item['kind'] == 'slice':
            return prefix + 'Showing a later slice of this result. Use ce-page for other bytes or change the query.'
        if edited:
            return prefix + 'Inspect the current diff against the requested behavior and verify the changed path.'
        if not record['output'].strip() or record['returncode']:
            return prefix + 'Try a different scope or read a known caller. A failed search does not prove absence.'
        return prefix + 'Read a caller or consumer instead. If the change is clear, make a small ce-edit.'


class Window:
    """Index only paged actions in this run's private append-only tool journal."""

    @classmethod
    def for_version(cls, journal, version):
        if version not in VERSIONS:
            raise ValueError('Unknown investigation window')
        return cls(journal, efficient=version == EFFICIENT, adaptive=version in ADAPTIVE_VERSIONS,
                   recover=version in RECOVERY_VERSIONS)

    def __init__(self, journal, *, efficient=False, adaptive=False, recover=False):
        self.recovery = Recovery() if recover else None
        self.journal = journal
        self.refs = {}
        self.efficient = efficient or adaptive
        self.adaptive = adaptive
        self.shown = {}
        self.has_edit = False
        self.prompts = set()
        self.recent = {}

    def edited(self):
        if self.recovery:
            self.recovery = Recovery()
        self.has_edit = True
        self.shown.clear()
        self.recent.clear()

    def remember(self, response):
        """Only recall coordinates already delivered for this candidate."""
        if not self.adaptive:
            return
        source = response.get('source')
        if not isinstance(source, str) or not re.fullmatch('[0-9a-f]{64}', source):
            return
        rows = list(response.get('hits', ()))
        if response.get('status') == 'TEXT_RANGE':
            rows.append(response)
        elif response.get('material'):
            rows.append(response['material'])
        coordinates = {}
        for hit in rows:
            path, sha = hit.get('path'), hit.get('file_sha256')
            line, end = hit.get('start_line'), hit.get('end_line')
            if (not isinstance(path, str) or not re.fullmatch(r'[a-zA-Z0-9_.+/-]{1,180}', path)
                    or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)
                    or type(line) is not int or type(end) is not int or not 1 <= line <= end):
                continue
            coordinates.setdefault(path, set()).add((sha, line, end))
        for path, locations in coordinates.items():
            if len(locations) == 1:
                self.recent[source, path] = locations.pop()

    def rejection(self, record, source):
        verdict = record['literal']
        if (not self.adaptive or verdict.get('status') != 'DELIVERY_LITERAL_REJECTED'
                or verdict.get('edits_applied') is not False or not verdict.get('errors')):
            return ''
        match = re.fullmatch(
            r'MODIFY old_text must occur exactly once in the current file; change_id=[^,\n]+, '
            r'path=([^,\n]+), edit_index=[0-9]+, matches=([0-9]+)\. '
            r'Copy a unique literal anchor from current_target_files; no source was changed\.',
            verdict['errors'][0].get('problem', ''))
        if not match:
            return ''
        if match[2] != '0':
            return 'Extend old_text with adjacent unchanged lines to identify one occurrence.'
        hint = 'Check exact spacing and earlier edits in this plan.'
        location = self.recent.get((source, match[1]))
        if location:
            sha, start, end = location
            query = dict(op='read', source=source, path=match[1], file_sha256=sha,
                         start=max(1, start - 3), end=min(start + 8, end))
            suggestion = hint + ' Prior location: ce-m2 ' + live_source.encode(query)
            if len(suggestion.encode()) <= 480:
                return suggestion
        return hint

    def note(self, record, calls, space):
        if not self.efficient:
            return budget_note(calls, space)
        # Advisory only. Never execute, deny a read, or force a submission here.
        left = max(0, space - len(record.get('model_output', record['output']).encode()))
        base = f"#{record['sequence']} calls left {calls}, pre-result {space} B."
        if self.adaptive:
            base = f"#{record['sequence']} left {calls}, ~{left // 1000}kB before markup."
        if self.recovery and 'recovery' in record and calls > 2 and left >= 5000:
            return base + ' ' + self.recovery.note(record, self.has_edit)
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

    def limit(self, space):
        if space < 16000:
            return 2000
        return 3000 if self.adaptive and space < 36000 else PAGE

    def _bind(self, record, source, raw, field):
        digest = sha256(raw).hexdigest()
        key = f"{record['sequence']}-{digest[:16]}"
        offset = self.journal.stat().st_size if self.journal.exists() else 0
        self.refs[key] = (source, offset, digest, record['sequence'], field)
        meta = 'shell_page' if field == 'shell' else 'public_log_page'
        record[meta] = {'key': key, 'sha256': digest, 'source': source, 'bytes': len(raw)}
        return key

    def public(self, record, source, result, *, automatic):
        if not self.adaptive:
            return result
        text = result['output']
        if automatic:
            record['automatic_public_output'] = text
        if wire_bytes(text) <= PUBLIC_WIRE_BYTES:
            if automatic:
                return result
            # Public output can contain user-controlled strings including the
            # shell's submission sentinel. Only a shell action may submit.
            from contractedge.graph_repair.agent import ContractGraphAgent
            if not ContractGraphAgent._marked(result):
                return result
            labelled = '[Public log]\n' + text
            if wire_bytes(labelled) <= PUBLIC_WIRE_BYTES:
                record['model_output'] = labelled
                return {**result, 'output': labelled}
        raw = text.encode()
        key = self._bind(record, source, raw, 'automatic' if automatic else 'explicit')
        view = public_view(raw, key)
        record['public_log_view'] = view
        if not automatic:
            record['model_output'] = view
        return {**result, 'output': view}

    def shell(self, record, source, space):
        raw = record['output'].encode()
        repeated = self._repeat(record, source, raw)
        if repeated:
            return repeated
        limit = self.limit(space)
        if len(raw) <= limit:
            return record['output']
        key = self._bind(record, source, raw, 'shell')
        if self.recovery:
            self.recovery.page(key, raw, limit)
        return shell_view(raw, key, limit=limit)

    def read(self, command, source):
        match = re.fullmatch(r'ce-page ([1-9][0-9]*-[a-f0-9]{16}) ([0-9]{1,18})', command)
        if not match or match[1] not in self.refs:
            return {'output': 'INVALID_PAGE_REFERENCE', 'returncode': 1}
        key, start = match[1], int(match[2])
        original, offset, digest, sequence, field = self.refs[key]
        public = field != 'shell'
        output = 'automatic_public_output' if field == 'automatic' else 'output'
        meta = 'public_log_page' if public else 'shell_page'
        if original != source:
            return {'output': 'STALE_PAGE_REPEAT_ON_CURRENT_CANDIDATE', 'returncode': 1}
        with self.journal.open('rb') as stream:
            stream.seek(offset)
            row = json.loads(stream.readline())
        if not isinstance(row, dict) or not isinstance(row.get(output), str):
            raise ValueError('Invalid investigation receipt')
        raw = row[output].encode()
        expected = {'key': key, 'sha256': digest, 'source': original, 'bytes': len(raw)}
        if (row.get('sequence') != sequence or row.get(meta) != expected
                or sha256(raw).hexdigest() != digest):
            raise ValueError('Investigation receipt identity changed')
        stop = len(raw) - len(tail_text(raw, PUBLIC_TAIL if public else 640).encode())
        if start >= stop or raw[start] & 0xc0 == 0x80:
            return {'output': 'INVALID_PAGE_UTF8_OFFSET', 'returncode': 1}
        view = public_view(raw, key, start) if public else shell_view(raw, key, start)
        return {'output': view, 'returncode': 0}
