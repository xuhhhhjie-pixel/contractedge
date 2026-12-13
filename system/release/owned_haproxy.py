"""Engineering-only exact CID, image, case and durable startup ownership for both HAProxy bridges."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

STAGES = {"candidate-build", "native-trigger", "native-control"}
HEX32 = re.compile(r"[a-f0-9]{32}")
HEX64 = re.compile(r"[a-f0-9]{64}")
ISOLATION = [
    "--pull=never", "--network=none", "--cpus=2", "--memory=6g",
    "--pids-limit=256", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777",
]


def persist(path, value):
    with path.open("x") as out:
        json.dump(value, out, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing trusted ownership file: {path.name}")
    return json.loads(path.read_text())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def scope(root):
    return read(root / "SCOPE.json")


def bound_cid(root, record):
    path = Path(record["cid_path"])
    if path != root / "native" / (record["stage"] + ".cid"):
        raise ValueError("Unbound CID path")
    if path.parent.is_symlink() or not path.parent.is_dir() or path.is_symlink():
        raise ValueError("Redirected native CID path")
    if not path.exists():
        return None
    cid = path.read_text().strip()
    if not HEX64.fullmatch(cid):
        raise ValueError("Invalid native CID")
    return cid


def lookup(key):
    result = subprocess.run(
        ["/usr/bin/docker", "container", "inspect", key],
        capture_output=True, text=True, timeout=20,
    )
    if result.returncode:
        if result.stderr.strip() in {f"Error: No such container: {key}",
                                    f"Error response from daemon: No such container: {key}"}:
            return None, result
        result.check_returncode()
    rows = json.loads(result.stdout)
    if len(rows) != 1:
        raise ValueError("Docker inspect did not return a unique container")
    return rows[0], result


def verify(record, row, cid):
    if not row:
        return
    id_ = row["Id"]
    if not HEX64.fullmatch(id_) or (cid and cid != id_):
        raise ValueError("Docker CID differs from the native receipt")
    labels = row["Config"].get("Labels") or {}
    if (row["Name"] != "/" + record["name"] or row["Image"] != record["image"]
            or labels.get("contractedge.case") != record["case"]
            or labels.get("contractedge.token") != record["native_token"]
            or labels.get("ce.recovery.owner") != record["owner"]
            or labels.get("ce.recovery.stage") != record["stage"]):
        raise ValueError("Docker ownership / image / token differs from the durable reservation")


def reserve(root, argv):
    plan = scope(root)
    if len(argv) < 18 or argv[:2] != ["run", "--cidfile"]:
        raise ValueError("Unexpected native launch shape")
    path = Path(argv[2])
    stage = path.stem
    if (stage not in STAGES or path != root / "native" / (stage + ".cid")
            or path.parent.is_symlink() or not path.parent.is_dir() or path.is_symlink() or path.exists()):
        raise ValueError("Wrong, existing or redirected native CID path")
    if argv[3:6] != ["--label", "contractedge.case=" + plan["case"], "--label"]:
        raise ValueError("Wrong native case label")
    prefix = "contractedge.token="
    if not argv[6].startswith(prefix) or not HEX32.fullmatch(token := argv[6][len(prefix):]):
        raise ValueError("Missing native token")
    if argv[7:17] != ISOLATION:
        raise ValueError("Changed native isolation")
    image = plan["images"][stage]
    i = 17
    while i < len(argv) and argv[i] in ("-v", "-w"):
        if argv[i] == "-v":
            source, target, mode = argv[i + 1].split(":", 2)
            if mode not in ("ro", "rw") or Path(source).resolve(strict=True).parent != root / "fixture":
                raise ValueError("Volume is outside the isolated engineering input")
            if not target.startswith("/") or target in ("/", "/private", "/evaluator"):
                raise ValueError("Invalid container target")
        elif argv[i + 1] != "/work":
            raise ValueError("Unexpected workdir")
        i += 2
    if argv[i:] not in ([image, "/bin/sh", "-c", "exit 0"],
                        [image, "/bin/sh", "-c", "sleep 45"]):
        raise ValueError("Only the pinned neutral engineering command is permitted")
    owner = uuid4().hex
    record = {"case": plan["case"], "stage": stage, "image": image, "native_token": token,
              "name": "ce-haproxy-ownfixture-" + owner, "owner": owner, "cid_path": str(path),
              "docker_client_pid": os.getpid()}
    persist(root / (stage + ".owner.json"), record)
    return ["/usr/bin/docker", "run", "--name", record["name"], "--label", "ce.recovery.owner=" + owner,
            "--label", "ce.recovery.stage=" + stage, *argv[1:]]


def proxy(root, argv):
    if argv and argv[0] == "run":
        wire = reserve(root, argv)
        os.execv(wire[0], wire)
    if len(argv) != 3 or argv[:2] not in (["container", "inspect"], ["rm", "-f"]):
        raise ValueError("Unexpected Docker command")
    matches = [row for p in root.glob("*.owner.json") if (row := read(p)) and bound_cid(root, row) == argv[2]]
    if len(matches) != 1:
        raise ValueError("Docker CID is not owned by this engineering run")
    row, result = lookup(argv[2])
    verify(matches[0], row, argv[2])
    if argv[:2] == ["container", "inspect"]:
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        raise SystemExit(result.returncode)
    if row:
        removed = subprocess.run(["/usr/bin/docker","rm","-f",argv[2]], timeout=20, check=True)
        raise SystemExit(removed.returncode)


def recover(root, record):
    native_cid = bound_cid(root, record)
    row, _ = lookup(record["name"])
    verify(record, row, native_cid)
    if not row:
        if native_cid is None:
            raise ValueError("No CID or owned name, so launch outcome is still unknown")
        return "already-absent"
    subprocess.run(["/usr/bin/docker", "rm", "-f", row["Id"]], capture_output=True, check=True, timeout=20)
    if lookup(record["name"])[0] is not None:
        raise ValueError("Owned container remains after scoped removal")
    return "removed-exact-owned-container"


if __name__ == "__main__":
    proxy(Path(sys.argv[1]).resolve(strict=True), sys.argv[2:])
