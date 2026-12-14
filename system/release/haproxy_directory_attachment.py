"""Read-only qualification of the four-stage HAProxy directory receipt."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

CASE="RW-HAPROXY-0D540394"
STAGES={"source-extract","candidate-build","native-control","native-trigger"}
IMAGES={"source-extract":"secure_extractor_image","candidate-build":"build_image",
        "native-control":"runtime_image","native-trigger":"runtime_image"}
HEX=re.compile(r"[0-9a-f]{64}")


def file_bytes(path,root):
    if (path.is_symlink() or not path.is_file() or path.resolve()!=path
            or not path.is_relative_to(root) or path.stat().st_size>16*1024**2):
        raise ValueError("HAProxy result is missing, redirected or too large")
    return path.read_bytes()


def verify(root, approved_scope_sha256, approved_patch):
    if root.is_symlink():
        raise ValueError("Receipt root redirected")
    root=root.resolve(strict=True)
    scope_bytes=file_bytes(root/"SCOPE.json",root)
    if not HEX.fullmatch(approved_scope_sha256) or sha256(scope_bytes).hexdigest()!=approved_scope_sha256:
        raise ValueError("HAProxy scope digest mismatch")
    scope=json.loads(scope_bytes)
    if scope["case"]!=CASE or scope["reference"]!=approved_patch or not HEX.fullmatch(approved_patch):
        raise ValueError("HAProxy wrong case or candidate")
    result_path=root/"native/score.json"
    result_bytes=file_bytes(result_path,root)
    raw=json.loads(result_bytes)
    result=raw["routing_binding"]
    if (raw["case_id"]!=CASE or raw["patch_sha256"]!=approved_patch
            or result["adapter_sha256"]!=scope["adapter"]
            or result["native_manifest_sha256"]!=raw["manifest_sha256"]):
        raise ValueError("HAProxy result is misplaced or belongs to a different candidate")
    delegate=result_path.parent/"delegate-score.json"
    if result["delegate_score_path"]!=delegate.name:
        raise ValueError("HAProxy delegate escaped the native directory")
    if sha256(file_bytes(delegate,root)).hexdigest()!=result["delegate_score_sha256"]:
        raise ValueError("HAProxy delegate result changed")
    closure=json.loads(file_bytes(root/"CLOSURE.json",root))
    if set(closure)!=STAGES or any(c["closed"] is not True or c["forced_after_supervision"] is not False
                                 for c in closure.values()):
        raise ValueError("HAProxy requires four naturally closed runtime stages")
    for stage in STAGES:
        marker=file_bytes(root/"runtime"/(stage+".json"),root)
        identity=json.loads(marker)
        if (sha256(marker).hexdigest()!=closure[stage]["ownership_sha256"] or identity["stage"]!=stage
                or identity["image"]!=scope["runtime_images"][IMAGES[stage]]["local_id"]):
            raise ValueError(f"Wrong HAProxy runtime identity for {stage}")
    return {"case_id":CASE,"native_status":raw["status"],"candidate_sha256":approved_patch,
            "scope_sha256":approved_scope_sha256,"result_sha256":sha256(result_bytes).hexdigest(),
            "closed_phases":sorted(closure),"new_native_calls":0}


if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1]),sys.argv[2],sys.argv[3]),indent=2))
