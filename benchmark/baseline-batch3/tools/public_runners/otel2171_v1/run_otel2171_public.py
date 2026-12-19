"""Public raw OTEL2171 runner proposal. Default: validate and write a plan only.

Execution uses public artifacts and general archive/container utilities only.
It never imports case_runner, score_case, an adapter, or a semantic evaluator.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

CASE = "RW-OTEL-OPERATOR-2171"
SOURCE = "227d14ae17a9f2d2f110d1a9e4e2095817913bde7e434f84d596597a865ca99f"
BUILD = ("go version\n"
         "go test -mod=readonly -p=2 -count=1 -v -run=^TestContractEdgeGenerateRawInputs$ ./internal/manifests/targetallocator\n"
         "cd cmd/otel-allocator\n"
         "go build -mod=readonly -p=2 -o /run/bin/otel-allocator .\n")
OBSERVE = ("cd /work/cmd/otel-allocator\n"
           "go test -mod=readonly -p=2 -count=1 -v -timeout=90s "
           "-run=^TestContractEdgeObserveRuntime$ /work/cmd/otel-allocator/target/contractedge_raw_test.go\n")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def confined(root, name):
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("unsafe public path")
    target = (root / relative).resolve(strict=True)
    if not target.is_relative_to(root.resolve()):
        raise ValueError("public path escapes root")
    return target


def put(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


@contextmanager
def runtime_directory(result, out):
    with tempfile.TemporaryDirectory(prefix="contractedge-public-otel2171-") as directory:
        try:
            yield Path(directory)
        except BaseException as error:
            result.update(status="EXECUTION_FAILED", failure_type=type(error).__name__, failure=str(error))
            # Persist the failure while runtime paths still exist.
            put(out / "public_execution.json", result)
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--public-root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--workspace", type=Path)
    p.add_argument("--tools-root", type=Path, help="General released tools directory; required for execution")
    a = p.parse_args()
    public = a.public_root.resolve(strict=True)
    selected = [json.loads(line) for line in (public / "manifest.jsonl").read_text().splitlines()
                if line.strip() and json.loads(line)["case_id"] == CASE]
    if len(selected) != 1 or selected[0]["source_sha256"] != SOURCE:
        raise ValueError("public case identity mismatch")
    row = selected[0]
    task = confined(public, row["task_path"])
    if sha(task / "manifest.json") != row["task_manifest_sha256"]:
        raise ValueError("public task manifest identity mismatch")
    manifest = json.loads((task / "manifest.json").read_text())
    if manifest["source_sha256"] != SOURCE:
        raise ValueError("public source identity mismatch")
    for name in manifest["files"]:
        if sha(confined(task, name)) != manifest["file_sha256"][name]:
            raise ValueError("public artifact identity mismatch: " + name)
    contract = json.loads((task / "execution_contract.json").read_text())
    out = a.output.resolve(strict=False)
    out.mkdir(parents=True, exist_ok=False)
    plan = {"case_id": CASE, "source_sha256": SOURCE,
            "task_manifest_sha256": row["task_manifest_sha256"],
            "public_task_path": row["task_path"], "runtime_image": contract["runtime_image"],
            "mode": "EXECUTE" if a.execute else "PLAN_ONLY",
            "build_command": ["bash", "-euc", BUILD],
            "observe_command": ["bash", "-euc", OBSERVE],
            "runtime_scope": contract["public_scope"], "source_mount_mode": "readonly",
            "dependency_mount_mode": "readonly", "network": "none",
            "candidate_cache": "fresh per invocation, shared by build and observer",
            "qualification": "UNEXECUTED_ISOLATED_PROPOSAL",
            "docker_requirement": "rootless daemon; default container UID maps to non-root host owner",
            "hidden_semantic_evaluation": "NOT_RUN", "private_materials_loaded": False}
    put(out / "public-plan.json", plan)
    if not a.execute:
        print(json.dumps({"status": "PUBLIC_PLAN_VALIDATED", "runtime_executed": False}))
        return 0
    if a.workspace is None or a.tools_root is None:
        raise ValueError("execution needs --workspace and --tools-root")
    if os.getuid() <= 0:
        raise ValueError("execute as a non-root host user")
    info = subprocess.run(["docker", "info", "--format={{json .SecurityOptions}}"],
                          capture_output=True, text=True, timeout=30, check=True)
    if not any("rootless" in value for value in json.loads(info.stdout)):
        raise ValueError("execution requires a rootless Docker daemon")
    sys.path.insert(0, str(a.tools_root.resolve(strict=True)))
    from scorer.executor import safe_extract_archive, run_container_bounded, source_tree_sha256

    workspace = a.workspace.resolve(strict=True)
    record = json.loads((workspace / "workspace.json").read_text())
    original = Path(record["source_root"]).resolve(strict=True)
    if (record["case_id"] != CASE or record["source_sha256"] != SOURCE
            or not original.is_relative_to(workspace)):
        raise ValueError("prepared workspace identity mismatch")
    result = {**plan, "status": "EXECUTION_FAILED", "runtime_executed": False, "stages": []}
    put(out / "public_execution.json", result)
    with runtime_directory(result, out) as tmp:
        source = tmp / "candidate"
        shutil.copytree(original, source, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        result["candidate_tree_sha256"] = source_tree_sha256(source)
        modules = safe_extract_archive(task / "gomod-v1.tar.gz", tmp / "modules",
                                       manifest["file_sha256"]["gomod-v1.tar.gz"])
        assets = safe_extract_archive(task / "toolchain/envtest-1.34.1-linux-amd64.tar.gz", tmp / "assets",
                                      manifest["file_sha256"]["toolchain/envtest-1.34.1-linux-amd64.tar.gz"])
        for producer, target in [("production_config_raw_test.go", contract["raw_builder_target"]),
                                 ("runtime_raw_test.go", contract["raw_observer_target"])]:
            target_path = source / target
            if (not target_path.parent.resolve(strict=True).is_relative_to(source)
                    or target_path.exists() or target_path.is_symlink()):
                raise ValueError("reserved observer path is occupied or escapes source")
            shutil.copy2(task / "public-observer" / producer, target_path)
        runtime_tree = source_tree_sha256(source)
        scratch = tmp / "run"
        scratch.mkdir()
        for name in ["bin", "configs", "gocache", "gotmp"]:
            (scratch / name).mkdir()
        resources = contract["resources"]
        common = ["docker", "run", "--rm", "--pull=never", "--read-only", "--network=none",
                  "--cap-drop=ALL", "--security-opt=no-new-privileges:true",
                  f"--cpus={resources['cpus']}",
                  f"--memory={resources['memory_bytes']}", f"--pids-limit={resources['pids']}",
                  "--log-driver=json-file", "--log-opt=max-size=1m", "--log-opt=max-file=1",
                  "--tmpfs=/tmp:rw,nosuid,nodev,exec,size=1g", "--workdir=/work"]
        for host, target, readonly in [(source, "/work", True), (modules, "/gomodcache", True),
                                        (assets, "/envtest", True), (task / "declarations", "/declarations", True),
                                        (scratch, "/run", False)]:
            if "," in str(host):
                raise ValueError("Docker bind source contains comma")
            common.append(f"--mount=type=bind,src={host},dst={target}" + (",readonly" if readonly else ""))
        for value in ["HOME=/tmp", "GOMODCACHE=/gomodcache", "GOCACHE=/run/gocache",
                      "GOTMPDIR=/run/gotmp", "GOMAXPROCS=2", "GOTOOLCHAIN=local", "GOPROXY=off",
                      "GOSUMDB=off", "CGO_ENABLED=0", "CONTRACTEDGE_DECLARATION_DIR=/declarations",
                      "CONTRACTEDGE_CONFIG_OUTPUT_DIR=/run/configs", "CONTRACTEDGE_CONFIG_INPUT_DIR=/configs",
                      "CONTRACTEDGE_TA_BINARY=/candidate/otel-allocator", "KUBEBUILDER_ASSETS=/envtest",
                      "OTELCOL_NAMESPACE=default"]:
            common.append("--env=" + value)

        def stage(name, command, timeout, extra=()):
            token = uuid.uuid4().hex
            cidfile = out / ("owned-" + token + ".cid")
            argv = [*common, "--cidfile=" + str(cidfile), "--label=contractedge.case=" + CASE,
                    "--label=contractedge.run-token=" + token,
                    *extra, contract["runtime_image"], "bash", "-euc", command]
            put(out / (name + ".command.json"), argv)
            try:
                run = run_container_bounded(argv, timeout, out, max_stdout_bytes=2*1024*1024,
                                             max_stderr_bytes=2*1024*1024)
            finally:
                cleanup = {"token": token, "cidfile": cidfile.name, "ownership_checked": False}
                if cidfile.is_file():
                    cid = cidfile.read_text().strip()
                    if len(cid) != 64 or any(c not in "0123456789abcdef" for c in cid):
                        raise ValueError("invalid owned container ID")
                    inspect = subprocess.run(["docker", "inspect", cid], capture_output=True,
                                             text=True, timeout=30, check=False)
                    cleanup.update(container_id=cid, inspect_exit_code=inspect.returncode)
                    if inspect.returncode == 0:
                        obj = json.loads(inspect.stdout)[0]
                        labels = obj.get("Config", {}).get("Labels", {})
                        if obj["Id"] != cid or labels.get("contractedge.case") != CASE or labels.get("contractedge.run-token") != token:
                            raise ValueError("owned container identity mismatch")
                        cleanup["ownership_checked"] = True
                        removal = subprocess.run(["docker", "rm", "-f", cid], capture_output=True,
                                                 text=True, timeout=30, check=False)
                        cleanup["remove_exit_code"] = removal.returncode
                        if removal.returncode:
                            put(out / (name + ".cleanup.json"), cleanup)
                            raise RuntimeError("owned container cleanup failed")
                put(out / (name + ".cleanup.json"), cleanup)
            evidence = asdict(run)
            for field in ["stdout", "stderr"]:
                path = out / (name + "." + field)
                path.write_text(evidence.pop(field))
                evidence[field + "_file"] = path.name
                evidence[field + "_sha256"] = sha(path)
            put(out / (name + ".container-result.json"), evidence)
            result["stages"].append({"name": name, "exit_code": run.returncode,
                                     "elapsed_seconds": run.elapsed_seconds,
                                     "timed_out": run.timed_out, "output_limited": run.output_limited})
            put(out / "public_execution.json", result)
            return run.returncode == 0 and not run.timed_out and not run.output_limited

        if not stage("native-build", BUILD, 1200):
            return 1
        # Remove build outputs from the observer's writable /run mount. Binding the
        # same file readonly elsewhere would still leave a writable /run alias.
        artifacts = tmp / "artifacts"
        artifacts.mkdir()
        shutil.move(str(scratch / "bin"), artifacts / "bin")
        shutil.move(str(scratch / "configs"), artifacts / "configs")
        binary = artifacts / "bin/otel-allocator"
        if not binary.is_file() or binary.is_symlink():
            raise ValueError("native candidate binary absent")
        result["candidate_binary_sha256"] = sha(binary)
        extra = [f"--mount=type=bind,src={binary},dst=/candidate/otel-allocator,readonly",
                 f"--mount=type=bind,src={artifacts / 'configs'},dst=/configs,readonly"]
        passed = stage("process-observation", OBSERVE, 300, extra)
        result["runtime_executed"] = result["stages"][-1]["exit_code"] not in (125, 126, 127)
        if source_tree_sha256(source) != runtime_tree or sha(binary) != result["candidate_binary_sha256"]:
            raise ValueError("readonly source or binary changed")
        for name in ["initial", "control", "trigger"]:
            path = artifacts / "configs" / (name + ".yaml")
            if path.is_symlink() or not path.is_file():
                raise ValueError("generated config absent or symlink")
            shutil.copy2(path, out / (name + "-generated.yaml"))
        result["status"] = "EXECUTION_PASS" if passed else "EXECUTION_FAILED"
        put(out / "public_execution.json", result)
        print(json.dumps({"status": result["status"], "hidden_semantic_evaluation": "NOT_RUN"}))
        return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
