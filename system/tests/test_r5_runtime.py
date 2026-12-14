"""Exercise host-side scoring boundaries with neutral local records only."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import r5_runtime as rt


@pytest.fixture
def owned(tmp_path):
    stage = "candidate-build"
    scope = {"case_id": "RW-HAPROXY-REDIRECT-QS-001", "kind": "routed",
             "patch_sha256": "a"*64, "stages": {stage: {"local_id": "sha256:"+"b"*64}}}
    (tmp_path / "work/native/original").mkdir(parents=True)
    rt.persist(tmp_path / "work/SCOPE.json", scope)
    path = tmp_path / "work/native/original" / (stage+".cid")
    path.write_text("c"*64)
    token = "d"*32
    item = rt.register(tmp_path, stage, "e"*32, "ce-r5-"+"e"*32, token)
    labels = {"ce.r5.owner": item["owner"], "ce.r5.stage": stage, "ce.r5.patch": "a"*64,
              "contractedge.case": scope["case_id"], "contractedge.token": token}
    info = {"Name": "/"+item["name"], "Id": "c"*64, "Image": item["image"], "Config": {"Labels": labels}}
    return item, info, path


def test_write_once_and_reconcile(tmp_path, owned, monkeypatch):
    item, info, _ = owned
    with pytest.raises(FileExistsError):
        rt.register(tmp_path, item["stage"], "e"*32, item["name"], item["token"])
    actions = []
    monkeypatch.setattr(rt, "inspect", lambda k: None if actions else info)
    monkeypatch.setattr(rt, "remove", actions.append)
    assert rt.clean(tmp_path)["reports"][0]["status"] == "REMOVED_EXACT_OWNED_CONTAINER"
    assert actions == [info["Id"]]
    assert rt.clean(tmp_path)["reports"][0]["status"] == "ALREADY_REMOVED"
    assert len(actions) == 1


@pytest.mark.parametrize("field", ["Name","Id","Image","ce.r5.owner","ce.r5.stage",
                                   "ce.r5.patch","contractedge.case","contractedge.token"])
def test_never_remove_other_runtime(tmp_path, owned, monkeypatch, field):
    item, info, _ = owned
    (info if field in info else info["Config"]["Labels"])[field] = "1"*64
    monkeypatch.setattr(rt, "inspect", lambda k: info)
    monkeypatch.setattr(rt, "remove", lambda k: pytest.fail("Foreign container removal"))
    assert rt.clean(tmp_path)["failures"]


def test_missing_daemon_never_counts_as_absence(tmp_path, owned, monkeypatch):
    def down(_):
        raise OSError("Docker daemon unreachable")
    monkeypatch.setattr(rt, "inspect", down)
    assert rt.clean(tmp_path)["failures"]


@pytest.mark.parametrize("bad", ["redirect","bad-cid","lost","wrong-stage","partial","missing-scope"])
def test_incomplete_or_redirected_record(tmp_path, owned, monkeypatch, bad):
    item, info, cid = owned
    monkeypatch.setattr(rt, "inspect", lambda k: None)
    if bad == "redirect":
        linked = tmp_path / "other"
        cid.rename(linked)
        cid.symlink_to(linked)
    if bad == "bad-cid":
        cid.write_text("short")
    if bad == "lost":
        cid.unlink()
    if bad == "missing-scope":
        (tmp_path / "work/SCOPE.json").unlink()
    if bad in ("wrong-stage","partial"):
        record = next(tmp_path.glob("owned-container-*.json"))
        record.write_text("{" if bad == "partial" else json.dumps(dict(item, stage="other")))
    assert rt.clean(tmp_path)["failures"]


def test_process_exit_requires_confirmed_absence(tmp_path, owned, monkeypatch):
    monkeypatch.setattr(rt, "inspect", lambda k: owned[1])
    monkeypatch.setattr(rt, "remove", lambda k: None)
    assert rt.clean(tmp_path)["failures"]


def test_output_and_parent_must_be_plain_paths(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    for name in ("../bad", "/bad", "link/bad"):
        with pytest.raises(ValueError):
            rt.safe(tmp_path, name)


def test_duplicate_broken_material_is_deduplicated(tmp_path):
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "0").write_bytes(b"source")
    h = hashlib.sha256(b"source").hexdigest()
    spec = {"files":{"inputs/0":h}, "projection":{"x/a":"inputs/0","x/b":"inputs/0"},
            "locks":["execution"]}
    target = tmp_path / "target"
    rt.project(source.parent, target, spec)
    assert [rt.digest(target / "x" / k) for k in "ab"] == [h, h]
    assert not (target / "x/a").stat().st_mode & 0o222
    assert (target / "execution").stat().st_mode & 0o700 == 0o700
    with pytest.raises(FileExistsError):
        rt.project(source.parent, target, spec)
    (source / "0").write_bytes(b"other")
    with pytest.raises(ValueError):
        rt.project(source.parent, tmp_path / "changed", spec)
