"""Temporary Git metadata must not be staged as signed source."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from supplemental_score_preflight import git_tree, inventory
finally:
    sys.path.pop(0)


@pytest.fixture
def source_trees(tmp_path):
    reference = tmp_path / 'reference'
    reference.mkdir()
    helper = reference / 'git-objects'
    helper.mkdir()
    (helper / 'legitimate.txt').write_text('tracked source\n')
    (reference / 'source').write_text('baseline\n')
    (reference / 'exe').write_text('executable\n')
    (reference / 'exe').chmod(0o755)
    (reference / 'link').symlink_to('source')
    stage = tmp_path / 'flat-source'
    shutil.copytree(reference, stage, symlinks=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
    subprocess.run(['git', 'init', '-q'], cwd=reference, env=env, check=True)
    subprocess.run(['git', 'add', '.'], cwd=reference, env=env, check=True)
    identity = subprocess.check_output(['git', 'write-tree'], cwd=reference, env=env, text=True).strip()
    return stage, reference / '.git/objects', identity


def test_index_scratch_inside_source_is_rejected_without_writes(source_trees):
    stage, objects, identity = source_trees
    before = inventory(stage)
    with pytest.raises(ValueError, match='outside the source tree'):
        git_tree(stage, objects, identity, stage)
    assert inventory(stage) == before


@pytest.mark.parametrize('change', ['none', 'content', 'mode', 'link', 'delete', 'add'])
def test_identity_only_reflects_source_changes(source_trees, tmp_path, change):
    stage, objects, identity = source_trees
    if change == 'content':
        (stage / 'source').write_text('changed\n')
    elif change == 'mode':
        (stage / 'exe').chmod(0o644)
    elif change == 'link':
        (stage / 'link').unlink()
        (stage / 'link').symlink_to('exe')
    elif change == 'delete':
        (stage / 'source').unlink()
    elif change == 'add':
        (stage / 'git-objects' / 'actual-new.txt').write_text('new source\n')
    before = inventory(stage)
    scratch = tmp_path / 'outer-scratch'
    scratch.mkdir()
    observed = git_tree(stage, objects, identity, scratch)
    assert (observed == identity) == (change == 'none')
    assert inventory(stage) == before
    assert not list(scratch.iterdir())
