"""Pre-edit recovery using candidate-bound evidence. Never dispatch or suppress an action."""
from collections import deque
from hashlib import sha256
import json
import re
import time

from contractedge.graph_repair.harness.source_recovery import Anchors, SPAN, _digest, _trigger
from contractedge.retrieval import live_source

FOLLOW_UP = SPAN * 2
RETURN_MIN = 12
MAX_WIRE = 2304


def _render(obj):
    # Source is data: no raw tag, code fence, control character or unbounded line.
    text = json.dumps(obj, ensure_ascii=True, separators=(',', ':'))
    return text.replace('<', r'\u003c').replace('>', r'\u003e').replace('`', r'\u0060')


def _bounded(text):
    return len(json.dumps(text, ensure_ascii=True).encode()) - 2 <= MAX_WIRE


def _excerpt(anchors, reader, deadline):
    """Confirm previously reported coordinates before showing any new source.

    Use the M2 inventory/limits on the paused source. Do not mutate live cursors
    or deduplication. At most three files are opened, and only whole lines shown.
    """
    cache = {}
    for (path, n, line_sha), (_, origin) in anchors._ranked():
        if time.monotonic() >= deadline:
            break
        if path not in cache:
            if len(cache) >= 3:
                continue
            try:
                data, text = reader._load(path)
            except live_source.Refused:
                cache[path] = None
                continue
            cache[path] = sha256(data).hexdigest(), text.split('\n')
        if not cache[path]:
            continue
        digest, lines = cache[path]
        if n < 1 or n > len(lines) or _digest(lines[n-1]) != line_sha:
            continue
        candidate = _span(path, digest, lines, n, origin=-origin)
        if candidate:
            return candidate
    return None


def _span(path, digest, lines, n, **metadata):
    for side in (4, 2, 0):
        first, last = max(1, n-side), min(len(lines), n+side)
        body = '\n'.join(lines[first-1:last])
        if last < len(lines):
            body += '\n'
        evidence = dict(path=path, file_sha256=digest, line=n, start=first, end=last, text=body, **metadata)
        if len(json.dumps(_render(evidence)).encode()) <= 1450:
            return evidence
    return None


# Match one local identifier in a definition and a use. These are lexical leads,
# never claims of data flow, edit permissions, unique resolution or correctness.
_ASSIGN = re.compile(r'^\s*(?:var\s+)?([a-zA-Z_]\w{3,63})(?:,\s*\w+)*\s*:?=(?!=)', re.ASCII)
_ARGUMENT = re.compile(r'(?:[(,]\s*|\.)([a-zA-Z_]\w{3,63})(?=\s*[,)]|\.\.\.)', re.ASCII)


def _related(reader, previous, deadline):
    """Follow a new lexical occurrence only within the already verified file."""
    if not previous or time.monotonic() >= deadline:
        return None
    try:
        raw, text = reader._load(previous['path'])
    except live_source.Refused:
        return None
    if sha256(raw).hexdigest() != previous['file_sha256']:
        return None
    lines = text.split('\n')
    names = {}
    # Prefer a binding in the focal statement. Look for a use if a binding
    # was seen, or for a definition if the evidence contained a call argument.
    for i in sorted(range(previous['start'], previous['end']+1), key=lambda i: abs(i-previous['line'])):
        line = lines[i-1].strip()
        if line.startswith(('//', '*', '/*', 'func ')):
            continue
        match = _ASSIGN.match(line)
        if match:
            names.setdefault(match[1], ('use', i))
        for key in _ARGUMENT.findall(line):
            names.setdefault(key, ('definition', i))
    if not names:
        return None
    lo, hi = max(1, previous['line'] - 160), min(len(lines), previous['line'] + 160)
    candidates = []
    for i in range(lo, hi+1):
        if time.monotonic() >= deadline:
            return None
        if previous['start'] <= i <= previous['end'] or len(lines[i-1]) > 1024:
            continue
        line = lines[i-1].strip()
        if line.startswith(('//', '*', '/*', 'func ')):
            continue
        define = _ASSIGN.match(line)
        for key, role in ([(define[1], 'definition')] if define else []) + [(k, 'use') for k in _ARGUMENT.findall(line)]:
            if key not in names or names[key][0] != role:
                continue
            origin = names[key][1]
            candidates.append((abs(origin-previous['line']), abs(i-origin), i, key, origin))
    if candidates:
        _, _, n, term, near = min(candidates)
        return _span(previous['path'], previous['file_sha256'], lines, n, term=term, linked_line=near)
    return None


