"""Synthetic patches for the independent, evaluation-only line metric."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
from patch_line_prf import changes, evaluate  # noqa: E402


def insert(path, *lines):
    return (b'diff --git a/' + path + b' b/' + path + b'\nnew file mode 100644\n'
            b'--- /dev/null\n+++ b/' + path + b'\n@@ -0,0 +1,' + str(len(lines)).encode()
            + b' @@\n' + b''.join(b'+' + line + b'\n' for line in lines))


def test_counts_path_direction_and_multiplicity():
    proposed = insert(b'a.txt', b'same', b'same') + insert(b'b.txt', b'same', b'')
    reference = insert(b'a.txt', b'same') + (
        b'diff --git a/b.txt b/b.txt\n--- a/b.txt\n+++ b/b.txt\n'
        b'@@ -1,2 +1 @@\n-same\n \n')
    assert evaluate(proposed, reference) == {
        'candidate_lines': 4, 'reference_lines': 2, 'matched_lines': 1,
        'precision': 1 / 4, 'recall': 1 / 2, 'f1': 1 / 3,
    }


def test_raw_content_quoted_file_and_newline_metadata():
    patch = (b'diff --git "a/\\303\\251" "b/\\303\\251"\n'
             b'--- "a/\\303\\251"\n+++ "b/\\303\\251"\n'
             b'@@ -1 +1 @@\n- a\n' + b'+a \n\\ No newline at end of file\n')
    assert changes(patch) == {(b'\xc3\xa9', b'-', b' a'): 1, (b'\xc3\xa9', b'+', b'a '): 1}
    assert evaluate(patch, b'')['f1'] == 0
    assert evaluate(b'', b'')['f1'] == 1
    assert changes(insert(b'a space', b'a')) == {(b'a space', b'+', b'a'): 1}


@pytest.mark.parametrize('bad', [
    b'GIT binary patch\n',
    b'@@ -0,0 +1,2 @@\n+only one\n',
    b'@@ -1 +1 @@\n-wrong old file\n+line\n',
    b'@@ -0,0 +1,1 @@\n+missing shell newline',
])
def test_invalid_or_unsupported_patch(bad):
    prefix = b'diff --git a/x b/x\n'
    if not bad.startswith(b'GIT binary'):
        prefix += b'--- /dev/null\n+++ b/x\n'
    with pytest.raises(ValueError):
        changes(prefix + bad)
