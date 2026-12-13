"""Fail-closed checks without a Docker dispatch."""
from copy import deepcopy
from pathlib import Path

import pytest

import owned_haproxy as guard

CASE = "RW-HAPROXY-HASH-NUMERIC-001"
STAGE = "native-trigger"
IMAGE = "sha256:" + "2" * 64
NATIVE_TOKEN = "a" * 32


@pytest.fixture
def root(tmp_path):
    (tmp_path/"native").mkdir()
    (tmp_path/"fixture/source").mkdir(parents=True)
    guard.persist(tmp_path/"SCOPE.json", {"case":CASE, "images":{STAGE:IMAGE}})
    return tmp_path


def request(root):
    return ["run","--cidfile",str(root/"native"/(STAGE+".cid")), "--label",f"contractedge.case={CASE}",
            "--label",f"contractedge.token={NATIVE_TOKEN}", *guard.ISOLATION,
            "-v",f'{root/"fixture/source"}:/native:ro',IMAGE,"/bin/sh","-c","exit 0"]


def setup(root):
    assert guard.reserve(root,request(root))[0]=="/usr/bin/docker"
    return guard.read(root/(STAGE+".owner.json"))


def test_duplicate_and_escape_denied(root):
    altered=request(root)
    altered[18]=f"{root.parent}:/native:ro"
    with pytest.raises(ValueError,match="outside"):
        guard.reserve(root,altered)
    altered=request(root)
    altered[8]="--network=host"
    with pytest.raises(ValueError,match="Changed native isolation"):
        guard.reserve(root,altered)
    setup(root)
    with pytest.raises(FileExistsError):
        guard.reserve(root,request(root))


def test_no_cid_no_container_is_unknown(root, monkeypatch):
    record=setup(root)
    monkeypatch.setattr(guard,"lookup",lambda name:(None,None))
    with pytest.raises(ValueError,match="outcome is still unknown"):
        guard.recover(root,record)


def test_image_native_case_token_and_owner_all_required(root):
    record=setup(root)
    identity="d"*64
    instance = {"Id":identity,"Name":"/"+record["name"],"Image":IMAGE,
                "Config":{"Labels":{"contractedge.case":CASE,"contractedge.token":NATIVE_TOKEN,
                                    "ce.recovery.owner":record["owner"],"ce.recovery.stage":STAGE}}}
    guard.verify(record,instance,identity)
    for field in instance["Config"]["Labels"]:
        foreign=deepcopy(instance)
        foreign["Config"]["Labels"][field]="wrong"
        with pytest.raises(ValueError,match="durable reservation"):
            guard.verify(record,foreign,identity)
    with pytest.raises(ValueError,match="durable reservation"):
        guard.verify(record,{**instance,"Image":"sha256:"+"1"*64},identity)
    with pytest.raises(ValueError,match="CID differs"):
        guard.verify(record,instance,"f"*64)


@pytest.mark.parametrize("reserved", [False, True])
def test_native_directory_redirection_denied(root, reserved):
    if reserved:
        record = setup(root)
    (root/"native").rename(root/"redirect")
    (root/"native").symlink_to(root/"redirect", target_is_directory=True)
    with pytest.raises(ValueError, match="native CID"):
        if reserved:
            guard.bound_cid(root, record)
        else:
            guard.reserve(root, request(root))
