"""Optional research-only presentation of controller-held investigation receipts."""
from hashlib import sha256
import json
import re

from contractedge.retrieval import live_source

FIELD = 'research_investigation'
VERSION = 'investigation-window-v1'
EFFICIENT = 'investigation-window-v2'
ADAPTIVE = 'investigation-window-v3'
RECOVERY = 'investigation-window-v7'
EVIDENCE = 'investigation-window-v8'
FOLDED = 'investigation-window-v9'
REVISIT = 'investigation-window-v10'
GROUNDED = 'investigation-window-v11'
REVIEWED = 'investigation-window-v12'
# The method of v12 with context space counted in measured tokens. v13 was never released.
MEASURED = 'investigation-window-v14'
REVIEW_VERSIONS = (REVIEWED, MEASURED)
GROUNDED_VERSIONS = (GROUNDED, *REVIEW_VERSIONS)
EVIDENCE_VERSIONS = (EVIDENCE, FOLDED, REVISIT, *GROUNDED_VERSIONS)
RECOVERIES = (RECOVERY, *EVIDENCE_VERSIONS)
ADAPTIVE_VERSIONS = (ADAPTIVE, *RECOVERIES)
VERSIONS = (VERSION, EFFICIENT, *ADAPTIVE_VERSIONS)
PUBLIC_WIRE_BYTES = 3072
PUBLIC_TAIL = 320
PAGE = live_source.READ_PRESENTATION_BYTES
WIDE_PAGE = live_source.WIDE_PRESENTATION_BYTES
COMMAND = 'ce-page'
BYTES_PER_TOKEN = 3  # Low for source text, so the space is not overstated.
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


GROUNDED_GUIDE = (
    '\n\nEach reply costs one turn, so combine independent lookups in one Bash command (several greps or sed -n ranges '
    'joined with ;). Bash starts in /testbed, the repository root. One observation shows up to about 8 kB. Trace the changed case and its control, then make a minimal '
    'complete ce-edit with unique anchors as soon as the cause is clear. The controller checks every applied edit and you can '
    'revise it. Review the diff once against each part of the task, then submit. '
    'Use ce-page alone for omitted shell or log bytes, or ce-m2 with next_read for source.'
)


def validate(profile):
    if FIELD not in profile:
        return
    if (profile[FIELD] not in VERSIONS or profile.get('fusion_pair', {}).get('arm') != 'RESEARCH'
            or not profile.get('research_fusion') or not profile.get('round_unit')
            or live_source.READ_PRESENTATION_FIELD in profile):
        raise ValueError('Investigation windows require a new ordered RESEARCH profile')


def conversation(live, profile):
    """The messages the space is measured on. v14 measures what the next request really sends."""
    return live.request_view() if profile.get(FIELD) == MEASURED else live.messages


def budget_before_observation(model, messages):
    # No provider preparation, reservation or additional request. The actual
    # admission check includes the forthcoming observation and all wire overhead.
    profile = model.profile
    available = profile['request_capacity']['context_limit'] - profile['model']['max_output_tokens']
    if profile.get(FIELD) == MEASURED:
        # The limit is in tokens. Subtract tokens first, then express the rest in bytes.
        return (max(0, profile['budget']['calls'] - model.n_calls),
                BYTES_PER_TOKEN * max(0, available - model.measured_tokens(messages)))
    return (max(0, profile['budget']['calls'] - model.n_calls),
            max(0, available - sum(len(m['content'].encode()) for m in messages)))


def usage_pressure(model):
    """A warning from the latest settled Live usage; never an admission rule."""
    anchor = getattr(model, 'anchor', None)
    if not anchor:
        return None
    remaining = model.budget.max_tokens - model.budget.reserved_tokens
    last = anchor[2]
    output = model.profile['model']['max_output_tokens']
    if type(last) is int and last > 0 and 0 < remaining < 7 * (last + output):
        return {'remaining': remaining, 'last_total': last, 'max_output': output}
    return None


def budget_note(calls, space):
    hint = ' Prioritize the patch and verification.' if calls <= 4 or space < 16000 else ''
    return f'Calls left including next: {calls}. Context bytes before this observation: {space}.{hint}'


NOTE_TEMPLATE = """
{% if output.investigation_budget is defined %}
<investigation_budget>{{ output.investigation_budget }}</investigation_budget>
{% endif %}"""


def search_view(response, page=PAGE):
    """Keep native cursors and scope. Defer only an attached large declaration."""
    material = response.get('material')
    if (response.get('op') != 'find' or not material or 'text' not in material
            or len(live_source.encode(response).encode()) <= page):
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


class Window:
    """Index only paged actions in this run's private append-only tool journal."""

    def __init__(self, journal, *, efficient=False, adaptive=False, wide=False):
        self.journal = journal
        self.refs = {}
        self.efficient = efficient or adaptive
        self.adaptive = adaptive
        self.page = WIDE_PAGE if wide else PAGE
        self.shown = {}
        self.has_edit = False
        self.prompts = set()
        self.recent = {}

    def edited(self):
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
        if self.adaptive and space < 36000:
            return 3000
        return self.page if space >= 60000 else PAGE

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
        view = public_view(raw, key, start) if public else shell_view(raw, key, start, limit=self.page)
        return {'output': view, 'returncode': 0}
