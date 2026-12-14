"""Bridge five bound file and directory delegates to native-release-score.

A deployment contains a sealed manifest and the original inputs. No reference,
candidate, grade or credentials are stored in the deployment by this adapter.
"""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from file_result_handoff import attest
from haproxy_directory_attachment import verify as verify_direct
from r5_runtime import (CASES, ISTIO, PHASES, cidfile, clean, digest, persist, project, proxy,
                        read, read_cid, require, safe, validate)


DIR = Path(__file__).resolve().parent
SCHEMA = "contractedge.r5_directory_result.v1"
BINDING = "contractedge.r5_immutable_delegate.v1"
HA_CODES = {"PASS": 0, "SEMANTIC_FAIL": 1, "INVALID_PATCH": 2, "INFRA_ERROR": 3, "BUILD_FAIL": 4}
FILE_CODES = {"PASS": 0, "SEMANTIC_FAIL": 0, "INVALID_PATCH": 0, "INFRA_ERROR": 82,
              "INVALID_OBSERVATION": 82, "EXECUTION_FAIL": 82}
EXITS = {"file": FILE_CODES, "direct": HA_CODES,
         "routed": {**{k: int(k != "PASS") for k in HA_CODES}, "EXECUTION_FAIL": 1}}
SEMANTIC = {"PASS": "ALL_EXPECTED_CELLS_MATCH", "SEMANTIC_FAIL": "REQUIRED_BEHAVIOR_FAILED"}


def result_contract(kind):
    return {"schema_version": SCHEMA, "bindings": {"case_id": "case", "patch_sha256": "patch",
            "source_archive_sha256": "broken", "adapter_sha256": "adapter"},
            "statuses": {k: {"exit_codes": [v], "reason_codes": ["R5_"+k]}
                         for k, v in EXITS[kind].items()}}


def input_spec():
    spec = read(DIR/"NATIVE.json")
    require(spec["schema_version"] == BINDING and CASES[spec["case_id"]] == spec["kind"]
            and set(spec["stages"]) == set(PHASES[spec["kind"]]), "Wrong release schema or stages")
    for k, expected in spec["files"].items():
        require(digest(safe(DIR, k)) == expected, "Modified delegate input")
    require(spec["files"][spec["adapter"]] == spec["adapter_sha256"]
            and spec["files"][spec["broken"]] == spec["broken_sha256"], "Unbound native inputs")
    return spec


def prepare(root, spec, patch, expected):
    work = root/"work"
    work.mkdir(mode=0o700)
    scope = {k: spec[k] for k in ("case_id", "kind", "stages", "adapter_sha256", "broken_sha256")}
    scope["patch_sha256"] = expected
    for name in ("bin", "scratch", "runtime"):
        (work/name).mkdir(mode=0o700)
    shim = work/"bin/docker"
    wire = shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "--proxy", str(root)])
    shim.write_text("#!/bin/sh\nexec "+wire+' "$@"\n')
    shim.chmod(0o500)
    persist(root/"invocation.json", dict(case_id=spec["case_id"], patch_sha256=expected,
            output=str(root), deployment_sha256=digest(DIR/"NATIVE.json"), uid=os.getuid()))
    if spec["kind"] == "file":
        runner = safe(DIR, spec["driver_dir"])
        cache = safe(DIR, spec["cache"])
        require(cache.is_dir(), "A verified, pre-expanded cache is required")
        scope.update(runner_directory=str(runner), cache=str(cache), runtime_images=spec["stages"],
                     cache_sha256=spec["cache_sha256"])
        cmd = [str(safe(DIR, spec["delegate"])), "--patch", str(patch), "--output", str(work/"score.json")]
    else:
        package = work/"package"
        project(DIR, package, spec)
        delegate = safe(package, spec["delegate"])
        if spec["kind"] == "direct":
            scope.update(case=spec["case_id"], reference=expected, adapter=spec["adapter_sha256"],
                         runtime_images=spec["runtime_images"])
            cmd = [str(delegate), "--patch", str(patch), "--output", str(work/"native")]
        else:
            binding = read(safe(DIR, spec["origin"]))
            home = safe(package, spec["delegate_dir"])
            require(binding["case_id"] == spec["case_id"]
                    and binding["supervisor_sha256"] == digest(delegate)
                    and all(digest(safe(home,k)) == v for k,v in binding["delegate_identity"].items()),
                    "HAProxy delegate no longer matches original binding")
            active = work/"runtime-binding.json"
            persist(active, dict(binding, delegate_path=str(home)))
            scope["binding_sha256"] = digest(active)
            cmd = [str(delegate), "--binding", str(active), "--binding-sha256", digest(active),
                   "--patch", str(patch), "--output", str(work/"native")]
    persist(work/"SCOPE.json", scope)
    return [sys.executable, "-B", *cmd], scope


