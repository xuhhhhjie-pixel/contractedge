"""Bounded, advisory recovery for exact repeated investigations on the live candidate."""
from collections import Counter, deque
from hashlib import sha256
import json
import re
import time

from contractedge.retrieval import live_source

SPAN = 8
MAX_WIRE = 768
PATH = r'[\w./-]{1,180}\.go'
SED = re.compile(r"""(?:^|&&\s*)sed\s+-n\s+['"]?(\d{1,7}),(\d{1,7})p['"]?\s+(""" + PATH + r""")(?=\s|$)""", re.ASCII)
NUMBERED = re.compile(r'^(?:(' + PATH + r')[:-])?([0-9]{1,7})[:-](.*)$', re.ASCII)
NAMED = re.compile(r'(?<![/\w.-])(' + PATH + r')(?=\s|[|;&]|$)', re.ASCII)
PAGE = re.compile(r'ce-page ([1-9][0-9]*-[a-f0-9]{16}) ([0-9]{1,18})')


def _norm(text):
    return re.sub('[^a-z0-9]', '', text.lower())


def _digest(text):
    return sha256(text.encode()).hexdigest()


def _reported_lines(command, output):
    """Untrusted location suggestions. Never open a path supplied by a shell directly."""
    cmd = command.strip()
    if len(cmd) > 4096:
        return
    lines = output[:32768].split('\n')
    match = SED.search(cmd)
    if match:
        start, end = int(match[1]), int(match[2])
        for n, body in enumerate(lines[:max(0, end - start + 1)], start):
            yield match[3], n, body
        return
    if 'grep' not in cmd and not re.search(r'\brg\b', cmd):
        return
    files = set(NAMED.findall(cmd))
    single = next(iter(files)) if len(files) == 1 else None
    for body in lines:
        loc = NUMBERED.match(body)
        if loc and (loc[1] or single):
            yield loc[1] or single, int(loc[2]), loc[3]


class Anchors:
    """Remember hashes and coordinates of likely uses, never the source or command output."""
    def __init__(self, task):
        words = re.findall(r'[A-Za-z][A-Za-z0-9_-]*', task[:32768])
        self.terms = sorted({_norm(s) for s in words if 7 <= len(_norm(s)) <= 96
                             and re.search(r'[a-z][A-Z]|[-_]', s)}, key=lambda s: (-len(s), s))[:48]
        self.words = {s.lower() for s in words if 5 <= len(s) <= 32}
        self.hits = {}
        self.help = self.error = None

    def remember(self, command, output, rc, sequence):
        if not self.terms:
            return
        # Do not treat strings extracted from a binary as emitted diagnostics.
        scanned = re.search(r'(?:^|[\s;&|])(?:\S*/)?strings\s', command)
        if not scanned:
            if '--help' in command and not rc:
                text = _norm(output[:8192])
                if any(t in text for t in self.terms):
                    self.help = sequence
            if re.search(r'(?im)^(?:error|failed|fatal)[: ]', output[:8192]):
                self.error = sequence
        if rc:
            return
        contexts = {}
        for path, line, raw in _reported_lines(command, output):
            path = path.removeprefix('./')
            body = raw.strip()
            if (not 1 <= line or not body or len(raw) > 1024 or not live_source.public_path(path)
                    or path.endswith('_test.go') or 'vendor' in path.split('/')):
                continue
            if raw.startswith('func '):
                contexts[path] = _norm(raw)
                continue
            if body.startswith(('//', '*', 'package ', 'import ')):
                continue
            normalized = _norm(raw)
            matches = [term for term in self.terms if term in normalized]
            if not matches:
                continue
            # Prefer uses over declarations, then distinctive compound identifiers,
            # direct calls or command-line options, and context named by the task.
            context = contexts.get(path, '')
            score = (min(32, len(matches[0])) + 4 * len(matches)
                     + 2 * min(4, sum(w in context for w in self.words))
                     + 8 * bool(re.search(r'\.\w+\(|:=|--[a-z]', body))
                     + 5 * bool(re.search(r'\.\w+\(', body))
                     + 8 * ('"--' in body) - 4 * body.startswith('return ')
                     + 8 * ('"--' in body and ('append(' in body or '[]string{' in body))
                     + 2 * min(3, len(self.words.intersection(path.lower().split('/')))))
            calls = re.findall(r'\.(\w+)\(', body)
            if any(t in _norm(call) and t not in context for t in matches for call in calls):
                score += 5
            key = (path, line, _digest(raw))
            self.hits.setdefault(key, (score, -sequence))
        if len(self.hits) > 32:
            self.hits = dict(self._ranked()[:32])

    def _ranked(self):
        return sorted(self.hits.items(), key=lambda item: (-item[1][0], -item[1][1], item[0]))

    def verified(self, reader, source, deadline):
        # One pass, at most three bounded public files. No new query or M2 cursor mutation.
        cache = {}
        for (path, number, expected), (_, pos) in self._ranked():
            if time.monotonic() >= deadline:
                return None
            if path not in cache:
                if len(cache) >= 3:
                    continue
                try:
                    data, text = reader._load(path)
                except live_source.Refused:
                    cache[path] = None
                    continue
                cache[path] = sha256(data).hexdigest(), text.split('\n')
            if cache[path] is None:
                continue
            digest, lines = cache[path]
            if number <= len(lines) and _digest(lines[number - 1]) == expected:
                query = dict(op='read', path=path, start=max(1, number - 10),
                             end=min(len(lines), number + 12), source=source, file_sha256=digest)
                return dict(origin=-pos, line=number, line_sha256=expected, read=query)
        return None


