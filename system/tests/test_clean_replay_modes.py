from pathlib import Path
from subprocess import check_output
from time import monotonic
from types import SimpleNamespace

from contractedge.graph_repair.harness.common_entry import apply_clean_replay


def test_clean_replay_keeps_original_regular_file_mode(tmp_path):
    def command(*args):
        return check_output(['git','-C',str(tmp_path),*args])

    command('init','-q')
    file = tmp_path/'candidate.txt'
    file.write_text('before\n')
    file.chmod(0o664)
    command('add','candidate.txt')
    original = command('write-tree')
    file.write_text('after\n')
    patch = SimpleNamespace(raw=command('diff'), changed_paths=['candidate.txt'])
    file.write_text('before\n')
    file.chmod(0o664)
    command('update-index','--refresh')
    apply_clean_replay(tmp_path, patch, monotonic()+30)
    assert file.read_text() == 'after\n'
    assert (file.stat().st_mode & 0o777) == 0o664
    assert command('write-tree') != original


def test_permission_inventory_preserves_only_registered_regular_file_modes():
    import sys
    import pytest

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
    from supplemental_score_preflight import registered_source_modes

    entries = {
        'probe.go': {'type': 'file', 'content': 'same-content', 'mode': 0o644},
        'linked.go': {'type': 'symlink', 'content': 'probe.go', 'mode': 0o777},
    }
    modes = registered_source_modes(entries, {'probe.go':'664'})
    assert modes['probe.go']['content'] == entries['probe.go']['content']
    assert modes['probe.go']['mode'] == 0o664
    assert entries['probe.go']['mode'] == 0o644
    with pytest.raises(ValueError, match='Unregistered'):
        registered_source_modes(entries, {'linked.go':'664'})
    with pytest.raises(ValueError, match='Unregistered'):
        registered_source_modes(entries, {'probe.go':'777'})