def verify_closure(root, scope, status, evidence):
    require(evidence["failures"] == [], "Unresolved container state")
    work = root/"work"
    covered = {}
    for item in evidence["reports"]:
        stage = item["stage"]
        marker = work / "runtime" / (stage+".json")
        require(stage in scope["stages"], "Unknown phase")
        validate(scope, read(marker))
        require(stage not in covered and stage in scope["stages"]
                and item["patch_sha256"] == scope["patch_sha256"]
                and item["status"] == "ALREADY_REMOVED" and item["closed"] is True
                and item["ownership_sha256"] == digest(marker)
                and Path(item["state"]) == root/("owned-container-"+stage+".json")
                and digest(Path(item["state"])) == digest(marker)
                and item["container_id"] and item["container_id"] == read_cid(cidfile(root, scope, stage))
                and all(item["container_id"] != rec["container_id"] for rec in covered.values()), "Unverified native shutdown")
        covered[stage] = dict(closed=True, forced=False, forced_after_supervision=False,
                              container_id=item["container_id"],
                              ownership_sha256=digest(marker))
    require(set(covered) == {p.stem for p in (work/"runtime").glob("*.json")},
            "Uncovered runtime records")
    if status in SEMANTIC or (scope["kind"] == "routed" and status == "EXECUTION_FAIL"):
        require(set(covered) == set(scope["stages"]), "Incomplete behavioral evidence")
    if status == "BUILD_FAIL":
        expected = set(PHASES[scope["kind"]]) - {"native-control", "native-trigger"}
        require(set(covered) == expected, "Unconfirmed build stage")
    if status == "INVALID_PATCH":
        require(not covered, "Invalid patch unexpectedly entered runtime")
    persist(work/"CLOSURE.json", covered)


def check_ha(work, spec, scope, result, status, reports):
    sub = work/"native"
    inner = result
    if scope["kind"] == "routed":
        sub = sub/"original"
        path = sub/"score.json"
        inner = read(path)
        require(result["runner_sha256"] == spec["supervisor_sha256"]
                and result["scoring_binding_sha256"] == scope["binding_sha256"]
                and result["delegate_score_sha256"] == digest(path)
                and result["legacy_status"] == inner["status"]
                and type(result["delegate_exit"]) is int
                and result["delegate_exit"] == HA_CODES[inner["status"]], "Routed identity differs")
        # The published outer classifier remains authoritative. Reclassification
        # must never elevate a failed or incomplete original result to PASS.
        require(status == inner["status"] or (status in {"SEMANTIC_FAIL", "INFRA_ERROR", "EXECUTION_FAIL"}
                and inner["status"] in {"PASS", "SEMANTIC_FAIL"}), "Invalid status transition")
        require(digest(sub/"submission.patch") == scope["patch_sha256"], "Another submission")
    elif status in SEMANTIC:
        verify_direct(work, digest(work/"SCOPE.json"), scope["patch_sha256"])
    routing = inner["routing_binding"]
    require(inner["case_id"] == scope["case_id"] and inner["schema_version"] == "contractedge.case_score.v2"
            and inner["patch_sha256"] == scope["patch_sha256"]
            and inner["manifest_sha256"] == spec["native_manifest_sha256"]
            and routing["adapter_sha256"] == scope["adapter_sha256"]
            and routing["wrapper_sha256"] == spec["wrapper_sha256"], "Wrong HAProxy native identity")
    if status in SEMANTIC or status in {"BUILD_FAIL", "EXECUTION_FAIL"}:
        require(inner["protected_integrity"] is True, "Protected runtime assets changed")
        closed = inner["owned_container_cleanup"]
        expected = {i["stage"]: i["container_id"] for i in reports}
        require(len(closed) == len(expected) and {v["stage"]: v["cid"] for v in closed} == expected,
                "Native and outer container identities differ")
        for item in closed:
            marker = read(work/"runtime"/(item["stage"]+".json"))
            require(item["absent"] is True and item["case_id"] == scope["case_id"]
                    and item["token"] == marker["token"] and item["labels_verified"] is True
                    and item["remove_exit"] == 0, "Unconfirmed HAProxy closure")