def _trigger(history):
    last = list(history)
    if len(last) >= SPAN and len(set(last[-SPAN:])) == 1 and last[-1][-1] == 'shell':
        return 'identical'
    if len(last) != 2 * SPAN:
        return None
    counts = Counter(last)
    if len(counts) != 2 or min(counts.values()) < 2 or len({s[0] for s in counts}) != 2:
        return None
    if all(s[-1] == 'shell' for s in counts):
        return 'two_commands'
    if (any(s[-1] == 'shell' and s[1] != 0 for s in counts)
            and all(a == b for a, b in zip(last, last[2:]))):
        return 'failed_shell_same_page'
    return None


class Recovery:
    """Leave commands, replies, clocks, model history and termination under Live control."""
    def __init__(self, task):
        self.task = task[:32768]
        self.used = set()
        self.history = deque(maxlen=2 * SPAN)
        self.source = None
        self.last = 0

    def edited(self):
        self.source = None
        self.history.clear()

    def observe(self, record, *, shell, source, reader, refs, budget):
        if not isinstance(source, str) or not re.fullmatch('[0-9a-f]{64}', source):
            self.edited()
            return ''
        if source in self.used or len(self.used) >= 2:
            self.history.clear()
            return ''
        if source != self.source:
            self.source = source
            self.history.clear()
            self.anchors = Anchors(self.task)
        n = record['sequence']
        if n != self.last + 1:
            self.history.clear()
        self.last = n
        cmd, rc, out = record['command'], record['returncode'], record['output']
        if type(rc) is not int or not isinstance(out, str) or 'system_observation' in record:
            self.history.clear()
            return ''
        if not shell:
            page = PAGE.fullmatch(cmd.strip()) if record.get('page_request') and rc == 0 else None
            ref = refs.get(page[1]) if page else None
            # Window.read already verified full journal bytes and UTF-8 offset.
            if not ref or ref[0] != source or ref[-1] != 'automatic':
                self.history.clear()
                return ''
        identity = (_digest(cmd), rc, _digest(out), 'shell' if shell else 'page')
        if shell and identity not in self.history:
            self.anchors.remember(cmd, out, rc, n)
        self.history.append(identity)
        kind = _trigger(self.history)
        if not kind:
            return ''
        calls, space = budget
        deadline = record['deadline_monotonic']
        if calls < 3 or space - len(record.get('model_output', out).encode()) < 16000 or time.monotonic() + 1 >= deadline:
            return ''
        proof = dict(kind=kind, source=source, start=n-(SPAN if kind == 'identical' else 2*SPAN)+1, end=n)
        tip = f" Repeated actions {proof['start']}-{n}: same commands, exits and outputs on this source."
        if kind == 'failed_shell_same_page':
            tip += ' The failed command and same public log offset add no evidence. Compare the input with the output field on the current resource.'
        else:
            if self.anchors.help and self.anchors.error:
                proof.update(help_action=self.anchors.help, error_action=self.anchors.error)
                tip += f' Revisit tool help #{self.anchors.help} and diagnostic #{self.anchors.error}.'
            anchor = self.anchors.verified(reader, source, deadline)
            if anchor:
                proof.update(anchor)
                tip += (f" Check prior task match #{proof['origin']} at {proof['read']['path']}:{proof['line']}. "
                        'For context use ce-m2 ' + json.dumps(proof['read'], separators=(',', ':')))
            else:
                tip += ' Identify one missing fact. Check a different source or the current diff.'
        tip += '\nIf grounded, use ce-edit on the current source. Preserve the control and verify.'
        if len(json.dumps(tip, ensure_ascii=True).encode()) > MAX_WIRE or time.monotonic() >= deadline:
            return ''
        self.used.add(source)
        record['recovery'] = proof
        return tip
