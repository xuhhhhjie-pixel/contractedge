from hashlib import sha256
import json

import pytest

from haproxy_directory_attachment import CASE, IMAGES, STAGES, verify


def put(path,row):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(row))
    return sha256(path.read_bytes()).hexdigest()


def test_four_stages_and_relative_delegate(tmp_path):
    patch="a"*64
    manifest="b"*64
    images={name:{"local_id":"sha256:"+str(i)*64} for i,name in enumerate(sorted(set(IMAGES.values())),1)}
    scope=put(tmp_path/"SCOPE.json",{"case":CASE,"reference":patch,"adapter":"c"*64,
                                    "runtime_images":images})
    phases={}
    for stage in STAGES:
        marker=put(tmp_path/"runtime"/(stage+".json"),{"stage":stage,"image":images[IMAGES[stage]]["local_id"]})
        phases[stage]={"closed":True,"forced_after_supervision":False,"ownership_sha256":marker}
    put(tmp_path/"CLOSURE.json",phases)
    delegate=put(tmp_path/"native/delegate-score.json",{"status":"PASS"})
    raw={"case_id":CASE,"status":"PASS","patch_sha256":patch,"manifest_sha256":manifest,
         "routing_binding":{"adapter_sha256":"c"*64,"native_manifest_sha256":manifest,
                            "delegate_score_path":"delegate-score.json","delegate_score_sha256":delegate}}
    put(tmp_path/"native/score.json",raw)
    assert set(verify(tmp_path,scope,patch)["closed_phases"])==STAGES
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="redirected"):
        verify(alias,scope,patch)
    routing = dict(raw["routing_binding"], delegate_score_path=str(tmp_path/"native/delegate-score.json"))
    put(tmp_path/"native/score.json", dict(raw, routing_binding=routing))
    with pytest.raises(ValueError, match="delegate"):
        verify(tmp_path,scope,patch)
    put(tmp_path/"native/score.json",raw)
    phases["native-trigger"]["forced_after_supervision"]=True
    put(tmp_path/"CLOSURE.json",phases)
    with pytest.raises(ValueError,match="naturally closed"):
        verify(tmp_path,scope,patch)
