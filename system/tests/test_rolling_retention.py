import json
from hashlib import sha256
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'release'))
import rolling_retention as rt


def write(path, record):
    path.write_text(json.dumps(record))


@pytest.fixture
def sealed(tmp_path):
    live, independent = tmp_path/'live-example', tmp_path/'score-example'
    source = live/'clean-broken/source'
    source.mkdir(parents=True)
    independent.mkdir()
    write(source.parent/'workspace.json',{'source_root':str(source)})
    (source/'entry').write_bytes(b'ordinary sealed replay\n'*10000)
    (source/'entry').chmod(0o755)
    (source/'link').symlink_to('entry')
    (source/'.git').mkdir()
    (source/'.git/HEAD').write_text('tracked baseline ref\n')
    patch = b'candidate patch evidence'
    (live/'candidate.patch').write_bytes(patch)
    (live/'requests.json').write_text('["original wire"]')
    delivery = {'status':'SEALED','patch_sha256':sha256(patch).hexdigest(),
                'candidate_tree':'tree','replay_tree':'tree','final_source_sha256':rt.source_tree_sha(source)}
    write(live/'delivery.json',delivery)
    write(independent/'RESULT.json',{'status':'PASS','patch_sha256':delivery['patch_sha256']})
    return live, independent, source, delivery


def test_archive_preserves_replay_and_export_identity(sealed,tmp_path):
    live, score, source, delivery = sealed
    snapshot = rt.compute_snapshot(source).snapshot_id
    record = rt.compact(live,score,require_closed=lambda: None)
    assert not source.exists()
    assert (live/'requests.json').read_text()=='["original wire"]'
    assert rt.bound_snapshot(live,delivery)==snapshot
    unpacked = tmp_path/'isolated-restored'
    unpacked.mkdir()
    rt.run_tar('--extract','--gzip','--file',str(live/rt.ARCHIVE),'--directory',str(unpacked))
    restored = unpacked/'source'
    assert rt.source_tree_sha(restored)==delivery['final_source_sha256']
    assert (restored/'.git/HEAD').read_text()=='tracked baseline ref\n'
    assert rt.compact(live,score,require_closed=lambda: None)==record


def test_technical_failure_leaves_original(sealed):
    live, score, source, delivery = sealed
    write(score/'RESULT.json',{'status':'BUILD_FAIL','patch_sha256':delivery['patch_sha256']})
    with pytest.raises(ValueError,match='closed independent scoring'):
        rt.compact(live,score,require_closed=lambda: None)
    assert source.is_dir() and not (live/rt.ARCHIVE).exists()


def test_interruption_after_rename_can_resume(sealed,monkeypatch):
    live, score, source, delivery = sealed
    original = shutil.rmtree
    def interrupt(*args):
        raise InterruptedError()
    interrupt.avoids_symlink_attacks = original.avoids_symlink_attacks
    monkeypatch.setattr(shutil,'rmtree',interrupt)
    with pytest.raises(InterruptedError):
        rt.compact(live,score,require_closed=lambda: None)
    assert (source.parent/rt.TOMBSTONE).is_dir()
    assert rt.bound_snapshot(live,delivery)
    monkeypatch.setattr(shutil,'rmtree',original)
    rt.compact(live,score,require_closed=lambda: None)
    assert not (source.parent/rt.TOMBSTONE).exists()


@pytest.mark.parametrize('substitute',['archive','directory'])
def test_retirement_rejects_archive_tampering_or_replacement(sealed,substitute):
    live, score, source, delivery = sealed
    rt.compact(live,score,require_closed=lambda: None)
    if substitute=='archive':
        (live/rt.ARCHIVE).write_bytes(b'changed')
        with pytest.raises(ValueError,match='Archived replay identity'):
            rt.bound_snapshot(live,delivery)
    else:
        outside=live.parent/'must-stay'
        outside.mkdir()
        (source.parent/rt.TOMBSTONE).symlink_to(outside,target_is_directory=True)
        with pytest.raises(ValueError,match='unowned or redirected'):
            rt.compact(live,score,require_closed=lambda: None)
        assert outside.is_dir()


def test_old_live_has_no_archive_snapshot(sealed):
    live, _, source, delivery = sealed
    assert rt.bound_snapshot(live,delivery) is None and source.is_dir()


def test_nested_workspace_preserves_explicit_public_export(sealed):
    from export_arm_results import process_view

    live, score, source, delivery = sealed
    nested = source/'project'
    nested.mkdir()
    for name in ('entry','link','.git'):
        (source/name).rename(nested/name)
    write(source.parent/'workspace.json',{'source_root':str(nested)})
    assert rt.source_tree_sha(nested)==delivery['final_source_sha256']
    (live/'tools.jsonl').write_text(json.dumps({'sequence':1,
        'public_execution_receipt':{'snapshot_id':rt.compute_snapshot(nested).snapshot_id,
                                    'execution_status':'EXECUTION_PASS'}})+'\n')
    def export():
        return process_view(live,True,{'closed':True,'transport_entries':0},{},{},delivery,rolling=True)
    before = export()
    assert before['final_candidate_publicly_checked'] is True
    rt.compact(live,score,require_closed=lambda: None)
    assert export() == before


def test_replay_workspace_must_belong_to_the_frozen_role(sealed):
    live, score, source, _ = sealed
    write(source.parent/'workspace.json',{'source_root':str(live.parent)})
    with pytest.raises(ValueError,match='escaped the canonical'):
        rt.compact(live,score,require_closed=lambda: None)
    assert source.is_dir() and not (live/rt.ARCHIVE).exists()
