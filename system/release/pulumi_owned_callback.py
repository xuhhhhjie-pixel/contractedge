"""Managed transport callback for an isolated Pulumi native qualification."""
import os
from pathlib import Path
import subprocess
import time

from pulumi_runtime_ownership import digest, durable_json, owned_launch, reconcile
from owned_score_runtime_cleanup import docker

BASE_FLAGS = ["--pull=never", "--network=none", "--read-only"]
SECURITY = ["--cap-drop=ALL", "--security-opt=no-new-privileges:true"]
TIMEOUTS = {"candidate": 5100, "oracle": 60}
TRANSPORT = "/work/.contractedge-deps/entrypoint-output-transfer-v1.sh"
NATIVE = "/work/.contractedge-deps/bridge/run.sh"


def bound_role(role, assets, evidence, image):
    if role == "candidate":
        mounts = {
            "/work": evidence / "source",
            "/work/.contractedge-deps/gomod": assets / "prepared-gomod",
            "/work/.contractedge-deps/bridge": assets / "public-bridge",
            "/work/.contractedge-deps/hook-chart": assets / "prepared-chart",
            "/work/.contractedge-deps/runtime": evidence / "runtime",
            TRANSPORT: assets / "entrypoint-output-transfer-v1.sh",
        }
        flags = [f"--user={os.getuid()}:{os.getgid()}", "--cpus=2", "--memory=6g",
                 "--memory-swap=6g", "--pids-limit=512", *SECURITY,
                 "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=512m", "-e", "HOME=/tmp", "-e", "GOENV=off"]
        command = ["sh", TRANSPORT]
    elif role == "oracle":
        mounts = {"/oracle": assets / "private-oracle",
                  "/observation.json": evidence / "observation.json"}
        flags = ["--cpus=1", "--memory=256m", "--pids-limit=64", *SECURITY]
        command = ["python3", "-I", "/oracle/verify.py", "/observation.json"]
    else:
        raise ValueError("UNREGISTERED_PULUMI_ROLE")
    mount_scope = {target: {"source": str(source),
                            "mode": "rw" if target.endswith("/runtime") else "ro"}
                   for target, source in mounts.items()}
    for target, item in mount_scope.items():
        flags.extend(["-v", f"<source>:{target}:{item['mode']}"])
    if role == "candidate":
        flags.extend(["-w", "/work/provider"])
    return {"flags": ["--name", "<runtime-name>", *BASE_FLAGS, *flags],
            "command": command, "mounts": mount_scope, **image}


def callback(output_root, assets, scope, *, execute=subprocess.run, inspect=docker):
    def run_container(argv, stdout, stderr, timeout, evidence, role):
        if (TIMEOUTS.get(role) != timeout or evidence.is_symlink()
                or evidence.resolve(strict=True).parent != output_root
                or stdout != evidence / (role + ".stdout")
                or stderr != evidence / (role + ".stderr")
                or argv[:2] != ["docker", "run"]
                or digest(evidence / "candidate.patch") != scope["patch_sha256"]):
            raise ValueError("PULUMI_NATIVE_INVOCATION_BINDING")
        original = list(argv)
        if role == "candidate":
            shim = assets / "entrypoint-output-transfer-v1.sh"
            if (argv[-2:] != ["sh", NATIVE] or shim.is_symlink()
                    or digest(shim) != scope["shim_sha256"]):
                raise ValueError("PULUMI_NATIVE_TRANSPORT_BINDING")
            (evidence / "source" / TRANSPORT.removeprefix("/work/")).touch(exist_ok=False)
            where = original.index("-w")
            original[where:where] = ["-v", f"{shim}:{TRANSPORT}:ro"]
            original[-1] = TRANSPORT
        role_scope = {"patch_sha256": scope["patch_sha256"],
                      "roles": {name: bound_role(name, assets, evidence, image)
                                for name, image in scope["images"].items()}}
        # The original adapter may use a pinned local tag. Execute the immutable
        # reference from the independently verified image mapping.
        identity = scope["images"][role]
        argument = identity["original_image"]
        if original.count(argument) != 1:
            raise ValueError("PULUMI_NATIVE_IMAGE_BINDING")
        original[original.index(argument)] = identity["image_ref"]
        managed = owned_launch(role_scope, evidence, original[1:])
        marker = evidence / f"owned-container-{role}.json"
        expected_images = {name: item["image_ref"] for name, item in scope["images"].items()}
        started = time.monotonic()
        timed_out = False
        try:
            with stdout.open("xb") as out, stderr.open("xb") as err:
                code = execute(["docker", *managed], stdout=out, stderr=err, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code, timed_out = 124, True
        finally:
            closed = reconcile(marker, scope["patch_sha256"], expected_images, inspect)
            durable_json(evidence / f"{role}-cleanup.json", closed)
        durable_json(evidence / f"{role}-execution.json",
                     {"exit_code": code, "timed_out": timed_out,
                      "elapsed_seconds": time.monotonic() - started,
                      "stdout_sha256": digest(stdout), "stderr_sha256": digest(stderr),
                      "timed_execution_closed": closed["status"] != "NO_CID_FILE"})
        if closed["status"] == "NO_CID_FILE":
            raise ValueError("PULUMI_NATIVE_LAUNCH_NOT_PROVEN")
        if (not timed_out and closed["status"] == "REMOVED_EXACT_OWNED_CONTAINER"
                and closed["running_before_cleanup"] is not False):
            raise ValueError("PULUMI_NATIVE_EXIT_NOT_PROVEN")
        return code
    return run_container
