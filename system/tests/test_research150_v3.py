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
from contractedge.graph_repair.harness import investigation, loop_fold, progress, public_context, reply_trim, scratch_go, submit_review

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
    kinds = [observe(guard, 'same line shown again', 'b')[1] for _ in range(8)]
    assert kinds == [None] * 3 + ['settled', None, 'settled', None, None]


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
    review = submit_review.SubmitReview('task', source)
    assert [review.before_submit(50, 900) for _ in range(3)] == [*submit_review.EMPTY, None]


def test_review_of_a_later_fix_still_happens_after_an_empty_submission(source):
    review = submit_review.SubmitReview('task', source)
    assert review.before_submit(50, 900) == submit_review.EMPTY[0]
    (source / 'pkg/queue/limits.go').write_text('package queue\n')
    assert 'Current diff' in review.before_submit(50, 900)
    assert review.before_submit(50, 900) is None


def test_progress_treats_a_reverted_candidate_as_unedited():
    guard = progress.Progress()
    observe(guard, '', 'original')
    guard.edited()
    observe(guard, '', 'changed')
    guard.edited()
    kinds = [observe(guard, '', 'original')[1] for _ in range(12)]
    assert 'stale' in kinds and 'settled' not in kinds


def test_long_diff_is_clipped_with_both_ends():
    text = submit_review._clip('A' * 9000 + 'B' * 9000, 3000)
    assert text.startswith('A') and text.endswith('B') and 'omitted' in text and len(text) < 3100


def conversation(*turns):
    rows = [{'role': 'system', 'content': 's'}, {'role': 'user', 'content': 'task'}]
    for reply, result in turns:
        rows += [{'role': 'assistant', 'content': reply}, {'role': 'user', 'content': result}]
    return rows


def test_a_runaway_reply_is_shortened_and_its_copies_are_dropped():
    trim = reply_trim.ReplyTrim()
    rows = conversation(('look', 'seen'), ('x' * 30000, 'format'), ('x' * 30000, 'format'), ('ok', 'done'))
    assert trim.view(rows, False) is rows
    trim.rejected(4), trim.rejected(6)
    view = trim.view(rows, False)
    assert len(view) == len(rows) and view[5] is None and view[6] is None
    assert len(view[4]['content']) < 1000 and 'last 2 replies' in view[7]['content'] and 'ce-edit' in view[7]['content']
    assert view[:4] == rows[:4] and view[8:] == rows[8:] and len(rows[4]['content']) == 30000
    assert 'submit it' in trim.view(rows, True)[7]['content']


def test_a_short_rejected_reply_is_unchanged():
    trim = reply_trim.ReplyTrim()
    rows = conversation(('no block here', 'format'), ('ok', 'done'))
    trim.rejected(2)
    assert trim.view(rows, False) is rows


def test_trimming_and_folding_compose_on_stored_positions():
    trim, fold = reply_trim.ReplyTrim(), loop_fold.RevisitFold()
    turns = [('a', 'A')] * 12 + [('y' * 9000, 'format')]
    rows = conversation(*turns)
    for i in range(12):
        fold.observe(('source', 'cmd', 0, 'A'), 2 + 2 * i, 3 + 2 * i)
    trim.rejected(26)
    view = [m for m in fold.view(trim.view(rows, False)) if m is not None]
    assert [m['role'] for m in view] == ['system', 'user', 'assistant', 'user', 'assistant', 'user']
    assert 'omitted here' in view[3]['content'] and 'no action' in view[5]['content']


def test_declared_artifact_is_quoted_without_the_requirement(inputs):
    (inputs / 'task.yaml').write_text('requirement: TASK BODY\nexpected_artifact: "Trigger has the args.\\n  Control has none."\n')
    text, _ = public_context.input_index(inputs)
    assert 'Trigger has the args. Control has none.' in text and 'TASK BODY' not in text


def test_scratch_helper_needs_a_published_module_cache(inputs, tmp_path):
    assert scratch_go.plan(inputs) is None
    import os
    archive(inputs / 'gomod.tar.gz', {'gomod/cache/download/example.com/x/@v/v1.0.0.mod': b'module example.com/x\n',
                                      'gomod/pad': os.urandom(400000)})
    archive(inputs / 'setup.tar.gz', {'setup/go.sum': b'example.com/x v1.0.0 h1:a\n'})
    spec = scratch_go.plan(inputs)
    assert spec == {'archives': ['gomod.tar.gz'], 'sums': ['example.com/x v1.0.0 h1:a']}
    cache = tmp_path / 'cache'
    cache.mkdir()
    scratch_go.install(spec, cache)
    script = (cache / 'try.sh').read_text()
    assert 'in gomod.tar.gz; do' in script and '@ARCHIVES@' not in script
    assert subprocess.run(['sh', '-n', str(cache / 'try.sh')]).returncode == 0
    assert (cache / 'extra.sum').read_text() == 'example.com/x v1.0.0 h1:a\n'


def test_v12_folds_a_third_exact_repeat_and_v10_waits_for_the_eighth():
    early, late = loop_fold.RevisitFold(start=3), loop_fold.RevisitFold()
    for fold, first in ((early, 3), (late, 8)):
        receipts = [fold.observe(('source', 'cmd', 0, 'A'), 2 + 2 * i, 3 + 2 * i, has_edit=True) for i in range(10)]
        assert [bool(r) for r in receipts].index(True) == first


def test_progress_also_reports_repeats_after_an_edit():
    guard = progress.Progress()
    observe(guard, 'first source line here', 'a')
    guard.edited()
    kinds = [observe(guard, 'the same diff line again', 'b')[1] for _ in range(4)]
    assert kinds == [None, None, None, 'settled']
