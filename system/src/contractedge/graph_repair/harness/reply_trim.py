"""Keep a runaway reply out of later requests (investigation-window-v12).

A reply that fills the output limit without an action runs nothing, but its full text would stay
in every later request and is then usually continued word for word. Later requests carry only its
beginning and one clear instruction. The stored conversation keeps every reply unchanged.
"""
HEAD = 900
SHORT = 3000


class ReplyTrim:
    def __init__(self):
        self.failed = set()
        self.changed = False

    def rejected(self, position):
        """The reply at this message position contained no single action."""
        self.failed.add(position)

    def view(self, messages, has_edit):
        """Same length and positions, with None for an omitted message. The same list when nothing needs trimming."""
        out, i, changed = list(messages), 0, False
        while i < len(messages):
            run = []
            while i + 1 < len(messages) and i in self.failed and messages[i + 1]['role'] == 'user':
                run.append(i)
                i += 2
            if not run:
                i += 1
                continue
            if sum(len(messages[k]['content']) for k in run) <= SHORT:
                continue
            changed = True
            first, last = run[0], run[-1] + 1
            out[first:last + 1] = [None] * (last + 1 - first)
            out[first] = {**messages[first], 'content': messages[first]['content'][:HEAD].rstrip()
                          + '\n[... the rest of this reply had no action and was removed ...]'}
            out[last] = {**messages[last], 'content': self._note(len(run), has_edit)}
        self.changed = changed
        return out if changed else messages

    @staticmethod
    def _note(count, has_edit):
        said = 'Your last reply' if count == 1 else f'Your last {count} replies'
        text = (f'{said} contained no action, so nothing ran, and the reasoning repeated itself. Do not continue it. '
                'Answer with at most three sentences and then exactly one ```bash block with one command.')
        if has_edit:
            return text + ' Either correct the candidate with ce-edit or submit it.'
        return text + (' Apply your best current explanation with ce-edit. The controller checks the candidate and you can '
                       'revise it. If a fact is missing, read one file you have not opened yet.')