def validate_file_outcome(raw):
    status = raw["status"]
    permitted = (0, 1) if raw["case_id"] == ISTIO and status == "SEMANTIC_FAIL" else (0,)
    require(raw["reason_code"] == SEMANTIC[status]
            and type(raw["candidate_exit_code"]) is int and raw["candidate_exit_code"] in permitted
            and type(raw["evaluator_exit_code"]) is int
            and raw["evaluator_exit_code"] == int(status != "PASS"),
            "Contradictory candidate or evaluator exit")


def normalize(root, spec, scope, code, closure):
    work = root/"work"
    raw_file = work/("score.json" if scope["kind"] == "file" else "native/score.json")
    raw = read(raw_file)
    status = raw["status"]
    if scope["kind"] == "routed":
        require(status in {*HA_CODES, "RUN_FAIL"}, "Unknown forwarded result")
        if status == "RUN_FAIL":
            status = "EXECUTION_FAIL"
    require(raw["case_id"] == scope["case_id"] and type(code) is int
            and code == EXITS[scope["kind"]][status], "Wrong case, status or delegate exit")
    verify_closure(root, scope, status, closure)
    if scope["kind"] == "file":
        require(raw["patch_sha256"] == scope["patch_sha256"], "Unbound file submission")
        if status in SEMANTIC:
            validate_file_outcome(raw)
            attest(work, scope, scope["patch_sha256"])
            patch = safe(work/"evidence", raw["run_id"]+"/candidate.patch")
            require(digest(patch) == scope["patch_sha256"]
                    and read(Path(raw["identity_path"]))["candidate_exit_code"] == raw["candidate_exit_code"],
                    "Evidence patch or exit mismatch")
    else:
        check_ha(work, spec, scope, raw, status, closure["reports"])
    return dict(schema_version=SCHEMA, case_id=scope["case_id"], status=status, passed=status == "PASS",
                reason_code="R5_"+status, source_archive_sha256=scope["broken_sha256"],
                patch_sha256=scope["patch_sha256"], adapter_sha256=scope["adapter_sha256"],
                native_exit=code, original_status=raw["status"], native_result_sha256=digest(raw_file),
                native_reason=raw.get("reason_code"), closure_sha256=digest(work/"CLOSURE.json"))


def run(patch, target):
    spec = input_spec()
    require(target == target.resolve() and not patch.is_symlink(), "Invalid execution path")
    expected = digest(patch)
    target.mkdir(mode=0o700)
    cmd, scope = prepare(target, spec, patch, expected)
    work = target / "work"
    env = dict(HOME=str(work), LANG="C.UTF-8", TMPDIR=str(work/"scratch"),
               PATH=str(work/"bin")+":/usr/bin:/bin", DOCKER_HOST=os.environ["DOCKER_HOST"],
               PYTHONDONTWRITEBYTECODE="1")
    with (work/"delegate.stdout").open("xb") as out, (work/"delegate.stderr").open("xb") as err:
        code = subprocess.run(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, umask=0o022).returncode
    closure = clean(target)
    persist(target/"native-owned-closure.json", closure)
    require(read(work/"SCOPE.json") == scope and digest(patch) == expected,
            "Submission or runtime scope changed")
    value = normalize(target, spec, scope, code, closure)
    persist(target/"score.json", value)
    return code


def main():
    if sys.argv[1:2] == ["--proxy"]:
        proxy(Path(sys.argv[2]), sys.argv[3:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--patch", "--output", "--root"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.root is not None:
        require(args.patch is None and args.output is None, "Cleanup cannot invoke a delegate")
        receipt = clean(args.root)
        print(json.dumps(receipt, sort_keys=True))
        return 2 if receipt["failures"] else 0
    require(args.patch is not None and args.output is not None, "Missing input or output")
    return run(args.patch, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
