from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Sequence

from scorer.model import Adapter


def prepare_readonly_mountpoints(workspace: Path, targets: Sequence[str]) -> list[str]:
    """Create only empty mount directories in the disposable runtime tree.

    The caller hashes the patched source before this scaffolding, and records a
    separate runtime tree identity. Existing source files/symlinks are rejected.
    """
    root = workspace.resolve(strict=True)
    created = []
    for target in ["/work/.cache", *targets]:
        posix = PurePosixPath(target)
        if not target.startswith("/work/") or any(part in {".", ".."} for part in target.split("/")):
            raise ValueError("runtime mountpoint must be a safe directory below /work")
        current = root
        for part in posix.parts[2:]:
            current = current / part
            if current.is_symlink() or (current.exists() and not current.is_dir()):
                raise ValueError("runtime mountpoint traverses a source file or symlink")
            if not current.exists():
                current.mkdir(mode=0o755)
                created.append(current.relative_to(root).as_posix())
    return created


def _validate_runtime(adapter: Adapter, command: Sequence[str], uid: int, gid: int) -> None:
    if uid <= 0 or gid < 0:
        raise ValueError("container process must use a non-root UID")
    if not command or any(not isinstance(arg, str) or not arg for arg in command):
        raise ValueError("container command must be a non-empty argv array")
    if not adapter.image or not adapter.image_digest.startswith("sha256:"):
        raise ValueError("adapter must pin a container image digest")
    if adapter.resources is None:
        raise ValueError("adapter must pin container resources")


def _base_argv(adapter: Adapter, uid: int, gid: int) -> list[str]:
    resources = adapter.resources
    assert resources is not None
    return [
        "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true", f"--user={uid}:{gid}",
        f"--pids-limit={resources['pids']}", f"--memory={resources['memory_bytes']}",
        f"--cpus={resources['cpus']}",
        "--tmpfs=/tmp:rw,nosuid,nodev,exec,size=4g",
        "--tmpfs=/work/.cache:rw,nosuid,nodev,exec,size=2g,mode=1777",
    ]


def build_candidate_docker_argv(
    adapter: Adapter,
    workspace: Path,
    command: Sequence[str],
    *,
    uid: int,
    gid: int,
    readonly_mounts: Sequence[tuple[Path, str]],
    writable_mounts: Sequence[tuple[Path, str]] = (),
    readonly_source: bool = False,
) -> list[str]:
    """Run candidate-controlled code with Broken source and public inputs only."""
    _validate_runtime(adapter, command, uid, gid)
    if not isinstance(readonly_source, bool):
        raise ValueError("readonly_source must be a boolean")
    argv = _base_argv(adapter, uid, gid)
    argv.extend((
        f"--mount=type=bind,src={workspace.resolve()},dst=/work" + (",readonly" if readonly_source else ""),
        "--workdir=/work", "--env=HOME=/tmp", "--env=GOCACHE=/work/.cache/gocache",
    ))
    for source, target in readonly_mounts:
        if target.startswith("/evaluator") or target.startswith("/private"):
            raise ValueError("candidate mounts cannot expose private evaluator paths")
        argv.append(f"--mount=type=bind,src={source.resolve()},dst={target},readonly")
    for source, target in writable_mounts:
        if not target.startswith("/work/.contractedge-deps/") or "/../" in target:
            raise ValueError("writable candidate mounts must be temporary dependencies under /work/.contractedge-deps")
        if any(part in {".", ".."} for part in target.split("/")):
            raise ValueError("writable candidate mount target cannot contain dot segments")
        argv.append(f"--mount=type=bind,src={source.resolve()},dst={target}")
    argv.extend((f"{adapter.image}@{adapter.image_digest}", *command))
    return argv


def build_writable_mount_cleanup_docker_argv(
    adapter: Adapter,
    source: Path,
    target: str,
    *,
    uid: int,
    gid: int,
) -> list[str]:
    """Restore traversable directory permissions before host-side temp cleanup.

    Rootless Docker maps the candidate UID to a subordinate host UID. Directories
    created by the candidate can therefore become inaccessible to the scorer
    process when the temporary bind mount is removed. Run a tiny, networkless
    helper in the same image and UID to make only candidate-owned directories
    removable; extracted scorer-owned directories remain unchanged.
    """
    command = ["find", target, "-mindepth", "1", "-xdev", "-uid", str(uid), "-type", "d",
               "-exec", "chmod", "a+rwx", "{}", "+"]
    _validate_runtime(adapter, command, uid, gid)
    if not target.startswith("/work/.contractedge-deps/") or any(
        part in {".", ".."} for part in target.split("/")
    ):
        raise ValueError("cleanup mount target must be a temporary dependency directory")
    argv = _base_argv(adapter, uid, gid)
    argv.extend((
        f"--mount=type=bind,src={source.resolve()},dst={target}",
        "--workdir=/tmp", "--env=HOME=/tmp",
        f"{adapter.image}@{adapter.image_digest}", *command,
    ))
    return argv
