"""Case-bound Docker ownership and private projection for registered R5 delegates.

These helpers operate in the administrator's workspace only. The generation
entry has no reference to this module or to the private deployment manifest.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4


ALLOY = "RW-ALLOY-6818"
ISTIO = "RW-ISTIO-2944"
DIRECT = "RW-HAPROXY-0D540394"
ROUTED = {"RW-HAPROXY-REDIRECT-QS-001", "RW-HAPROXY-HASH-NUMERIC-001"}
CASES = {ALLOY: "file", ISTIO: "file", DIRECT: "direct", **dict.fromkeys(ROUTED, "routed")}
PHASES = {
    "file": ("candidate", "evaluator"),
    "direct": ("source-extract", "candidate-build", "native-control", "native-trigger"),
    "routed": ("candidate-build", "native-control", "native-trigger"),
}
HEX = re.compile("[0-9a-f]{64}")
TOKEN = re.compile("[0-9a-f]{32}")
CLI = "/usr/bin/docker"


def require(truth, why):
    if not truth:
        raise ValueError(why)


def digest(path):
    require(path.is_file() and not path.is_symlink(), "Untrusted file")
    h = sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(2**20), b""):
            h.update(buf)
    return h.hexdigest()


def safe(root, name):
    rel = Path(name)
    require(rel.parts and not rel.is_absolute() and ".." not in rel.parts, "Outside binding")
    p = root / rel
    require(p == p.resolve() and not p.is_symlink(), "Redirected binding")
    return p


def read(p):
    require(p == p.resolve(strict=True) and p.is_file() and p.stat().st_size <= 16*1024**2,
            "Missing, oversized or redirected receipt")
    row = json.loads(p.read_bytes())
    require(isinstance(row, dict), "Object expected")
    return row


def persist(p, obj):
    with p.open("x") as out:
        json.dump(obj, out, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(p.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def project(source, target, spec):
    """Restore the upstream tree from verified inputs, with run-private locks only."""
    target.mkdir(mode=0o700)
    for rel, origin in spec["projection"].items():
        src = safe(source, origin)
        dst = safe(target, rel)
        dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with src.open("rb") as inp, dst.open("xb") as out:
            shutil.copyfileobj(inp, out)
        require(digest(dst) == spec["files"][origin], "Changed delegated input")
        dst.chmod(0o500 if os.access(src, os.X_OK) else 0o400)
    for name in spec["locks"]:
        where = safe(target, name)
        require(where.name == "execution", "Unregistered writable folder")
        where.mkdir(mode=0o700, parents=True)
    for path in sorted(target.rglob("*"), reverse=True):
        require(not path.is_symlink(), "Symlink in projection")
        if path.is_dir() and str(path.relative_to(target)) not in spec["locks"]:
            path.chmod(0o500)
    target.chmod(0o500)


def inspect(key):
    p = subprocess.run([CLI, "container", "inspect", key], capture_output=True, text=True, timeout=10)
    if (p.returncode == 1 and p.stdout.strip() in ("", "[]")
            and p.stderr.strip() in {f"Error: No such container: {key}",
                                     f"Error response from daemon: No such container: {key}"}):
        return None
    p.check_returncode()
    row, = json.loads(p.stdout)
    require(HEX.fullmatch(row["Id"]), "Malformed runtime lookup")
    return row


def remove(cid):
    require(HEX.fullmatch(cid), "Full CID required")
    subprocess.run([CLI, "container", "rm", "-f", cid], capture_output=True, check=True, timeout=15)


def cidfile(root, spec, phase):
    prefix = {"file": "runtime", "direct": "native", "routed": "native/original"}[spec["kind"]]
    return safe(root / "work", f"{prefix}/{phase}.cid")


def validate(scope, row):
    stage = row["stage"]
    case = scope["case_id"]
    kind = scope["kind"]
    require(CASES[case] == kind and stage in PHASES[kind] and row["case"] == case
            and row["patch_sha256"] == scope["patch_sha256"] and HEX.fullmatch(row["patch_sha256"])
            and row["image"] == scope["stages"][stage]["local_id"]
            and re.fullmatch("sha256:[a-f0-9]{64}", row["image"])
            and TOKEN.fullmatch(row["owner"]), "Wrong stage, image, case, owner or patch")
    if kind == "file":
        prefix = "ce-alloy6818-" if case == ALLOY else "ce-istio2944-"
        if stage == "candidate":
            require(re.fullmatch(prefix+"[a-f0-9]{24}", row["name"]), "Candidate name changed")
        elif case == ALLOY:
            require(re.fullmatch(prefix+"evaluator-[a-f0-9]{24}", row["name"]), "Evaluator name changed")
        else:
            require(row["name"] == prefix+"eval-"+row["owner"], "Unbound evaluator name")
        require(row["token"] is None, "Unexpected HAProxy token")
    else:
        require(row["name"] == "ce-r5-"+row["owner"] and TOKEN.fullmatch(row["token"]),
                "Invalid HAProxy ownership")


def register(root, stage, owner, name, token=None):
    spec = read(root / "work/SCOPE.json")
    row = dict(case=spec["case_id"], stage=stage, image=spec["stages"][stage]["local_id"],
               owner=owner, name=name, patch_sha256=spec["patch_sha256"], token=token)
    validate(spec, row)
    persist(root / f"owned-container-{stage}.json", row)
    return row


def read_cid(path):
    require(not path.is_symlink() and path == path.resolve(), "Unbound CID path")
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_size <= 66, "Not a CID file")
    cid = path.read_text().strip()
    require(HEX.fullmatch(cid), "Malformed CID")
    return cid


def lookup(row, expected):
    current = inspect(row["name"])
    if current is None:
        require(not expected or inspect(expected) is None, "Container renamed or still running")
        return None
    labels = current["Config"]["Labels"] or {}
    cid = current["Id"]
    require(HEX.fullmatch(cid) and (not expected or cid == expected)
            and current["Name"] == "/"+row["name"] and current["Image"] == row["image"]
            and labels.get("ce.r5.owner") == row["owner"] and labels.get("ce.r5.stage") == row["stage"]
            and labels.get("ce.r5.patch") == row["patch_sha256"]
            and labels.get("contractedge.case") == row["case"], "Foreign container")
    if row["token"] is not None:
        require(labels.get("contractedge.token") == row["token"], "Foreign runtime token")
    return cid


def reconcile(root, path):
    scope = read(root / "work/SCOPE.json")
    row = read(path)
    validate(scope, row)
    stage = row["stage"]
    require(path == root / f"owned-container-{stage}.json", "Wrong ownership path")
    submitted = read_cid(cidfile(root, scope, stage))
    cid = lookup(row, submitted)
    if cid is not None:
        remove(cid)
        require(lookup(row, cid) is None, "Container survived exact cleanup")
    elif submitted is None:
        raise ValueError("No CID and no verified name. Launch outcome unknown")
    return dict(state=str(path), stage=stage, container_id=submitted or cid,
                patch_sha256=row["patch_sha256"], ownership_sha256=digest(path),
                status="REMOVED_EXACT_OWNED_CONTAINER" if cid else "ALREADY_REMOVED", closed=True)


def clean(root):
    require(root == root.resolve() and not root.is_symlink(), "Redirected runtime root")
    reports, failures = [], []
    for path in sorted(root.glob("owned-container-*.json")):
        try:
            reports.append(reconcile(root, path))
        except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError) as exc:
            failures.append(dict(state=path.name, problem=type(exc).__name__))
    return {"reports": reports, "failures": failures}


def native_control(root, spec, argv):
    """Forward a cleanup operation only for this run's exact, re-inspected CID."""
    if argv == ["info", "--format", "{{json .SecurityOptions}}"] and spec["kind"] != "file":
        os.execv(CLI, ["docker", *argv])
    require(len(argv) == 3 and argv[:2] in (["rm", "-f"], ["container", "inspect"]),
            "Unknown Docker operation")
    matches = []
    for marker in root.glob("owned-container-*.json"):
        item = read(marker)
        validate(spec, item)
        cid = read_cid(cidfile(root, spec, item["stage"]))
        key = item["name"] if spec["kind"] == "file" else cid
        if key == argv[2]:
            matches.append((item, cid))
    (item, cid), = matches
    actual = lookup(item, cid)
    if argv[:2] == ["container", "inspect"]:
        require(cid and HEX.fullmatch(cid), "Cannot inspect without CID")
        os.execv(CLI, ["docker", "container", "inspect", cid])
    if actual:
        remove(actual)
        require(lookup(item, actual) is None, "Native close remains outstanding")


