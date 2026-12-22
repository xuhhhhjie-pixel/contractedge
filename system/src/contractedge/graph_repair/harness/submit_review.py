"""One review before the first submission is accepted (investigation-window-v12).

The first submission of a run returns the task beside the current diff instead of ending the
run. The second is always accepted. The controller adds no finding of its own and never edits.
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


def message(task, patch):
    if not patch.strip():
        return ('Submission held once: the candidate is unchanged, so there is no fix to deliver. '
                'Apply the smallest complete fix with ce-edit, or submit again to end the run without a patch.')
    return (
        'Submission held once for a final review. Nothing has been judged. The task and the current diff are repeated below.\n\n'
        f'Task:\n{task.strip()}\n\nCurrent diff:\n~~~\n{_clip(patch, DIFF_BYTES).replace("```", chr(39) * 3)}\n~~~\n\n'
        'Assume for a moment that this diff is incomplete. In your THOUGHT, write the two most likely concrete inputs or states, taken '
        'from the task or its control, for which the result would still be wrong. Consider the value on both sides of a comparison, '
        'the producer as well as the consumer, a second caller or resource on the same path, an empty, removed or already '
        'normalized value, and any doubt you raised earlier and left open. For each one quote the source line that rules it out.\n'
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

    def before_submit(self, calls, seconds):
        """Return the review once. A run that is short of calls or time submits directly."""
        if self.done:
            return None
        self.done = True
        if calls < MIN_CALLS or seconds < MIN_SECONDS:
            return None
        try:
            patch = current_patch(self.source)
        except (OSError, subprocess.SubprocessError):
            return None
        return message(self.task, patch) + self.hint