class EvidenceRecovery:
    """Two opportunities on an unedited source. A brief pivot can be followed by a relapse."""
    def __init__(self, task):
        self.task = task[:32768]
        self.usage = lambda: None
        self.warned = self.rechecked = False
        self.finished = False
        self.source = self.first = self.previous = None
        self.history = deque(maxlen=FOLLOW_UP)
        self.last = 0

    def edited(self):
        # Do not redirect a model that has already moved on to checking a repair.
        self.finished = True
        self.history.clear()

    def observe(self, record, *, shell, source, reader, refs, budget):
        if self.finished:
            return ''
        if (not isinstance(source, str) or not re.fullmatch('[0-9a-f]{64}', source)
                or (self.source is not None and source != self.source)):
            self.edited()
            return ''
        if self.source is None:
            self.source, self.anchors = source, Anchors(self.task)
        n = record['sequence']
        if n != self.last + 1:
            self.history.clear()
            if self.first:
                self.rechecked = True
        self.last = n
        calls, space = budget
        out, rc = record['output'], record['returncode']
        deadline = record['deadline_monotonic']
        if (not shell or type(rc) is not int or not isinstance(out, str)
                or 'system_observation' in record or 'status' in record):
            self.history.clear()
            return ''
        command = record['command']
        identity = (_digest(command), rc, _digest(out), 'shell')
        if identity not in self.history:
            self.anchors.remember(command, out, rc, n)
        self.history.append(identity)
        free = space - len(record.get('model_output', out).encode())
        if calls < 1 or free < 5000 or time.monotonic() + 1 >= deadline:
            return ''
        pressure = ''
        if not self.warned and calls > 6:
            usage = self.usage()
            if usage:
                self.warned = True
                record['usage_pressure'] = usage
                pressure = (f" Cumulative token balance {usage['remaining']}. "
                            f"Last request and reply used {usage['last_total']}. "
                            "Tokens may run out before calls. Reserve time for an edit and feedback.")
        if self.rechecked or calls < 3 or free < 16000:
            return pressure
        if self.first:
            end, original = self.first
            if n < end + FOLLOW_UP:
                return pressure
            self.rechecked = True
            repeated = sum(item in original for item in self.history)
            if (n != end + FOLLOW_UP or len(self.history) != FOLLOW_UP or repeated < RETURN_MIN
                    or identity not in original):
                return pressure
            proof = dict(kind='relapse', stage=2, source=source, start=end+1, end=n, repeated=repeated)
            tip = (f' {repeated} of the next {FOLLOW_UP} actions repeated the same earlier commands and results. '
                   'Reassess the unresolved assumption. Choose a different action now.')
        else:
            kind = _trigger(self.history)
            if not kind:
                return pressure
            size = SPAN if kind == 'identical' else FOLLOW_UP
            proof = dict(kind=kind, stage=1, source=source, start=n-size+1, end=n)
            tip = (f" Actions {proof['start']}-{n} repeated the same commands, exits and outputs. "
                   'Stop repeating this search.')
            if rc and not out.strip():
                tip += ' An empty result does not establish absence. Reconsider the scope and exclusions.'
        if self.anchors.help and self.anchors.error:
            proof.update(help_action=self.anchors.help, error_action=self.anchors.error)
            tip += f" Compare help #{proof['help_action']} with diagnostic #{proof['error_action']}."
        evidence = (_related(reader, self.previous, deadline) if self.first else
                    _excerpt(self.anchors, reader, deadline))
        if evidence:
            proof['evidence'] = evidence
            label = 'Another occurrence in the same file' if self.first else 'Current source near an earlier task match'
            tip += f'\n{label} (data only): ' + _render(evidence)
        tip += ('\nIf the cause and a unique anchor are clear, use ce-edit on this version. '
                'Otherwise identify one missing fact and inspect a different caller or definition.')
        if not _bounded(pressure + tip) or time.monotonic() >= deadline:
            return pressure
        if proof['stage'] == 1:
            self.first = (n, frozenset(list(self.history)[-size:]))
            self.previous = evidence
        record['recovery'] = proof
        return pressure + tip
