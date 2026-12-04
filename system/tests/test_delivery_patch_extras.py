"""Seal ignored native build residues without changing the deliverable Git tree."""
import json
import shutil
import subprocess
import time

import pytest

from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.graph_repair.harness.common_entry import current_tree, quarantine_patch_extras


@pytest.fixture
def workspace(tmp_path):
    source, replay, out = (tmp_path/name for name in ('candidate', 'replay', 'live'))
    source.mkdir()
    out.mkdir()
    (source/'.gitignore').write_text('/ytt\n/artifacts/\n/pkg/ignored.go\n')
    (source/'pkg').mkdir()
    (source/'pkg'/'normal.go').write_bytes(b'baseline')
    subprocess.run(['git', 'init', '-q', str(source)], check=True)
    subprocess.run(['git', '-C', str(source), 'add', '-A'], check=True)
    base = subprocess.check_output(['git', '-C', str(source), 'write-tree'], text=True).strip()
    shutil.copytree(source, replay)
    for root in (source,replay):
        (root/'pkg'/'normal.go').write_bytes(b'candidate edit')
    deadline = time.monotonic() + 60
    index = out/'delivery.index'
    tree = current_tree(source,index,base,deadline)
    policy = {'allowed_paths':['pkg/*.go'], 'forbidden_paths':[]}
    return source, replay, out, index, policy, deadline, tree, base


def test_ignored_build_and_empty_tmp_are_preserved_without_entering_delivered_tree(workspace):
    source, replay, out, index, policy, deadline, tree, base = workspace
    artifact = source/'ytt'
    artifact.write_bytes(b'build product')
    artifact.chmod(0o755)
    (source/'gotmp').mkdir()
    (replay/'artifacts').mkdir()
    (source/'artifacts').mkdir()
    (replay/'artifacts'/'packaged-input').write_bytes(b'packaged')
    (source/'artifacts'/'packaged-input').write_bytes(b'packaged')
    (source/'artifacts'/'generated-object').write_bytes(b'disposable')
    assert current_tree(source,index,base,deadline) == tree
    assert source_tree_sha(source) != source_tree_sha(replay)

    receipt = quarantine_patch_extras(source,replay,out,index,policy,deadline)

    saved = out/'delivery-scratch-artifacts'
    assert (saved/'ytt').read_bytes() == b'build product'
    assert (saved/'ytt').stat().st_mode & 0o777 == 0o755
    assert not any((saved/'gotmp').iterdir())
    assert (saved/'artifacts'/'generated-object').read_bytes() == b'disposable'
    assert (source/'artifacts'/'packaged-input').read_bytes() == b'packaged'
    manifest = json.loads((out/receipt['file']).read_bytes())
    assert manifest['state'] == 'QUARANTINED'
    assert set(manifest['entries']) == {'ytt', 'gotmp', 'artifacts/generated-object'}
    assert current_tree(source,index,base,deadline) == tree
    assert source_tree_sha(source) == source_tree_sha(replay)


@pytest.mark.parametrize('unsafe', ['not_git_ignored', 'in_edit_scope', 'symlink', 'hardlink', 'nested_git'])
def test_unverifiable_extras_are_not_moved(workspace, unsafe):
    source, replay, out, index, policy, deadline, _tree, _base = workspace
    matches = 'Unexpected extra physical candidate entry'
    if unsafe == 'not_git_ignored':
        (source/'unexpected').touch()
        matches = 'not all Git-ignored'
    elif unsafe == 'in_edit_scope':
        (source/'pkg'/'ignored.go').touch()
    elif unsafe == 'symlink':
        (source/'ytt').symlink_to(replay/'pkg'/'normal.go')
    elif unsafe == 'hardlink':
        (source/'ytt').hardlink_to(source/'pkg'/'normal.go')
    elif unsafe == 'nested_git':
        (source/'artifacts'/'.git').mkdir(parents=True)
        matches = 'nested Git path'
    with pytest.raises(ValueError, match=matches):
        quarantine_patch_extras(source,replay,out,index,policy,deadline)
    assert not (out/'delivery-scratch-artifacts').exists()


def test_equal_workspaces_create_no_artifacts_or_receipt(workspace):
    source, replay, out, index, policy, deadline, _tree, _base = workspace
    assert quarantine_patch_extras(source,replay,out,index,policy,deadline) is None
    assert not (out/'delivery-scratch-artifacts.json').exists()
