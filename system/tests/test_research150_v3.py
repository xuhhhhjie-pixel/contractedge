"""research150-v3: published inputs, source matches and progress notes. Public or synthetic data only."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import research150_v2 as v2
import research150_v3 as v3
from contractedge.execution import field_observation
from contractedge.graph_repair.harness import investigation, progress, public_context, submit_review

FIELD = 'research_case_options'


def archive(path, members):
    with tarfile.open(path, 'w:gz') as out:
        for name, body in members.items():
            item = tarfile.TarInfo(name)
            item.size = len(body)
            out.addfile(item, io.BytesIO(body))


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / 'inputs'
    (root / 'inputs').mkdir(parents=True)
    (root / 'requirement.md').write_text('REQUIREMENT BODY')
    (root / 'task.yaml').write_text('id: TASK BODY')
    (root / 'trigger-values.yaml').write_text('logging:\n  level: debug\n')
    (root / 'inputs/blob.bin').write_bytes(b'\0\1' * 20)
    (root / 'big.json').write_text('{"a": "' + 'x' * 9000 + '"}')
    archive(root / 'setup.tar.gz', {'setup/intent.json': b'{"kind": "Intent"}\n', 'setup/run.sh': b'exec tool ```\n',
                                    'setup/large.txt': b'y' * 9000})
    return root


@pytest.fixture
def source(tmp_path):
    root = tmp_path / 'source'
    (root / 'pkg/queue').mkdir(parents=True)
    (root / 'pkg/other').mkdir()
    (root / 'pkg/queue/limits.go').write_text(
        '// Copyright retryBudget owners\npackage queue\n\nfunc applyRetryBudget(n int) int {\n'
        '\tlimit := defaultRetryBudget\n\treturn limit\n}\n')
    (root / 'pkg/queue/limits_test.go').write_text('package queue\n// RetryBudget RetryBudget\n')
    (root / 'pkg/other/other.go').write_text('package other\n\nfunc unrelated() {}\n')
    (root / 'README.md').write_text('RetryBudget RetryBudget\n')
    for i in range(60):
        (root / f'pkg/other/f{i}.go').write_text('package other\n// widgetproject\n')
    git = ['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid']
    subprocess.run([*git, 'init', '-q'], check=True)
    subprocess.run([*git, 'add', '.'], check=True)
    subprocess.run([*git, 'commit', '-qm', 'x'], check=True)
    return root


def test_input_index_lists_everything_and_quotes_small_text_only(inputs):
    text, quoted = public_context.input_index(inputs)
    assert 'trigger-values.yaml' in quoted[0] and 'level: debug' in text
    assert 'setup.tar.gz!setup/intent.json' in quoted and '"Intent"' in text
    assert 'setup.tar.gz' in text and 'setup/large.txt' in text and 'yyyy' not in text
    assert 'big.json' in text and 'xxxx' not in text and 'blob.bin' in text
    # The task is already the first line of the request, and nothing may open a Bash fence.
    assert 'REQUIREMENT BODY' not in text and 'TASK BODY' not in text and '```' not in text
    assert len(text.encode()) <= public_context.INPUT_BYTES


def test_no_inputs_adds_nothing(tmp_path):
    (tmp_path / 'task.yaml').write_text('x: 1\n')
    assert public_context.input_index(tmp_path) == ('', [])


def test_source_map_ranks_the_named_symbol_and_skips_tests_docs_and_project_words(source):
    policy = {'allowed_paths': ['pkg/**/*.go'], 'forbidden_paths': ['**/*test*']}
    text, files = public_context.source_map(source, 'A widgetproject retry budget: `retryBudget` must stay bounded.', policy)
    assert files == ['pkg/queue/limits.go']
    assert '4: func applyRetryBudget' in text and '5 in applyRetryBudget: limit := defaultRetryBudget' in text
    assert 'Copyright' not in text and 'limits_test.go' not in text and 'README' not in text
    assert len(text.encode()) <= public_context.MAP_BYTES


def test_source_map_without_a_match_is_empty(source):
    assert public_context.source_map(source, 'The `zzzUnknownSymbol` differs.', {'allowed_paths': ['*']}) == ('', [])


def test_terms_match_other_spellings():
    import re
    rows = {token: expr for token, expr, _ in public_context.terms('Render `imagePullSecrets` and the Object Lock state.')}
    assert re.search(rows['imagePullSecrets'], 'image_pull_secrets', re.I)
    assert re.search(rows['ObjectLock'], 'getObjectLockConfig', re.I)


def observe(guard, output, source='a'):
    record = {'output': output}
    return guard.observe(record, source, 100), record.get('progress', {}).get('kind')


def test_progress_ignores_new_evidence_and_reports_reworded_searches():
    guard = progress.Progress()
    for i in range(10):
        assert observe(guard, f'pkg/file{i}.go: new line number {i} here') == ('', None)
    old = 'pkg/file1.go: new line number 1 here'
    assert observe(guard, old)[1] is None and observe(guard, '')[1] is None
    note, kind = observe(guard, '12: ' + old)
    assert kind == 'stale' and 'ce-edit' in note
    assert observe(guard, 'package another // brand new evidence')[1] is None


def test_progress_is_quiet_for_the_first_misses_and_after_an_edit():
    guard = progress.Progress()
    assert [observe(guard, '')[1] for _ in range(progress.MIN_STEPS - 1)] == [None] * (progress.MIN_STEPS - 1)
    guard.edited()
    kinds = [observe(guard, 'same line shown again')[1] for _ in range(8)]
    assert kinds == [None] * 5 + ['settled', None, None]


def test_progress_reads_the_source_text_inside_an_m2_answer():
    body = 'func one() int {\n\treturn first()\n}'
    answer = json.dumps({'op': 'read', 'text': body})
    assert progress.lines(answer) == progress.lines('10: func one() int {\n11: \treturn first()\n')


def test_only_v11_widens_the_page(tmp_path):
    old = investigation.Window(tmp_path / 'a', adaptive=True)
    new = investigation.Window(tmp_path / 'b', adaptive=True, wide=True)
    assert old.limit(100000) == investigation.PAGE == 4000 and new.limit(100000) == 8000
    assert old.limit(20000) == new.limit(20000) == 3000 and new.limit(50000) == 4000


def test_panel_keeps_v2_cases_and_changes_only_the_method():
    a, b = v2.load(), v3.load()
    assert a['units'] == b['units'] and set(a[FIELD]) == set(b[FIELD])
    assert {k for k in a if a[k] != b[k]} == {investigation.FIELD, FIELD}
    assert b[investigation.FIELD] == investigation.REVIEWED
    for cid, row in b[FIELD].items():
        if field_observation.OPTION in row:
            assert row[field_observation.OPTION] == field_observation.STOPPED
        else:
            assert row == a[FIELD][cid]


def test_wide_page_accepts_a_real_source_read(source):
    from contractedge.retrieval import live_source
    body = ''.join(f'line {i} of a long file\n' for i in range(900))
    (source / 'pkg/other/long.txt').write_text(body)
    reader = live_source.LiveSource(source, ('pkg/other/long.txt',), live_source.LIMITS)
    answer = reader.execute('ce-m2 ' + json.dumps({'op': 'read', 'path': 'pkg/other/long.txt', 'start': 1, 'end': 400}),
                            'a' * 64, 1e18)
    wide, narrow = (live_source.present_read(answer, 0, max_bytes=n) for n in (investigation.WIDE_PAGE, investigation.PAGE))
    assert len(live_source.encode(narrow).encode()) <= 4000 < len(live_source.encode(wide).encode()) <= 8000
    with pytest.raises(ValueError):
        live_source.present_read(answer, 0, max_bytes=8001)


def test_review_is_shown_once_with_the_real_diff_and_leaves_the_tree_alone(source):
    review = submit_review.SubmitReview('Keep the `retryBudget` bounded.', source)
    (source / 'pkg/queue/limits.go').write_text('package queue\n// changed ```\n')
    (source / 'pkg/queue/new.go').write_text('package queue\nvar added = 1\n')
    before = subprocess.check_output(['git', '-C', str(source), 'count-objects', '-v'])
    text = review.before_submit(50, 900)
    assert 'Keep the `retryBudget` bounded.' in text and '+// changed' in text and '+var added = 1' in text and '```' not in text
    assert subprocess.check_output(['git', '-C', str(source), 'count-objects', '-v']) == before
    assert review.before_submit(50, 900) is None


@pytest.mark.parametrize('calls,seconds', [(3, 900), (50, 60)])
def test_review_never_uses_the_last_calls_or_seconds(source, calls, seconds):
    assert submit_review.SubmitReview('task', source).before_submit(calls, seconds) is None


def test_review_names_an_empty_candidate(source):
    assert 'unchanged' in submit_review.SubmitReview('task', source).before_submit(50, 900)


def test_long_diff_is_clipped_with_both_ends():
    text = submit_review._clip('A' * 9000 + 'B' * 9000, 3000)
    assert text.startswith('A') and text.endswith('B') and 'omitted' in text and len(text) < 3100
