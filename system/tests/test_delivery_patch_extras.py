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


@pytest.fixture
def object_workspace(workspace):
    source, replay, out, _, policy, deadline, _, _ = workspace
    for root in (source, replay):
        (root/'Makefile').write_text('.build_opts: $(flags)\n')
        (root/'sample.c').write_text('int code(void) {return 1;}\n')
        with (root/'.gitignore').open('a') as f:
            f.write('*.o\n/.build_opts\n')
        subprocess.run(['git', '-C', str(root), 'add', 'Makefile', 'sample.c', '.gitignore'], check=True)
        subprocess.run(['git', '-C', str(root), '-c', 'user.name=Fixture', '-c',
                        'user.email=fixture@localhost', 'commit', '-qm', 'compile rules'], check=True)
    base = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD^{tree}'], text=True).strip()
    index = out/'objects.index'
    tree = current_tree(source, index, base, deadline)
    cc = shutil.which('cc')
    if not cc or not sys.platform.startswith('linux'):
        pytest.skip('needs a Linux object compiler')
    obj = source/'sample.o'
    subprocess.run([cc, '-c', 'sample.c', '-o', obj.name], cwd=source, check=True)
    opts = source/'.build_opts'
    opts.write_bytes(b"'linux -O2 FEATURE=yes'\n")
    opts.chmod(0o644)
    obj.chmod(0o644)
    return source, replay, out, index, policy, deadline, tree, base


def test_preserve_ignored_relocatable_and_frozen_build_options(object_workspace):
    source, replay, out, index, _, deadline, tree, base = object_workspace
    original = {n: file_sha(source/n) for n in ('sample.o', '.build_opts')}
    receipt = quarantine_patch_extras(*object_workspace[:6])
    manifest = json.loads(verify_quarantined_scratch(out, receipt).read_bytes())
    assert {k: v['sha256'] for k, v in manifest['entries'].items()} == original
    assert all(v['ignore']['file'] == '.gitignore' for v in manifest['entries'].values())
    assert current_tree(source, index, base, deadline) == tree
    assert source_tree_sha(source) == source_tree_sha(replay)
    (out/'delivery-scratch-artifacts/sample.o').write_bytes(b'changed')
    with pytest.raises(ValueError, match='differs'):
        verify_quarantined_scratch(out, receipt)


@pytest.mark.parametrize('hazard', [
    'header_only', 'data', 'no_source', 'no_object', 'edited_rules', 'edited_ignore',
    'symlink', 'hardlink', 'newline', 'executable', 'scope', 'protected', 'invalid_sections',
])
def test_fail_closed_for_unproven_object_extras(object_workspace, hazard):
    source, replay, out, _, policy, *_ = object_workspace
    obj, opts = source/'sample.o', source/'.build_opts'
    if hazard == 'header_only':
        obj.write_bytes(obj.read_bytes()[:64])
    elif hazard == 'data':
        obj.write_bytes(b'text' * 500)
    elif hazard == 'no_source':
        obj.rename(source/'unrelated.o')
    elif hazard == 'no_object':
        obj.unlink()
    elif hazard == 'edited_rules':
        (replay/'Makefile').write_text('.build_opts:\n')
    elif hazard == 'edited_ignore':
        (replay/'.gitignore').write_text('*.o\n/.build_opts\n')
    elif hazard == 'symlink':
        obj.unlink()
        obj.symlink_to(source/'sample.c')
    elif hazard == 'hardlink':
        os.link(obj, out/'copy')
    elif hazard == 'newline':
        opts.write_bytes(b"'flag'\n'extra'\n")
    elif hazard == 'executable':
        obj.chmod(0o755)
    elif hazard == 'scope':
        policy['allowed_paths'].append('*.o')
    elif hazard == 'protected':
        policy['forbidden_paths'].append('.build_opts')
    elif hazard == 'invalid_sections':
        data = bytearray(obj.read_bytes())
        offset = 40 if data[4] == 2 else 32
        data[offset:offset+4] = b'\xff' * 4
        obj.write_bytes(data)
    with pytest.raises(ValueError):
        quarantine_patch_extras(*object_workspace[:6])
    assert opts.exists()
    assert not (out/'delivery-scratch-artifacts').exists()