def file_args(root, scope, argv, token):
    case = scope["case_id"]
    work = root / "work"
    (stage, image, pos), = [(s, r, i) for s, r in scope["stages"].items()
                            for i, arg in enumerate(argv) if r["reference"] == arg]
    flags = argv[1:pos]
    required = {"--network": "none", "--cap-drop": "ALL", "--security-opt": "no-new-privileges",
                **image["limits"]}
    if stage == "candidate":
        size = "4096m" if case == ALLOY else "2048m"
        required["--tmpfs"] = "/tmp:rw,exec,nosuid,nodev,size="+size
        required["--workdir"] = "/work/src"+("" if case == ALLOY else "/pilot/pkg/kube/inject")
    else:
        required["--tmpfs"] = "/tmp:rw,nosuid,nodev,size=32m"
    switches = {"--rm", "--read-only"}
    targets, observed = {}, {}
    i = 0
    while i < len(flags):
        key = flags[i]
        require(key not in observed, "Repeated runtime flag")
        i += 1
        if key in switches:
            observed[key] = True
            continue
        require(i < len(flags), "Missing flag value")
        value = flags[i]
        i += 1
        if key == "--mount":
            pieces = value.split(",")
            fields = dict(v.split("=", 1) if "=" in v else (v, None) for v in pieces)
            require(len(pieces) == 4 and set(fields) == {"type","src","dst","readonly"}
                    and fields["type"] == "bind" and fields["readonly"] is None
                    and fields["dst"] not in targets, "Unregistered file mount")
            targets[fields["dst"]] = Path(fields["src"]).resolve(strict=True)
        else:
            require(key in set(required) | {"--name","--label"},
                    "Unapproved file runtime override")
            observed[key] = value
    require(switches <= observed.keys() and required.items() <= observed.items(),
            "Changed file runtime limits or isolation")
    added = ["--pull=never"]
    if case == ALLOY:
        require(observed.get("--label") == "contractedge.case="+case, "Wrong case label")
    else:
        require("--label" not in observed, "Unexpected native label")
        added.extend(["--label","contractedge.case="+case])
    if stage == "candidate":
        require(set(targets) == {"/work/src","/deps/gomod"}
                and targets["/work/src"].is_relative_to(work/"scratch")
                and targets["/deps/gomod"] == Path(scope["cache"]), "Wrong candidate source or cache")
    else:
        runner = Path(scope["runner_directory"])
        require(argv[pos+1:pos+3] == ["python3","/evaluator/evaluator/verify_observation.py"]
                and set(targets) == {"/evaluator/evaluator", "/evaluator/protocol.py",
                                     "/candidate-output/observation.json", "/candidate-output/run-identity.json"}
                and targets["/evaluator/evaluator"] == runner/"evaluator"
                and targets["/evaluator/protocol.py"] == runner/"protocol.py",
                "Different observation or evaluator binding")
        first, second = (targets["/candidate-output/"+n] for n in ("observation.json","run-identity.json"))
        require(first.name == "observation.json" and second.name == "run-identity.json"
                and first.parent == second.parent and first.parent.parent == work/"evidence",
                "Observation files belong to a different run")
    name = observed.get("--name")
    if stage == "evaluator" and case == ISTIO:
        require(name is None, "Unexpected evaluator name")
        name = "ce-istio2944-eval-"+token
        added.extend(["--name", name])
    path = cidfile(root, scope, stage)
    require(not path.exists(), "CID already allocated")
    added.extend(["--cidfile", str(path)])
    return stage, name, None, added


