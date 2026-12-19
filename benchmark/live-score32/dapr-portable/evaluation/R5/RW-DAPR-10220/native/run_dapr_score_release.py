"""Bound case-only Dapr directory adapter and durable owned-runtime cleanup.

Portable binding: every bound input path in BINDING.json is relative to this directory and
must be one of the NATIVE.json files; the Go module tree is the directory named by
module_cache.path next to the evaluation root (<case>/evaluation, <case>/dapr-gomod). Before
scoring, the paths are resolved once into a private BINDING.resolved.json in the output
directory, and the frozen delegate scores against that resolved copy. Inputs, digests,
images, limits and the delegate itself are unchanged from the publisher-host binding.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from uuid import uuid4

from review_dapr_receipt import CASE, digest, read_json, require, route


DIR = Path(__file__).resolve().parent
STAGES = {"build", "observe"}
LABELS = {"owner": "ce.dapr.owner", "stage": "ce.dapr.stage"}
IDENTITY = re.compile("[a-f0-9]{32}")
CID = re.compile("[a-f0-9]{64}")
CONTRACT = "contractedge.dapr_score_release_candidate.v1"
PORTABLE = "contractedge.dapr_portable_binding.v1"
MOUNTS = {
    "build": {"/work": False, "/deps": False, "/cache": True, "/output": True, "/build-scratch": True},
    "observe": {"/binary/daprd": False, "/observer.py": False},
}


def json_once(path, value, sync_directory=False):
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if sync_directory:
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def docker(*args):
    return subprocess.run(["/usr/bin/docker", *args], capture_output=True, text=True, timeout=15)


def owned_name(token):
    return "ce-dapr-release-" + token


def inspect_owned(name, expected_name=None):
    queried = docker("container", "inspect", name, "--format",
                     "{{json .Id}}\t{{json .Name}}\t{{json .Config.Labels}}\t{{json .Image}}")
    if queried.returncode and queried.stderr.strip() in {f"Error: No such container: {name}",
            f"Error response from daemon: No such container: {name}"}:
        return None
    queried.check_returncode()
    result = [json.loads(field) for field in queried.stdout.strip().split("\t")]
    require(len(result)==4 and CID.fullmatch(result[0]) and result[1]=="/"+(expected_name or name),
            "Docker returned different runtime identity")
    return result


def clean(root):
    if not root.exists() and not root.is_symlink():
        return {"reports": [], "failures": []}
    require(root.is_dir() and not root.is_symlink(), "Dapr cleanup target is not a plain directory")
    reports, failures = [], []
    for p in sorted(root.glob("owned-container-*.json")):
        try:
            row = read_json(p)
            stage = row["stage"]
            token = row["owner"]
            require(stage in STAGES and p.name == f"owned-container-{stage}.json" and IDENTITY.fullmatch(token)
                    and row["name"] == owned_name(token) and re.fullmatch("sha256:[a-f0-9]{64}", row["image"]),
                    "Malformed owned runtime record")
            cid_path = p.with_suffix(".cid")
            require(not cid_path.is_symlink(), "Runtime CID path is a symlink")
            submitted_cid = cid_path.read_text().strip() if cid_path.exists() else None
            require(submitted_cid is None or CID.fullmatch(submitted_cid), "Malformed Dapr container ID")
            existing = inspect_owned(row["name"])
            if existing is None:
                if submitted_cid and inspect_owned(submitted_cid, row["name"]) is not None:
                    raise ValueError("Dapr container outlived its registered name")
                status = "ALREADY_REMOVED" if submitted_cid else "NO_CID_FILE"
            else:
                cid, _, labels, image = existing
                require(labels.get(LABELS["owner"]) == token and labels.get(LABELS["stage"]) == stage
                        and image == row["image"] and (not cid_path.exists() or cid_path.read_text().strip() == cid),
                        "Dapr cleanup hit an unowned container")
                docker("container", "rm", "-f", cid).check_returncode()
                require(inspect_owned(row["name"]) is None and inspect_owned(cid, row["name"]) is None,
                        "Owned runtime did not close")
                status = "REMOVED_EXACT_OWNED_CONTAINER"
            reports.append({"state": str(p.resolve()), "status": status, "stage": stage,
                            "closed": status != "NO_CID_FILE", "forced": status == "REMOVED_EXACT_OWNED_CONTAINER",
                            "owner_record_sha256": digest(p)})
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            failures.append({"state": p.name, "problem": type(error).__name__})
    return {"reports": reports, "failures": failures}


def confined(base, rel):
    path = Path(rel)
    require(path.parts and not path.is_absolute() and ".." not in path.parts, "Dapr package escaped")
    p = base / path
    require(not p.is_symlink() and p.is_file() and p.resolve(strict=True).is_relative_to(base),
            "Dapr package input is not a confined regular file")
    return p


def proxy(root, argv):
    setup = read_json(root / "RUNTIME_CONTRACT.json")
    found = [(stage, argv.index(image)) for stage, image in setup["images"].items() if argv.count(image) == 1]
    require(len(found) == 1, "Dapr expects exactly one pinned image")
    stage, image_at = found[0]
    image = argv[image_at]
    flags, invocation = argv[:image_at], argv[image_at+1:]
    require(flags[:1] == ["run"], "Dapr delegated a non-run Docker operation")
    switches = {"--rm", "--pull=never", "--read-only"}
    keys = {"--network": "none", "--cap-drop": "ALL", "--security-opt": "no-new-privileges",
            "--pids-limit": "256", "--memory": "7g", "--cpus": "2", "--tmpfs": "/tmp:rw,size=1g"}
    used, mount_values = set(), {}
    pos = 1
    while pos < len(flags):
        flag = flags[pos]
        require(flag in switches | set(keys) | {"--mount"}, "Unapproved Dapr Docker flag")
        require(flag not in used or flag == "--mount", "Duplicate Dapr Docker flag")
        used.add(flag)
        pos += 1
        if flag in switches:
            continue
        require(pos < len(flags), "Dapr Docker flag value is absent")
        value = flags[pos]
        pos += 1
        if flag in keys:
            require(keys[flag] == value, "Dapr runtime constraint changed")
            continue
        fields = dict(piece.split("=", 1) if "=" in piece else (piece, "")
                      for piece in value.split(","))
        require(set(fields) in ({"type", "src", "dst"}, {"type", "src", "dst", "readonly"})
                and fields["type"] == "bind", "Wrong Dapr mount kind")
        target = fields["dst"]
        source = Path(fields["src"]).resolve(strict=True)
        require(target not in mount_values and target in MOUNTS[stage]
                and MOUNTS[stage][target] == ("readonly" not in fields), "Dapr mount access changed")
        if target == "/deps":
            require(source == Path(setup["cache"]), "Dapr cache outside binding")
        elif target == "/observer.py":
            require(source == Path(setup["observer"]), "Dapr observer outside binding")
        elif target in ("/output", "/binary/daprd"):
            allowed = root / "native-result"
            require(source == (allowed if target == "/output" else allowed / "daprd"), "Wrong Dapr result root")
        else:
            require(source.is_relative_to(root / "scratch"), "Dapr scratch mount escaped run")
        mount_values[target] = source
    require(switches | set(keys) | {"--mount"} == used and set(mount_values) == set(MOUNTS[stage]),
            "Incomplete Dapr runtime flags or mounts")
    if stage == "build":
        require(invocation[:2] == ["env", "GOTOOLCHAIN=local"] and invocation[-2:] == ["/output/daprd", "./cmd/contractedgebootstrap"],
                "Wrong Dapr build invocation")
    else:
        require(invocation == ["python3", "-I", "/observer.py", "/binary/daprd"], "Wrong Dapr observer invocation")
    token = uuid4().hex
    name = owned_name(token)
    state = root / f"owned-container-{stage}.json"
    json_once(state, {"stage": stage, "owner": token, "name": name, "image": image}, sync_directory=True)
    os.execv("/usr/bin/docker", ["docker", "run", "--name", name, "--cidfile", str(state.with_suffix(".cid")),
               "--label", LABELS["owner"]+"="+token, "--label", LABELS["stage"]+"="+stage, *argv[1:]])


def run(patch, output):
    manifest = read_json(DIR / "NATIVE.json")
    require(set(manifest) == {"schema_version", "files_sha256", "delegate", "binding", "vendor", "umask"}
            and manifest["schema_version"] == CONTRACT and manifest["umask"] == 0o22,
            "Dapr publication contract version or umask changed")
    checked = {}
    for name, expected in manifest["files_sha256"].items():
        path = confined(DIR, name)
        require(digest(path) == expected, "Dapr frozen package input changed")
        checked[name] = path
    template = read_json(checked[manifest["binding"]])
    require(template.get("path_base") == PORTABLE and template["case_id"] == CASE,
            "Dapr binding is not the portable contract")
    inputs = {}
    for name, item in template["inputs"].items():
        path = confined(DIR, item["path"])
        require(path in checked.values() and digest(path) == item["sha256"], "Dapr exact case inputs changed")
        inputs[name] = {"path": str(path), "sha256": item["sha256"]}
    require(DIR.parent.name == CASE and DIR.parents[1].name == "R5", "Dapr package is not in its case layout")
    cache_name = Path(template["module_cache"]["path"])
    require(len(cache_name.parts) == 1 and cache_name.name not in ("", ".", "..", "evaluation", "tools"),
            "Dapr module tree name is not a plain sibling name")
    cache = (DIR.parents[3] / cache_name).resolve(strict=True)
    require(cache.is_dir(), "Dapr module tree is not installed next to the evaluation root")
    output.mkdir(mode=0o700, exist_ok=False)
    base = output.resolve(strict=True)
    native = {key: value for key, value in template.items() if key != "path_base"}
    native.update(inputs=inputs, module_cache={"path": str(cache),
                  "tree_sha256": template["module_cache"]["tree_sha256"]},
                  portable_binding_sha256=digest(checked[manifest["binding"]]))
    binding = base / "BINDING.resolved.json"
    json_once(binding, native)
    scratch = base / "scratch"
    scratch.mkdir(mode=0o700)
    shim = base / "bin"
    shim.mkdir(mode=0o700)
    wrapper = shim / "docker"
    wrapper.write_text("#!/bin/sh\nexec " + shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "--proxy", str(base)]) + ' "$@"\n')
    wrapper.chmod(0o500)
    json_once(base / "RUNTIME_CONTRACT.json", {"images": native["images"],
                    "cache": str(Path(native["module_cache"]["path"]).resolve(strict=True)),
                    "observer": native["inputs"]["observer"]["path"]})
    root = base / "native-result"
    command = [sys.executable, "-B", str(checked[manifest["delegate"]]), "--binding", str(binding),
               "--binding-sha256", digest(binding), "--patch", str(patch.resolve(strict=True)), "--output", str(root)]
    environment = {"PATH": f"{shim}:/usr/bin:/bin", "HOME": str(base), "TMPDIR": str(scratch), "LANG": "C.UTF-8",
                   "PYTHONPATH": str(checked[manifest["vendor"]].parents[1]), "PYTHONDONTWRITEBYTECODE": "1",
                   "DOCKER_HOST": os.environ["DOCKER_HOST"]}
    result = subprocess.run(command, stdin=subprocess.DEVNULL, cwd=DIR, env=environment, umask=0o22)
    closed = clean(base)
    require(not closed["failures"], "Dapr runtime cleanup failed")
    closure = base / "native-owned-closure.json"
    json_once(closure, {"records": closed["reports"], "error": None})
    normalized = route(root, binding, closure, expected_binding=digest(binding), expected_patch=digest(patch),
            expected_broken=native["inputs"]["source"]["sha256"], recorded_native_exit=result.returncode)
    json_once(base / "score.json", normalized)
    return result.returncode


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--proxy":
        proxy(Path(sys.argv[2]), sys.argv[3:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patch", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if args.root is not None:
        require(args.patch is None and args.output is None, "Cleanup cannot score")
        result = clean(args.root)
        print(json.dumps(result, sort_keys=True))
        return 0 if not result["failures"] else 2
    require(args.patch is not None and args.output is not None, "Dapr score inputs are incomplete")
    return run(args.patch, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
