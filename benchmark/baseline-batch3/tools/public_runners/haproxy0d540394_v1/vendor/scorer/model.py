from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class AdapterError(ValueError):
    """Raised when an evaluator adapter is incomplete or malformed."""


@dataclass(frozen=True)
class Adapter:
    case_id: str
    patchable_paths: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    broken_archive: str = ""
    broken_sha256: str = ""
    image: str = ""
    image_digest: str = ""
    build_argv: tuple[str, ...] = ()
    verify_argv: tuple[str, ...] = ()
    timeout_seconds: int = 0
    resources: dict[str, object] | None = None
    cells: tuple[dict[str, object], ...] = ()
    verifier_sha256: str = ""
    fixture_hashes: dict[str, str] | None = None
    evaluator_archive: str = ""
    evaluator_sha256: str = ""
    verifier_path: str = ""
    read_only_mounts: tuple[dict[str, str], ...] = ()
    adapter_path: Path | None = None


_REQUIRED = {
    "schema_version", "case_id", "broken_archive", "broken_sha256", "evaluator_archive", "evaluator_sha256", "verifier_path",
    "read_only_mounts", "image", "image_digest",
    "patchable_paths", "forbidden_paths", "build_argv", "verify_argv", "timeout_seconds",
    "resources", "cells", "verifier_sha256", "fixture_hashes",
}
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_CELL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _str_list(data: object, field: str, *, non_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(data, list) or (non_empty and not data) or not all(isinstance(x, str) for x in data):
        raise AdapterError(f"{field} must be a {'non-empty ' if non_empty else ''}array of strings")
    return tuple(data)


def _sha(data: object, field: str) -> str:
    if not isinstance(data, str) or not _SHA256.fullmatch(data):
        raise AdapterError(f"{field} must be a lowercase SHA-256 hex digest")
    return data


def _safe_relative(value: str, field: str) -> str:
    path = PurePosixPath(value)
    if "\\" in value or "\x00" in value or path.is_absolute() or ".." in path.parts or not path.parts:
        raise AdapterError(f"{field} must be a safe relative path")
    return path.as_posix()


def load_adapter(path: Path) -> Adapter:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdapterError(f"cannot read adapter: {path}") from exc
    if not isinstance(data, dict):
        raise AdapterError("adapter root must be an object")
    missing = sorted(_REQUIRED - data.keys())
    extra = sorted(data.keys() - _REQUIRED)
    if missing or extra:
        raise AdapterError(f"adapter fields invalid; missing={missing}, extra={extra}")
    if data["schema_version"] != "contractedge.candidate_evaluator_adapter.v1":
        raise AdapterError("unsupported adapter schema_version")
    if not isinstance(data["case_id"], str) or not data["case_id"].strip():
        raise AdapterError("case_id must be a non-empty string")
    for field in ("broken_archive", "image"):
        if not isinstance(data[field], str) or not data[field].strip():
            raise AdapterError(f"{field} must be a non-empty string")
    _safe_relative(data["broken_archive"], "broken_archive")
    if not isinstance(data["evaluator_archive"], str) or not data["evaluator_archive"].strip():
        raise AdapterError("evaluator_archive must be a non-empty string")
    _safe_relative(data["evaluator_archive"], "evaluator_archive")
    if not isinstance(data["verifier_path"], str) or not data["verifier_path"]:
        raise AdapterError("verifier_path must be a non-empty relative path")
    _safe_relative(data["verifier_path"], "verifier_path")
    if "@" in data["image"]:
        raise AdapterError("image must omit tag/digest suffix; use image_digest for immutable identity")
    if not isinstance(data["image_digest"], str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", data["image_digest"]):
        raise AdapterError("image_digest must use sha256:<64 lowercase hex>")
    patchable = _str_list(data["patchable_paths"], "patchable_paths", non_empty=True)
    forbidden = _str_list(data["forbidden_paths"], "forbidden_paths")
    build = _str_list(data["build_argv"], "build_argv")
    verify = _str_list(data["verify_argv"], "verify_argv", non_empty=True)
    if not all(patchable) or not all(forbidden) or not all(build) or not all(verify):
        raise AdapterError("path patterns and argv elements cannot be empty")
    for command in (build, verify, *(tuple(cell.get("argv", [])) for cell in data["cells"] if isinstance(cell, dict))):
        if command and command[0] in {"sh", "bash", "dash", "zsh", "cmd", "powershell"} and any(arg in {"-c", "/c", "-Command"} for arg in command[1:2]):
            raise AdapterError("shell command strings are not accepted; use an argv command or pinned script")
    timeout = data["timeout_seconds"]
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
        raise AdapterError("timeout_seconds must be a positive integer")
    resources = data["resources"]
    if not isinstance(resources, dict) or set(resources) != {"cpus", "memory_bytes", "pids"}:
        raise AdapterError("resources must contain exactly cpus, memory_bytes, and pids")
    if not isinstance(resources["cpus"], (int, float)) or isinstance(resources["cpus"], bool) or resources["cpus"] <= 0:
        raise AdapterError("resources.cpus must be positive")
    for field in ("memory_bytes", "pids"):
        if not isinstance(resources[field], int) or isinstance(resources[field], bool) or resources[field] < 1:
            raise AdapterError(f"resources.{field} must be a positive integer")
    if not isinstance(data["cells"], list) or not data["cells"]:
        raise AdapterError("cells must be a non-empty array")
    cells = []
    cell_names: set[str] = set()
    for cell in data["cells"]:
        if not isinstance(cell, dict) or set(cell) != {"name", "argv", "expected", "pass_marker", "semantic_fail_marker"}:
            raise AdapterError("each cell must contain exactly name, argv, expected, pass_marker, and semantic_fail_marker")
        argv = _str_list(cell["argv"], "cells.argv", non_empty=True)
        if (not isinstance(cell["name"], str) or not _CELL_NAME.fullmatch(cell["name"])
                or cell["name"] in cell_names or cell["expected"] not in {"PASS", "SEMANTIC_FAIL"}):
            raise AdapterError("invalid cell name or expected outcome")
        cell_names.add(cell["name"])
        if not isinstance(cell["pass_marker"], str) or not cell["pass_marker"]:
            raise AdapterError("each cell needs a non-empty pass_marker")
        if not isinstance(cell["semantic_fail_marker"], str) or not cell["semantic_fail_marker"]:
            raise AdapterError("each cell needs a non-empty semantic_fail_marker")
        if cell["pass_marker"] == cell["semantic_fail_marker"]:
            raise AdapterError("cell outcome markers must be distinct")
        cells.append({
            "name": cell["name"], "argv": list(argv), "expected": cell["expected"],
            "pass_marker": cell["pass_marker"], "semantic_fail_marker": cell["semantic_fail_marker"],
        })
    fixture_hashes = data["fixture_hashes"]
    if not isinstance(fixture_hashes, dict):
        raise AdapterError("fixture_hashes must be an object")
    for name, digest in fixture_hashes.items():
        if not isinstance(name, str) or not name:
            raise AdapterError("fixture paths must be non-empty strings")
        _sha(digest, f"fixture_hashes[{name}]")
    read_only_mounts = data["read_only_mounts"]
    if not isinstance(read_only_mounts, list):
        raise AdapterError("read_only_mounts must be an array")
    normalized_mounts = []
    targets: set[str] = set()
    for mount in read_only_mounts:
        if not isinstance(mount, dict) or set(mount) != {"archive", "sha256", "target"}:
            raise AdapterError("each read-only mount must contain exactly archive, sha256, and target")
        if not isinstance(mount["archive"], str) or not mount["archive"]:
            raise AdapterError("read-only mount archive must be a non-empty string")
        _safe_relative(mount["archive"], "read_only_mount.archive")
        if not isinstance(mount["target"], str) or not mount["target"].startswith("/"):
            raise AdapterError("read-only mount target must be absolute")
        posix_target = PurePosixPath(mount["target"])
        if any(part in {".", ".."} for part in posix_target.parts):
            raise AdapterError("read-only mount target cannot contain dot segments")
        target = posix_target.as_posix().rstrip("/")
        if not target.startswith("/work/.contractedge-deps/"):
            raise AdapterError("read-only mount targets must use /work/.contractedge-deps/<name>")
        if target in targets:
            raise AdapterError("duplicate read-only mount target")
        if any(target.startswith(existing + "/") or existing.startswith(target + "/") for existing in targets):
            raise AdapterError("read-only mount targets cannot overlap")
        targets.add(target)
        normalized_mounts.append({"archive": mount["archive"], "sha256": _sha(mount["sha256"], "read_only_mount.sha256"), "target": target})

    return Adapter(
        case_id=data["case_id"], patchable_paths=patchable, forbidden_paths=forbidden,
        broken_archive=data["broken_archive"], broken_sha256=_sha(data["broken_sha256"], "broken_sha256"),
        image=data["image"], image_digest=data["image_digest"], build_argv=build, verify_argv=verify,
        timeout_seconds=timeout, resources=resources, cells=tuple(cells),
        verifier_sha256=_sha(data["verifier_sha256"], "verifier_sha256"),
        fixture_hashes=fixture_hashes,
        evaluator_archive=data["evaluator_archive"], evaluator_sha256=_sha(data["evaluator_sha256"], "evaluator_sha256"),
        verifier_path=data["verifier_path"],
        read_only_mounts=tuple(normalized_mounts), adapter_path=path.resolve(),
    )