def haproxy_args(root, scope, argv, owner):
    require(len(argv) > 17 and argv[:2] == ["run","--cidfile"], "Invalid native runtime call")
    phase = Path(argv[2]).stem
    require(phase in PHASES[scope["kind"]], "Unknown HAProxy stage")
    cid = cidfile(root, scope, phase)
    require(argv[2] == str(cid) and not cid.exists(), "Unbound CID")
    require(argv[3:6] == ["--label","contractedge.case="+scope["case_id"],"--label"]
            and re.fullmatch("contractedge.token=[a-f0-9]{32}", argv[6]), "Wrong native labels")
    token = argv[6].split("=", 1)[1]
    required = ["--pull=never", "--network=none", "--cpus=2", "--memory=6g",
                "--pids-limit=256", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777"]
    require(argv[7:17] == required, "Changed HAProxy runtime limits or isolation")
    expected = {"source-extract": {"/input/source.tar.gz":"ro","/extract.py":"ro","/source":"rw"},
                "candidate-build": {"/work":"rw"}}
    mount_modes = expected.get(phase, {"/binary":"ro", "/native":"ro", "/observer.py":"ro"})
    stage_root = cid.parent
    mounts = {}
    saw_workdir = False
    i = 17
    while i+1 < len(argv) and argv[i] in ("-v","-w"):
        if argv[i] == "-v":
            src, dst, mode = argv[i+1].split(":")
            p = Path(src).resolve(strict=True)
            require(dst not in mounts and mode == mount_modes.get(dst)
                    and (p.is_relative_to(stage_root) or (mode == "ro" and p.is_relative_to(root/"work/package"))),
                    "Unexpected HAProxy mount")
            mounts[dst] = mode
        else:
            require(not saw_workdir and argv[i+1] == "/work" and phase == "candidate-build",
                    "Wrong working directory")
            saw_workdir = True
        i += 2
    require(saw_workdir == (phase == "candidate-build"), "Missing HAProxy working directory")
    require(mounts == mount_modes and i+1 < len(argv) and argv[i] == scope["stages"][phase]["reference"],
            "Wrong HAProxy image or mounts")
    name = "ce-r5-"+owner
    return phase, name, token, ["--name",name]


def proxy(root, argv):
    spec = read(root / "work/SCOPE.json")
    require(argv and spec["kind"] == CASES[spec["case_id"]], "Unexpected delegate")
    if argv[0] != "run":
        return native_control(root, spec, argv)
    owner = uuid4().hex
    parse = file_args if spec["kind"] == "file" else haproxy_args
    phase, name, token, add = parse(root, spec, argv, owner)
    record = register(root, phase, owner, name, token)
    persist(root / "work/runtime" / f"{phase}.json", record)
    os.execv(CLI, ["docker","run", *add, "--label","ce.r5.owner="+owner,
                   "--label","ce.r5.stage="+phase, "--label","ce.r5.patch="+record["patch_sha256"],
                   *argv[1:]])
