import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from managed_pulumi_entry import CASE, close_scoped_runtimes, load_scope
from pulumi_runtime_ownership import digest


def case_fixture(tmp_path):
    assets=tmp_path/"assets"
    assets.mkdir()
    files=("runner.py","portable_runner_v2.py","adapter.json","freeze.json","entrypoint-output-transfer-v1.sh")
    for name in files:
        (assets/name).write_text("{}")
    (assets/"freeze.json").write_text('{"inputs_sha256":{}}')
    patch=tmp_path/"reference.patch"
    patch.write_text("fixture")
    scope={"case_id":CASE,"identity_kind":"ENGINEERING_ONLY","patch_sha256":digest(patch),
           "images":{r:{"image_ref":r+"@sha256:"+str(i)*64,"image_id":"sha256:"+str(i)*64}
                     for i,r in enumerate(("candidate","oracle"),1)},
           "assets":{f:digest(assets/f) for f in files}}
    scope["shim_sha256"]=scope["assets"]["entrypoint-output-transfer-v1.sh"]
    path=tmp_path/"SCOPE.json"
    path.write_text(json.dumps(scope))
    return assets,patch,path,scope


def test_scope_requires_lock_and_complete_native_inputs(tmp_path):
    assets,patch,scope_file,_=case_fixture(tmp_path)
    scope_hash=digest(scope_file)
    load_scope(assets,scope_file,scope_hash,patch)
    (assets/"freeze.json").write_text('{"inputs_sha256":{"assets/missing":"bad"}}')
    with pytest.raises(ValueError,match="ASSET_DIGEST"):
        load_scope(assets,scope_file,scope_hash,patch)
    patch.write_text("another candidate")
    with pytest.raises(ValueError,match="REFERENCE_MISMATCH"):
        load_scope(assets,scope_file,scope_hash,patch)


def test_close_refuses_an_unidentified_partial_launch(tmp_path):
    _,_,_,scope=case_fixture(tmp_path)
    evidence=tmp_path/"evidence-qualified"
    evidence.mkdir()
    state=evidence/"owned-container-candidate.json"
    state.write_text(json.dumps({"case_id":CASE,"role":"candidate",
        "name":"ce-pulumi4426-v3-"+"a"*16,
        "patch_sha256":scope["patch_sha256"],"image_ref":scope["images"]["candidate"]["image_ref"]}))
    def absent(*args):
        return CompletedProcess(args,1,"",f"Error: No such container: {args[-1]}")
    with pytest.raises(ValueError,match="CLOSURE_INCOMPLETE"):
        close_scoped_runtimes(tmp_path,scope,absent)
    Path(state.with_suffix(".cid")).write_text("3"*64)
    assert close_scoped_runtimes(tmp_path,scope,absent)["candidate"]["container_id"]=="3"*64
