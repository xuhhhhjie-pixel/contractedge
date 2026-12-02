"""Supplemental preparation uses the already sealed Live source digest."""
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from supplemental_score_preflight import (
        inventory, remove_probe_mountpoints, source_tree_sha, verify_candidate_sources,
    )
    from contractedge.experiments.krusty_runtime import tree_sha
finally:
    sys.path.pop(0)


@pytest.fixture
def sources(tmp_path):
    staged = tmp_path / 'staged'
    staged.mkdir()
    (staged / 'source.go').write_text('package fixture\n')
    (staged / 'source.go').chmod(0o644)
    (staged / 'link.go').symlink_to('source.go')
    (staged / '.hidden-source').write_text('also in source scope\n')
    (staged / 'nested').mkdir()
    (staged / 'nested' / '.git').write_text('in scope because it is nested\n')
    sealed = tmp_path / 'sealed'
    shutil.copytree(staged, sealed, symlinks=True)
    (sealed / '.git').mkdir()
    (sealed / '.git' / 'HEAD').write_text('ref: refs/heads/fixture\n')
    return staged, sealed, source_tree_sha(staged)


def test_source_digest_omits_only_root_git_and_leaves_both_trees_unchanged(sources):
    staged, sealed, expected = sources
    before = [tree_sha(staged), tree_sha(sealed)]
    assert before[0] != before[1]
    assert verify_candidate_sources(staged, sealed, expected) == {'B': expected, 'C': expected}
    assert before == [tree_sha(staged), tree_sha(sealed)]


@pytest.mark.parametrize('side', ['B', 'C'])
@pytest.mark.parametrize('change', ['content', 'type', 'link_target', 'mode', 'add', 'remove',
                                    'hidden', 'nested_git'])
def test_each_source_must_match_sealed_digest(sources, side, change):
    staged, sealed, expected = sources
    target = staged if side == 'B' else sealed
    if change == 'content':
        (target / 'source.go').write_text('different\n')
    elif change == 'type':
        (target / 'source.go').unlink()
        (target / 'source.go').mkdir()
    elif change == 'link_target':
        (target / 'link.go').unlink()
        (target / 'link.go').symlink_to('.hidden-source')
    elif change == 'mode':
        (target / 'source.go').chmod(0o755)
    elif change == 'add':
        (target / 'other.go').write_text('new\n')
    elif change == 'remove':
        (target / 'source.go').unlink()
    elif change == 'hidden':
        (target / '.hidden-source').write_text('different\n')
    elif change == 'nested_git':
        (target / 'nested' / '.git').write_text('different\n')
    before = [tree_sha(staged), tree_sha(sealed)]
    with pytest.raises(ValueError, match=f'{side}: sealed source SHA mismatch'):
        verify_candidate_sources(staged, sealed, expected)
    assert before == [tree_sha(staged), tree_sha(sealed)]


def test_read_probe_removes_only_new_empty_mountpoints(sources):
    staged, _, _ = sources
    (staged / '.cache').mkdir()
    before = inventory(staged)
    (staged / '.contractedge-deps' / 'bridge').mkdir(parents=True)
    targets = ['/work/.contractedge-deps/bridge']
    assert remove_probe_mountpoints(staged, before, targets) == [
        '.contractedge-deps/bridge', '.contractedge-deps',
    ]
    assert inventory(staged) == before


@pytest.mark.parametrize('entry', ['file', 'symlink'])
def test_read_probe_cannot_hide_a_write_under_a_mountpoint(sources, entry):
    staged, sealed, _ = sources
    before = inventory(staged)
    mountpoint = staged / '.cache'
    if entry == 'file':
        mountpoint.mkdir()
        (mountpoint / 'new.go').write_text('unexpected write\n')
    else:
        mountpoint.symlink_to(sealed, target_is_directory=True)
    after = inventory(staged)
    with pytest.raises(ValueError, match='changed the mounted candidate'):
        remove_probe_mountpoints(staged, before, [])
    assert inventory(staged) == after
