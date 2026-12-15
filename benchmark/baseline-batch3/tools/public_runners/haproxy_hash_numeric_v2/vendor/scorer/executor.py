from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence

from scorer.model import Adapter


class ArchiveValidationError(ValueError):
    """Raised when a source or evaluator archive is unsafe or unpinned."""


@dataclass(frozen=True)
class ContainerResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    elapsed_seconds: float
    timed_out: bool = False
    output_limited: bool = False


def safe_extract_archive(archive: Path, destination: Path, expected_sha256: str) -> Path:
    digest_builder = hashlib.sha256()
    with archive.open("rb") as source_file:
        for block in iter(lambda: source_file.read(1024 * 1024), b""):
            digest_builder.update(block)
    digest = digest_builder.hexdigest()
    if digest != expected_sha256:
        raise ArchiveValidationError("archive SHA-256 mismatch")
    destination.mkdir(parents=True, exist_ok=False)
    try:
        with tarfile.open(archive, "r:*") as tar:
            members = tar.getmembers()
            for member in members:
                name = PurePosixPath(member.name)
                if name.is_absolute() or any(part == ".." for part in name.parts):
                    raise ArchiveValidationError(f"archive member escapes destination: {member.name}")
                parts = tuple(part for part in name.parts if part not in ("", "."))
                if not parts:
                    continue
                target = destination.joinpath(*parts)
                if not target.resolve(strict=False).is_relative_to(destination.resolve()):
                    raise ArchiveValidationError(f"archive member escapes destination: {member.name}")
                parent = target.parent
                parent.mkdir(parents=True, exist_ok=True)
                cursor = destination
                for part in parts[:-1]:
                    cursor = cursor / part
                    if cursor.is_symlink():
                        raise ArchiveValidationError(f"archive path traverses symlink: {member.name}")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    target.chmod(0o755)
                elif member.issym():
                    link = PurePosixPath(member.linkname)
                    if link.is_absolute():
                        raise ArchiveValidationError(f"absolute symlink in archive: {member.name}")
                    resolved = (target.parent / member.linkname).resolve(strict=False)
                    if not resolved.is_relative_to(destination.resolve()):
                        raise ArchiveValidationError(f"symlink escapes destination: {member.name}")
                    if target.exists() or target.is_symlink():
                        raise ArchiveValidationError(f"duplicate archive member: {member.name}")
                    target.symlink_to(member.linkname)
                elif member.isreg():
                    if target.exists() or target.is_symlink():
                        raise ArchiveValidationError(f"duplicate archive member: {member.name}")
                    stream = tar.extractfile(member)
                    if stream is None:
                        raise ArchiveValidationError(f"cannot read archive member: {member.name}")
                    with stream, target.open("xb") as output:
                        shutil.copyfileobj(stream, output)
                    target.chmod(0o755 if member.mode & 0o111 else 0o644)
                else:
                    raise ArchiveValidationError(f"unsupported archive member type: {member.name}")
    except Exception as exc:
        shutil.rmtree(destination, ignore_errors=True)
        if isinstance(exc, ArchiveValidationError):
            raise
        raise ArchiveValidationError(f"archive extraction failed: {exc}") from exc

    roots = sorted(p for p in destination.iterdir())
    if len(roots) == 1 and roots[0].is_dir() and not roots[0].is_symlink():
        return roots[0]
    return destination


def source_tree_sha256(root: Path) -> str:
    root = root.resolve(strict=True)
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        info = path.lstat()
        mode = info.st_mode & 0o777
        if path.is_symlink():
            kind, body = b"L", os.readlink(path).encode("utf-8")
        elif path.is_dir():
            kind, body = b"D", b""
        elif path.is_file():
            kind = b"F"
            digest.update(kind + b"\0" + relative + b"\0" + f"{mode:o}".encode() + b"\0")
            size = info.st_size
            digest.update(size.to_bytes(8, "big"))
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            continue
        else:
            raise ArchiveValidationError(f"unsupported source tree entry: {relative.decode()}")
        digest.update(kind + b"\0" + relative + b"\0" + f"{mode:o}".encode() + b"\0")
        digest.update(len(body).to_bytes(8, "big"))
        digest.update(body)
    return digest.hexdigest()


