"""One review before the first submission is accepted (investigation-window-v12).

The first submission of a run returns the task beside the current diff instead of ending the
run. The next one is accepted. An unchanged candidate is held once more, because an empty patch
cannot fix anything. The controller adds no finding of its own and never edits.
"""
import os
from pathlib import Path
import subprocess

DIFF_BYTES = 7000
MIN_CALLS = 4
MIN_SECONDS = 180


def _clip(text, limit):
    raw = text.encode()
    if len(raw) <= limit:
        return text
    head, tail = raw[:limit * 2 // 3], raw[-limit // 3:]
    return (head.decode('utf-8', 'ignore') + f'\n[... {len(raw) - len(head) - len(tail)} bytes omitted ...]\n'
            + tail.decode('utf-8', 'ignore'))


EMPTY = (
    'Submission held: the candidate equals the original source, so there is no fix to deliver. The task states a real defect in '
    'this source. Apply the most plausible complete fix with ce-edit. The controller checks it and you can revise it.',
    'Submission held a second time: there is still no change. If the code you expected to be wrong is correct, the defect is in '
    'another function on the same path: a caller, the value passed in, or a sibling branch. Change the most likely one with ce-edit. '
    'Submitting once more ends the run without a fix.',
)


def message(task, patch):
    return (
        'Submission held once for a final review. Nothing has been judged. The task and the current diff are repeated below.\n\n'
        f'Task:\n{task.strip()}\n\nCurrent diff:\n~~~\n{_clip(patch, DIFF_BYTES).replace("```", chr(39) * 3)}\n~~~\n\n'
        'Assume for a moment that this diff is incomplete. In your THOUGHT, write the two most likely concrete inputs or states, taken '
        'from the task or its control, for which the result would still be wrong. Consider the value on both sides of a comparison, '
        'the producer as well as the consumer, a second caller or resource on the same path, an empty, removed or already '
        'normalized value, and any doubt you raised earlier and left open. For each one quote the source line that rules it out. A build or '
        'a matching public check covers only its listed samples and rules out nothing else.\n'
        'If you cannot quote that line from this conversation, read exactly that code now. If a case is really wrong, fix it with '
        'ce-edit. If both are ruled out, submit again now with the same command. Do not repeat checks that already passed.')


def current_patch(source):
    """The working-tree diff including new files. Never write the index or an object."""
    env = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}
    git = ['git', '-C', str(source), '-c', 'core.quotepath=false']

    def run(*args):
        return subprocess.run([*git, *args], env=env, capture_output=True, timeout=60, check=False)

    text = run('diff', '--no-ext-diff', '--no-color', 'HEAD').stdout.decode('utf-8', 'replace')
    for name in run('ls-files', '-z', '--others', '--exclude-standard').stdout.decode('utf-8', 'replace').split('\0'):
        if name and len(text) < 4 * DIFF_BYTES and (Path(source) / name).is_file():
            text += run('diff', '--no-ext-diff', '--no-color', '--no-index', '/dev/null', name).stdout.decode('utf-8', 'replace')
    return text


class SubmitReview:
    def __init__(self, task, source):
        self.task, self.source, self.done = task, source, False
        self.hint = ''
        self.empty = 0

    def before_submit(self, calls, seconds):
        """Return the review once. A run that is short of calls or time submits directly."""
        if self.done and self.empty >= len(EMPTY):
            return None
        if calls < MIN_CALLS or seconds < MIN_SECONDS:
            return None
        try:
            patch = current_patch(self.source)
        except (OSError, subprocess.SubprocessError):
            return None
        if not patch.strip() and self.empty < len(EMPTY):
            self.empty += 1
            return EMPTY[self.empty - 1]
        if self.done or not patch.strip():
            return None
        self.done = True
        return message(self.task, patch) + self.hint
