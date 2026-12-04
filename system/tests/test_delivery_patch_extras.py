"""Seal ignored native build residues without changing the deliverable Git tree."""
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.graph_repair.harness.common_entry import (current_tree, quarantine_patch_extras, seal,
                                                              verify_quarantined_scratch)


@pytest.fixture
def workspace(tmp_path):
    source, replay, out = (tmp_path/name for name in ('candidate', 'replay', 'live'))
    source.mkdir()
    out.mkdir()
    (source/'.gitignore').write_text('/native-build\n/artifacts/\n/pkg/ignored.go\n*.yaml\n')
    (source/'artifacts').mkdir()
    (source/'artifacts'/'packaged-input').write_bytes(b'packaged')
    (source/'pkg').mkdir()
    (source/'pkg'/'normal.go').write_bytes(b'baseline')
    subprocess.run(['git', 'init', '-q', str(source)], check=True)
    subprocess.run(['git', '-C', str(source), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@localhost', 'commit', '-qm', 'Broken'], check=True)
    base = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD^{tree}'], text=True).strip()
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
    artifact = source/'native-build'
    shutil.copyfile(sys.executable, artifact)
    artifact.chmod(0o755)
    (source/'nested-empty'/'child').mkdir(parents=True)
    shutil.copy2(sys.executable, source/'artifacts'/'generated-object')
    assert current_tree(source,index,base,deadline) == tree
    assert source_tree_sha(source) != source_tree_sha(replay)

    receipt = quarantine_patch_extras(source,replay,out,index,policy,deadline)

    saved = out/'delivery-scratch-artifacts'
    assert file_sha(saved/'native-build') == file_sha(Path(sys.executable))
    assert (saved/'native-build').stat().st_mode & 0o777 == 0o755
    assert not any((saved/'nested-empty'/'child').iterdir())
    assert (saved/'artifacts'/'generated-object').read_bytes() == (saved/'native-build').read_bytes()
    assert (source/'artifacts'/'packaged-input').read_bytes() == b'packaged'
    manifest = json.loads((out/receipt['file']).read_bytes())
    assert manifest['state'] == 'QUARANTINED'
    assert set(manifest['entries']) == {'native-build', 'nested-empty', 'nested-empty/child', 'artifacts/generated-object'}
    assert manifest['entries']['native-build']['ignore']['file'] == '.gitignore'
    assert verify_quarantined_scratch(out, receipt) == out/receipt['file']
    assert current_tree(source,index,base,deadline) == tree
    assert source_tree_sha(source) == source_tree_sha(replay)


@pytest.mark.parametrize('unsafe', ['not_git_ignored', 'in_edit_scope', 'symlink', 'hardlink', 'nested_git', 'fifo', 'ignored_text', 'candidate_ignore', 'changed_replay_ignore', 'repo_local_exclude', 'protected'])
def test_unverifiable_extras_are_not_moved(workspace, unsafe):
    source, replay, out, index, policy, deadline, _tree, _base = workspace
    matches = 'Unexpected extra physical candidate entry'
    if unsafe == 'not_git_ignored':
        shutil.copy2(sys.executable, source/'unexpected')
        matches = 'frozen Git ignore evidence'
    elif unsafe == 'in_edit_scope':
        shutil.copy2(sys.executable, source/'pkg'/'ignored.go')
        matches = 'declared edit scope'
    elif unsafe == 'symlink':
        (source/'native-build').symlink_to(replay/'pkg'/'normal.go')
    elif unsafe == 'hardlink':
        (source/'native-build').hardlink_to(source/'pkg'/'normal.go')
    elif unsafe == 'nested_git':
        (source/'artifacts'/'.git').mkdir(parents=True)
        matches = 'nested Git path'
    elif unsafe == 'fifo':
        os.mkfifo(source/'native-build')
    elif unsafe == 'ignored_text':
        (source/'resource.yaml').write_text('kind: ConfigMap')
    elif unsafe == 'candidate_ignore':
        (source/'.gitignore').write_text('/unexpected\n')
        shutil.copy2(sys.executable, source/'unexpected')
        matches = 'frozen Git ignore evidence'
    elif unsafe == 'changed_replay_ignore':
        (replay/'.gitignore').write_text('/unexpected\n')
        shutil.copy2(sys.executable, source/'unexpected')
        matches = 'changed from Broken'
    elif unsafe == 'repo_local_exclude':
        (replay/'.git/info/exclude').write_text('/unexpected\n')
        shutil.copy2(sys.executable, source/'unexpected')
        matches = 'frozen Git ignore evidence'
    elif unsafe == 'protected':
        policy['forbidden_paths'].append('native-build')
        shutil.copy2(sys.executable, source/'native-build')
        matches = 'declared edit scope'
    with pytest.raises(ValueError, match=matches):
        quarantine_patch_extras(source,replay,out,index,policy,deadline)
    assert not (out/'delivery-scratch-artifacts').exists()


def test_equal_workspaces_create_no_artifacts_or_receipt(workspace):
    source, replay, out, index, policy, deadline, _tree, _base = workspace
    assert quarantine_patch_extras(source,replay,out,index,policy,deadline) is None
    assert not (out/'delivery-scratch-artifacts.json').exists()


@pytest.mark.parametrize('failure', [errno.ENOSPC, errno.EACCES, errno.EINTR])
def test_partial_move_stays_planned_without_a_delivery_receipt(workspace, monkeypatch, failure):
    source, replay, out, index, policy, deadline, _tree, _base = workspace
    (source/'a-empty').mkdir()
    (source/'b-empty').mkdir()
    path_type = type(source)
    rename = path_type.rename

    def fail_second(path, target):
        if path.name == 'b-empty':
            raise OSError(failure, 'fixture interrupted move')
        return rename(path, target)

    monkeypatch.setattr(path_type, 'rename', fail_second)
    with pytest.raises(OSError, match='fixture interrupted move'):
        quarantine_patch_extras(source,replay,out,index,policy,deadline)
    manifest = out/'delivery-scratch-artifacts.json'
    assert json.loads(manifest.read_text())['state'] == 'PLANNED'
    assert (out/'delivery-scratch-artifacts'/'a-empty').is_dir()
    assert (source/'b-empty').is_dir()
    assert not (out/'delivery.json').exists()
    receipt = {'file':manifest.name, 'sha256':file_sha(manifest)}
    with pytest.raises(ValueError, match='incomplete'):
        verify_quarantined_scratch(out, receipt)


def test_no_seal_without_confirmed_writer_closure(tmp_path):
    with pytest.raises(ValueError, match='confirmed writer closure'):
        seal(tmp_path, None, {}, None, None, {}, time.monotonic()+5,
             {'status':'UNCONFIRMED','dispatch_closed':False,'remaining':['writer']})
    assert not (tmp_path/'delivery.json').exists()
