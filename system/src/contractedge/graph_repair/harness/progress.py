"""Advisory progress notes for one run (investigation-window-v11).

Measured from controller-held results only: whether an action returned any line this run has not
seen on the same source, how long no edit was made, and how long an unchanged candidate was
inspected after its last edit. Never dispatch, suppress or end anything.
"""
import json
import re

STALE = 3           # Consecutive actions without a new line.
STALE_TOTAL = 6     # Accumulated since the last note.
FIRST_EDIT = (16, 26, 38, 54, 74, 100, 130, 160, 190)
SETTLED = (6, 14, 26, 40)
MIN_STEPS = 8       # The first searches may miss.
PATIENCE = 3        # Then wait longer between identical notes.
LINE = 12
SHARE = 0.1


def lines(output):
    """Substantive lines. An M2 answer carries source text inside one JSON value."""
    text = output
    if output.startswith('{'):
        try:
            value = json.loads(output)
        except ValueError:
            value = None
        if isinstance(value, dict):
            parts = [value.get('text')] + [(value.get('material') or {}).get('text')
                                           if isinstance(value.get('material'), dict) else None]
            parts += [json.dumps(hit, sort_keys=True) for hit in value.get('hits') or ()]
            text = '\n'.join(p for p in parts if isinstance(p, str))
    # Numbers printed by grep -n or cat -n do not make a line new.
    kept = (re.sub(r'^(?:[\w./-]+[:-])?\s*\d+[:\s-]\s*', '', row).strip() for row in text.splitlines())
    return {row for row in kept if len(row) >= LINE}


class Progress:
    def __init__(self):
        self.initial = self.source = None
        self.seen = set()
        self.stale = self.total = self.steps = self.edits = 0
        self.settled = self.notes = 0

    def edited(self):
        # A different candidate makes earlier commands worth repeating.
        self.edits += 1
        self.seen, self.stale, self.total, self.settled = set(), 0, 0, 0

    def observe(self, record, source, calls):
        self.steps += 1
        if self.initial is None and not self.edits:
            self.initial = source
        elif source == self.initial:
            self.edits = 0  # A reverted candidate has no fix to settle on.
        if source != self.source:
            self.source, self.seen = source, set()
        found = lines(record['output'])
        fresh = found - self.seen
        self.seen |= found
        new = bool(found) and len(fresh) > SHARE * len(found)
        self.stale = 0 if new else self.stale + 1
        self.total += not new
        if calls <= 2:
            return ''
        if self.edits:
            self.settled += 1
            if self.settled in SETTLED or self.stale >= STALE:
                self.stale = 0
                record['progress'] = {'kind': 'settled', 'steps': self.settled}
                return (f' {self.settled} actions since the last edit. If the current diff covers every part of the task and its '
                        'control, submit now. Otherwise edit. More reading does not change the candidate.')
            return ''
        scale = 1 if self.notes < PATIENCE else 3
        if self.steps >= MIN_STEPS and (self.stale >= STALE * scale or self.total >= STALE_TOTAL * scale):
            self.notes += 1
            record['progress'] = {'kind': 'stale', 'consecutive': self.stale, 'total': self.total}
            self.stale = self.total = 0
            return (' Recent actions returned nothing new. Rewording the same search will not help, and an empty result is an answer. '
                    'State the most likely cause from what you have already read, then issue ce-edit for it. '
                    'The controller checks the candidate and you can revise it.')
        if self.steps in FIRST_EDIT:
            record['progress'] = {'kind': 'no_edit', 'steps': self.steps}
            return (f' {self.steps} actions without an edit. Name the exact function to change and the one fact still missing, if any. '
                    'If none is missing, issue ce-edit now. The controller checks the candidate and you can revise it.')
        return ''
