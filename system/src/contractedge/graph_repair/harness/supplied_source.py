"""Checked researcher-supplied public excerpts for an opt-in formal Live run."""

from pathlib import Path

from contractedge.graph_repair.harness.common_checks import checked_asset
from contractedge.retrieval import live_source


INTRO = (
    'Researcher-supplied, located public source excerpts, selected by frozen rules. '
    'They reproduce the current public Broken source with locations and are not repair advice. '
    'Complete the public repair task. If you need more evidence, continue using the permitted tools. '
    'Use native Bash to modify the candidate and use actual builds and public check results to assess '
    'and, if needed, revise your changes. Source investigation alone does not complete the task. '
    'State concrete gaps rather than presenting guesses as facts.'
)
MAX_SOURCE_BYTES = 24 * 1024


def render(base: Path, ref, source, inventory, *, archive_sha256, source_sha256):
    packet = checked_asset(base, ref)
    if (packet['schema'], packet['archive_sha256'], packet['source_tree_sha256']) != (
            'contractedge.public_source_context.v1', archive_sha256, source_sha256):
        raise ValueError('Supplied source package differs from the public Broken identity')

    reader = live_source.LiveSource(source, inventory, live_source.LIMITS)
    rendered = []
    total = 0
    previous = {}
    for span in packet['spans']:
        path, first, last = span['path'], span['first_line'], span['last_line']
        raw, _ = reader._load(path)
        lines = raw.splitlines(keepends=True)
        if type(first) is not int or type(last) is not int or not 1 <= first <= last <= len(lines):
            raise ValueError('Invalid supplied public source line range')
        if first <= previous.get(path, 0):
            raise ValueError('Overlapping or unordered public source excerpts')
        previous[path] = last
        snippet = b''.join(lines[first-1:last])
        if (live_source.digest(raw) != span['file_sha256'] or
                live_source.digest(snippet) != span['sha256'] or
                snippet.decode('utf-8') != span['text']):
            raise ValueError(f'Supplied source differs from current public Broken: {path}:{first}-{last}')
        total += len(snippet)
        rendered.append(f'{path}:{first}-{last} (SHA-256 {span["sha256"]})\n~~~go\n{span["text"]}~~~')
    if not rendered or total > MAX_SOURCE_BYTES:
        raise ValueError('Supplied source package must fit the registered excerpt size')
    return '\n\n' + INTRO + '\n\n' + '\n\n'.join(rendered) + '\n'
