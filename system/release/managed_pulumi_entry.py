"""Private engineering entry for the registered native Pulumi release."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import sys

from pulumi_owned_callback import callback
from pulumi_runtime_ownership import CASE, digest, durable_json, reconcile
from owned_score_runtime_cleanup import docker

HEX=re.compile(r"[a-f0-9]{64}")
ROLES={"candidate","oracle"}
SCORE_CATEGORIES={"PASS","SEMANTIC_FAIL","INVALID_OBSERVATION","BUILD_FAIL",
                  "BUDGET_EXCEEDED","EXECUTION_FAIL","INFRA_ERROR","INVALID_PATCH"}


def checked_relative(root, relative, expected):
    name=Path(relative)
    if name.is_absolute() or '..' in name.parts or not HEX.fullmatch(expected):
        raise ValueError("UNTRUSTED_PULUMI_ASSET_ID")
    entry=root/name
    if entry.resolve(strict=True)!=entry or not entry.is_file() or digest(entry)!=expected:
        raise ValueError("PULUMI_ASSET_DIGEST_MISMATCH")
    return entry


def load_scope(root, scope_path, expected, patch):
    if not HEX.fullmatch(expected) or scope_path.is_symlink() or digest(scope_path)!=expected:
        raise ValueError("PULUMI_SCOPE_MISMATCH")
    scope=json.loads(scope_path.read_bytes())
    if (scope["case_id"]!=CASE or scope["identity_kind"]!="ENGINEERING_ONLY"
            or patch.is_symlink() or digest(patch)!=scope["patch_sha256"]
            or set(scope["images"])!=ROLES):
        raise ValueError("PULUMI_SCOPE_OR_REFERENCE_MISMATCH")
    files={name:checked_relative(root,name,sha) for name,sha in scope["assets"].items()}
    portable=files["portable_runner_v2.py"]
    native=files["runner.py"]
    if portable.parent!=root or native.parent!=root:
        raise ValueError("PULUMI_NATIVE_ROUTE_ROOT_MISMATCH")
    frozen=json.loads(files["freeze.json"].read_bytes())["inputs_sha256"]
    if any(scope["assets"].get(key)!=value for key,value in frozen.items()):
        raise ValueError("PULUMI_FROZEN_INPUTS_INCOMPLETE")
    if scope["assets"]["entrypoint-output-transfer-v1.sh"]!=scope["shim_sha256"]:
        raise ValueError("PULUMI_SHIM_NOT_IN_SCOPE")
    for image in scope["images"].values():
        if (not re.fullmatch(r"[^\s@]+@sha256:[a-f0-9]{64}",image["image_ref"])
                or not re.fullmatch(r"sha256:[a-f0-9]{64}",image["image_id"])):
            raise ValueError("PULUMI_RUNTIME_IMAGE_NOT_PINNED")
    return scope,portable


def close_scoped_runtimes(result_root, scope, invoke=docker):
    images={role:image["image_ref"] for role,image in scope["images"].items()}
    rows={}
    marker_paths=sorted(result_root.glob("evidence-*/owned-container-*.json"))
    for marker in marker_paths:
        if marker.parent.is_symlink() or marker.parent.resolve().parent!=result_root:
            raise ValueError("PULUMI_RUNTIME_OUTSIDE_CURRENT_RESULT")
        record=reconcile(marker,scope["patch_sha256"],images,invoke)
        if record["role"] in rows or record["status"]=="NO_CID_FILE":
            raise ValueError("PULUMI_CONTAINER_CLOSURE_INCOMPLETE")
        rows[record["role"]]=record
    if rows.keys()==ROLES and len({row["container_id"] for row in rows.values()})!=2:
        raise ValueError("PULUMI_CONTAINER_ID_REUSED")
    return rows


def run(root, patch, result_root, scope_path, expected):
    root, result_root = root.resolve(strict=True), result_root.resolve(strict=True)
    if root==result_root or any(result_root.iterdir()):
        raise ValueError("PULUMI_RESULT_DIRECTORY_MUST_BE_DISTINCT_AND_EMPTY")
    scope,portable=load_scope(root,scope_path,expected,patch)
    module_spec=importlib.util.spec_from_file_location("locked_pulumi_portable",portable)
    module=importlib.util.module_from_spec(module_spec)
    args=sys.argv[:]
    old_path=sys.path[:]
    result=result_root/"native-score.json"
    try:
        sys.path[:0]=[str(root)]
        module_spec.loader.exec_module(module)
        if Path(module.runner.__file__).resolve()!=root/"runner.py":
            raise ValueError("PULUMI_IMPORTED_WRONG_NATIVE_RUNNER")
        module.run_container=callback(result_root,root,scope)
        sys.argv=[str(portable),"--patch",str(patch),"--output",str(result)]
        module.main()
    finally:
        sys.argv[:]=args
        sys.path[:]=old_path
        rows=close_scoped_runtimes(result_root,scope)
        durable_json(result_root/"RESOLVED_RUNTIME_CLOSURE.json",
                     {"engineering_only":True,"patch_sha256":scope["patch_sha256"],"scope_sha256":expected,
                      "roles":rows,"formal_scores":0})
    raw=json.loads(result.read_bytes())
    if (raw["case_id"]!=CASE or raw["patch_sha256"]!=scope["patch_sha256"]
            or raw["adapter_sha256"]!=scope["assets"]["adapter.json"]
            or raw["status"] not in SCORE_CATEGORIES
            or (raw["status"] in {"PASS","SEMANTIC_FAIL","INVALID_OBSERVATION"} and rows.keys()!=ROLES)):
        raise ValueError("PULUMI_NATIVE_RESULT_BINDING_FAILED")
    return raw["status"]


def main():
    if os.environ.get("CE_ENGINEERING_ONLY")!="1":
        raise SystemExit("This entry requires isolated engineering mode")
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("assets","patch","result","scope"):
        parser.add_argument(f"--{name}",required=True,type=Path)
    parser.add_argument("--scope-sha256",required=True)
    args=parser.parse_args()
    def interrupt(signal_number, _frame):
        raise InterruptedError(f"Pulumi engineering supervisor interrupted by signal {signal_number}")
    for signum in (signal.SIGTERM,signal.SIGINT):
        signal.signal(signum,interrupt)
    print(run(args.assets,args.patch,args.result,args.scope,args.scope_sha256))

if __name__=="__main__":
    main()
