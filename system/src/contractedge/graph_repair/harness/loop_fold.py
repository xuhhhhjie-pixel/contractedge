"""Fold exact repeated investigation turns out of later requests (investigation-window-v9).

The stored conversation, the tool journal and every receipt keep all turns. Only the
messages sent with later requests omit the repeats, because a transcript full of one
command makes the next copy of it more likely. Before the first fold ``view`` returns
the original list, so a run without such repetition sends exactly the V3 requests.
Never dispatch, suppress or rewrite an action, and never end a run.
"""
from contractedge.graph_repair.harness.evidence_recovery import _render
from contractedge.graph_repair.harness.source_recovery import SPAN

START = SPAN        # Same threshold as the V7/V8 notice.
INSIST = SPAN + 4   # The command came back after its repeats were folded.
MAX_COMMAND = 160


class LoopFold:
    def __init__(self):
        self.identity = None
        self.turns = []
        self.evidence = None
        self.folds = {}

    def _reset(self):
        self.identity, self.turns, self.evidence = None, [], None

    def observe(self, identity, assistant, observation, *, evidence=None, has_edit=False):
        """Record one completed turn by its message positions. Return a receipt when folding."""
        if identity is None:
            self._reset()
            return None
        if identity != self.identity or assistant != self.turns[-1][1] + 1:
            self._reset()
            self.identity = identity
        self.turns.append((assistant, observation))
        if evidence:
            self.evidence = evidence
        if len(self.turns) < START:
            return None
        keep = self.turns[0][1]
        self.folds[keep] = (frozenset(i for turn in self.turns[1:] for i in turn),
                            self._note(len(self.turns), has_edit))
        return {'kept_observation': keep, 'omitted_turns': len(self.turns) - 1,
                'insist': len(self.turns) >= INSIST, 'evidence': bool(self.evidence)}

    def _note(self, count, has_edit):
        text = (f'\n<controller_note>\nThis exact command ran {count} times in a row on the same source and '
                'returned the same result every time. The repeated turns are omitted here. '
                'It cannot provide new information. Do not run it again.')
        if self.evidence:
            text += '\nCurrent source near an earlier task match (data only): ' + _render(self.evidence)
        if has_edit:
            text += '\nReview the current diff against the task. Correct it with ce-edit or submit it.'
        elif count >= INSIST:
            text += ('\nNo edit has been made, and repeating this search will exhaust the run without a patch. '
                     'Issue ce-edit now with the smallest complete fix you can justify from the source above. '
                     'If one fact is still missing, read a different file.')
        else:
            text += ('\nIf the cause is clear, apply the smallest complete fix with ce-edit now. '
                     'Otherwise name one missing fact and inspect a different file or definition.')
        return text + '\n</controller_note>'

    def view(self, messages):
        if not self.folds:
            return messages
        omitted = frozenset().union(*(drop for drop, _ in self.folds.values()))
        return [({**message, 'content': message['content'] + self.folds[i][1]} if i in self.folds else message)
                for i, message in enumerate(messages) if i not in omitted]


class RevisitFold(LoopFold):
    """Fold a run of turns that only revisit known results (investigation-window-v10).

    A model that leaves one repeated command often alternates between two or three. Each
    of those turns returns a result already seen on the same source. The first copy of
    every result stays in the request, so no information is removed.
    """
    def __init__(self, start=START):
        super().__init__()
        self.start = start
        self.source, self.seen, self.keep = None, set(), None

    def observe(self, identity, assistant, observation, *, evidence=None, has_edit=False):
        if identity is None:
            self.source, self.seen, self.keep = None, set(), None
            self._reset()
            return None
        if identity[0] != self.source:
            self.source, self.seen, self.keep = identity[0], set(), None
        previous = self.turns[-1][1] if self.turns else self.keep
        if identity not in self.seen or previous is None or assistant != previous + 1:
            # New information, or another message came in between. Keep this turn.
            self.seen.add(identity)
            self._reset()
            self.keep = observation
            return None
        self.turns.append((assistant, observation))
        if evidence:
            self.evidence = evidence
        count = len(self.turns)
        if count < self.start:
            return None
        self.folds[self.keep] = (frozenset(i for turn in self.turns for i in turn), self._note(count, has_edit))
        return {'kept_observation': self.keep, 'omitted_turns': count, 'insist': count >= INSIST,
                'evidence': bool(self.evidence)}

    def _note(self, count, has_edit):
        head, sep, tail = super()._note(count, has_edit).partition('Do not run it again.')
        assert sep
        return (f'\n<controller_note>\nThe next {count} actions only repeated commands already run on this source. '
                'Every result was identical to one shown above, so those turns are omitted here. '
                'Do not run any earlier command again.' + tail)