def classify_cell_output(
    stdout: str, stderr: str, returncode: int, pass_marker: str, semantic_fail_marker: str
) -> str:
    output = stdout + "\n" + stderr
    saw_pass = pass_marker in output
    saw_fail = semantic_fail_marker in output
    if saw_pass and returncode == 0 and not saw_fail:
        return "PASS"
    if saw_fail and returncode != 0 and not saw_pass:
        return "SEMANTIC_FAIL"
    if returncode == 0:
        return "UNCLASSIFIED"
    return "INFRA_ERROR"


def build_docker_argv(
    adapter: Adapter,
    workspace: Path,
    evaluator: Path,
    command: Sequence[str],
    *,
    uid: int,
    gid: int,
    readonly_mounts: Sequence[tuple[Path, str]],
) -> list[str]:
    if uid <= 0 or gid < 0:
        raise ValueError("container process must use a non-root UID")
    if not command or any(not isinstance(arg, str) or not arg for arg in command):
        raise ValueError("container command must be a non-empty argv array")
    if not adapter.image or not adapter.image_digest.startswith("sha256:"):
        raise ValueError("adapter must pin a container image digest")
    if adapter.resources is None:
        raise ValueError("adapter must pin container resources")

    argv = [
        "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true", f"--user={uid}:{gid}",
        f"--pids-limit={adapter.resources['pids']}",
        f"--memory={adapter.resources['memory_bytes']}", f"--cpus={adapter.resources['cpus']}",
        "--tmpfs=/tmp:rw,nosuid,nodev,exec,size=4g",
        "--tmpfs=/work/.cache:rw,nosuid,nodev,exec,size=2g,mode=1777",
        f"--mount=type=bind,src={workspace.resolve()},dst=/work",
        f"--mount=type=bind,src={evaluator.resolve()},dst=/evaluator,readonly",
        "--workdir=/work", "--env=HOME=/tmp", "--env=GOCACHE=/work/.cache/gocache",
    ]
    for source, target in readonly_mounts:
        argv.append(f"--mount=type=bind,src={source.resolve()},dst={target},readonly")
    argv.extend((f"{adapter.image}@{adapter.image_digest}", *command))
    return argv


def run_container(argv: Sequence[str], timeout_seconds: int, cwd: Path) -> ContainerResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            list(argv), cwd=cwd, capture_output=True, text=True, timeout=timeout_seconds, check=False
        )
        return ContainerResult(tuple(argv), completed.returncode, completed.stdout, completed.stderr,
                               time.monotonic() - started)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return ContainerResult(tuple(argv), 124, stdout, stderr, time.monotonic() - started, timed_out=True)


def run_container_bounded(
    argv: Sequence[str],
    timeout_seconds: int,
    cwd: Path,
    *,
    max_stdout_bytes: int,
    max_stderr_bytes: int = 1024 * 1024,
) -> ContainerResult:
    """Capture a bounded amount of output and kill the process on overflow."""
    if timeout_seconds < 1 or max_stdout_bytes < 1 or max_stderr_bytes < 1:
        raise ValueError("timeout and output limits must be positive")
    started = time.monotonic()
    process = subprocess.Popen(
        list(argv), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=False, bufsize=0, start_new_session=True,
    )
    stdout = bytearray()
    stderr = bytearray()
    output_limited = threading.Event()

    def kill_process_group() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def consume(stream, buffer: bytearray, limit: int) -> None:
        assert stream is not None
        try:
            while True:
                chunk = stream.read(64 * 1024)
                if not chunk:
                    return
                room = limit - len(buffer)
                if room > 0:
                    buffer.extend(chunk[:room])
                if len(chunk) > max(room, 0):
                    output_limited.set()
                    kill_process_group()
        finally:
            stream.close()

    stdout_thread = threading.Thread(target=consume, args=(process.stdout, stdout, max_stdout_bytes), daemon=True)
    stderr_thread = threading.Thread(target=consume, args=(process.stderr, stderr, max_stderr_bytes), daemon=True)
    stdout_thread.start()
    stderr_thread.start()
    timed_out = False
    try:
        process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_process_group()
        process.wait()
    stdout_thread.join()
    stderr_thread.join()
    return ContainerResult(
        tuple(argv), process.returncode, stdout.decode("utf-8", "replace"), stderr.decode("utf-8", "replace"),
        time.monotonic() - started, timed_out=timed_out, output_limited=output_limited.is_set(),
    )
