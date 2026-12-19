"""Optional research-only presentation of controller-held investigation receipts."""
from hashlib import sha256
import json
import re

from contractedge.retrieval import live_source

FIELD = 'research_investigation'
VERSION = 'investigation-window-v1'
EFFICIENT = 'investigation-window-v2'
ADAPTIVE = 'investigation-window-v3'
GUARD = 'investigation-window-v4-guard'
GUIDED = 'investigation-window-v4'
ADAPTIVE_VERSIONS = (ADAPTIVE, GUARD, GUIDED)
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


GUIDED_GUIDE = (
    '\n\nTrace the requested change to the code that produces the observable result. '
    'Confirm which caller uses the value. If a lookup stalls, change the scope or the search term. '
    'Once grounded, use unique current anchors for a minimal complete ce-edit. '
    'Before submitting, compare the latest diff with each required change and each behavior to preserve. '
    'A build alone cannot establish behavior. Pages cost turns. Use ce-page alone for shell/logs '
    'or ce-m2 with next_read for source.'
)


def retrieval_hint(response):
    """Only fixed text based on controller fields. Never turn tool output into an instruction."""
    status = response['status']
    if status == 'PATH_OUTSIDE_PUBLIC_SCOPE':
        return 'Use a repository-relative path in scope. For the repository root omit path or use ".". An empty path is invalid.'
    if status in ('PROVIDE_IDENTIFIER_OR_RECEIVER_IDENTIFIER', 'INVALID_OPERATION_OR_FIELDS',
                  'PROVIDE_ONE_SINGLE_LINE_TEXT_OR_IDENTIFIER'):
        return ('Use find with symbol, read with path/start/end, or ce-m2 {"op":"uses","text":"example-key"}. '
                'For uses choose text or symbol. Omit kind.')
    if not response.get('hits'):
        if status == 'SCAN_INCOMPLETE' and response.get('next_scan'):
            return 'Partial scan. Narrow the path or pass the returned next_scan object to ce-m2.'
        if status == 'INDEX_PAGE' and response.get('next'):
            return 'No hits on this page. Narrow the path or pass the returned next object to ce-m2.'
    return ''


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
    legacy = (max(0, profile['budget']['calls'] - model.n_calls),
              max(0, available - sum(len(m['content'].encode()) for m in messages)))
    if profile.get(FIELD) != GUIDED:
        return legacy
    # The cumulative ledger includes M1. This is a reference cost, not a quote:
    # the actual next observation, wire, money and time checks still apply.
    remaining = max(0, model.budget.max_tokens - model.budget.reserved_tokens)
    meter = {'remaining': remaining}
    if getattr(model, 'anchor', None) is not None:
        size = model.anchor[2] + profile['model']['max_output_tokens']
        meter.update(reference_tokens=size, reference_turns=remaining // size)
    return (*legacy, meter)


def budget_note(calls, space):
    hint = ' Prioritize the patch and verification.' if calls <= 4 or space < 16000 else ''
    return f'Calls left including next: {calls}. Context bytes before this observation: {space}.{hint}'


NOTE_TEMPLATE = """
{% if output.investigation_budget is defined %}
<investigation_budget>{{ output.investigation_budget }}</investigation_budget>
{% endif %}"""


def configure(settings, version):
    """Keep the original Live template except for versioned investigation advice."""
    if version not in VERSIONS:
        raise ValueError('Unknown investigation window')
    if version in ADAPTIVE_VERSIONS:
        settings['action_observation_template'] = settings['action_observation_template'].replace(
            'Use this observation to check your repair hypothesis or refine the permitted implementation.', '')
        guide = GUIDED_GUIDE if version == GUIDED else ADAPTIVE_GUIDE
    else:
        guide = EFFICIENT_GUIDE if version == EFFICIENT else GUIDE
    settings['action_observation_template'] += NOTE_TEMPLATE
    return guide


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


class Window:
    """Keep page references and candidate-local investigation state for one run."""

    @classmethod
    def for_version(cls, journal, version):
        if version not in VERSIONS:
            raise ValueError('Unknown investigation window')
        return cls(journal, efficient=version == EFFICIENT, adaptive=version in ADAPTIVE_VERSIONS,
                   guarded=version in (GUARD, GUIDED), guided=version == GUIDED)

    def __init__(self, journal, *, efficient=False, adaptive=False, guarded=False, guided=False):
        self.journal = journal
        self.refs = {}
        self.efficient = efficient or adaptive
        self.adaptive = adaptive
        self.shown = {}
        self.has_edit = False
        self.prompts = set()
        self.recent = {}
        self.guarded = guarded
        self.guided = guided
        self.traces = {}
        self.hints_seen = set()

    def edited(self):
        self.has_edit = True
        self.shown.clear()
        self.recent.clear()
        self.traces.clear()
        self.hints_seen.clear()

    def track(self, record, source):
        """Count exact receipts, before presentation. At most six recent action keys.

        A second read may be intentional. Three matches in six actions signal
        a stall, including alternating A/B queries. Do not change tool dispatch.
        """
        if not self.guarded or record.get('page_request'):
            return
        step = record['sequence']
        self.traces = {k: v for k, v in self.traces.items()
                       if k[0] == source and step - v[1][-1] < 6}
        key = (source, sha256(record['command'].encode()).digest())
        receipt = (record['returncode'], sha256(record['output'].encode()).digest())
        previous, steps, count = self.traces.get(key, (None, [], 0))
        if previous != receipt:
            steps, count = [], 0
        steps = [s for s in steps if step - s < 6][-2:] + [step]
        count = count + 1 if len(steps) == 3 else len(steps)
        self.traces[key] = receipt, steps, count
        if count >= 3:
            record['progress_repeat'] = {'count': count, 'recent_actions': steps, 'source': source}

    def pivot(self, record):
        count = record.get('progress_repeat', {}).get('count', 0)
        # Escalate early, then remind sparsely rather than repeating a paragraph each turn.
        if count not in (3, 5, 9) and not (count >= 16 and count % 16 == 0):
            return ''
        start = f'Same snapshot: same command, exit and output x{count}. '
        if self.has_edit:
            return start + 'Check the latest diff against the missing behavior. Use new evidence or submit if complete.'
        if count >= 5:
            return start + 'Stop retrying it. Follow one active caller to the output or use ce-edit if the fix is grounded.'
        if not record['output'].strip() or record['returncode'] != 0:
            return start + 'Change the filter or scope. An empty result does not prove absence. Check a known caller.'
        return start + 'Do not repeat it unchanged. Read a relevant caller or consumer, or use ce-edit if grounded.'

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

    def note(self, record, calls, space, tokens=None):
        if not self.efficient:
            return budget_note(calls, space)
        # Advisory only. Never execute, deny a read, or force a submission here.
        left = max(0, space - len(record.get('model_output', record['output']).encode()))
        base = f"#{record['sequence']} calls left {calls}, pre-result {space} B."
        if self.adaptive:
            base = f"#{record['sequence']} left {calls}, ~{left // 1000}kB before markup."
        if self.guided and tokens is not None:
            record['token_budget'] = tokens
            base = f"#{record['sequence']} budget left: {tokens['remaining']} total tokens; call cap left {calls}."
            if left < 36000:
                base += f" Context estimate ~{left // 1000}kB before markup."
            if 'reference_turns' in tokens:
                calls = min(calls, tokens['reference_turns'])
                if tokens['reference_turns'] <= 12:
                    base += f" ~{tokens['reference_turns']} turns at last size plus max reply."
        pressure = left < 16000
        if self.guarded and calls > 2 and left >= 5000:
            pivot = self.pivot(record)
            if pivot:
                record['decision_hint'] = 'pivot'
                return base + ' ' + pivot
            if self.guided and record.get('m2_hint') and record['m2_hint'] not in self.hints_seen:
                self.hints_seen.add(record['m2_hint'])
                record['decision_hint'] = 'm2_recovery'
                return base + ' ' + record['m2_hint']
        if calls <= 2 or left < 5000:
            action = 'finish'
            hint = 'Review the diff and submit if ready. Avoid broad reads.'
            if self.guided and not self.has_edit:
                hint = 'No changed candidate yet. If grounded, use ce-edit now. Avoid broad reads.'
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
