from __future__ import annotations

import hashlib
import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from scorer.model import Adapter


class PatchValidationError(ValueError):
    """Raised when a candidate patch is malformed or escapes policy."""


@dataclass(frozen=True)
class ValidatedPatch:
    raw: bytes
    changed_paths: tuple[str, ...]
    sha256: str


_DIFF_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")


def _normalize_path(raw: str) -> str:
    if not raw or raw == "/dev/null":
        raise PatchValidationError("empty path")
    if "\\" in raw or "\x00" in raw or raw.startswith("/"):
        raise PatchValidationError(f"unsafe path: {raw!r}")
    path = PurePosixPath(raw)
    if any(part in ("", ".", "..") for part in path.parts) or path.parts[0] in {".git", ".contractedge-deps"}:
        raise PatchValidationError(f"unsafe path: {raw!r}")
    if any(ord(ch) < 32 for ch in raw):
        raise PatchValidationError("control character in path")
    return path.as_posix()


def _allowed(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def validate_submission(diff: bytes, adapter: Adapter) -> ValidatedPatch:
    if len(diff) > 4 * 1024 * 1024:
        raise PatchValidationError("patch exceeds 4 MiB")
    if diff == b"":
        return ValidatedPatch(diff, (), hashlib.sha256(diff).hexdigest())
    try:
        text = diff.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PatchValidationError("patch must be UTF-8 text") from exc
    if "GIT binary patch" in text or "Binary files " in text:
        raise PatchValidationError("binary patches are not accepted")

    lines = text.splitlines()
    sections: list[tuple[tuple[str, str], bool]] = []
    current: tuple[str, str] | None = None
    old_new: tuple[str, str] | None = None
    header_stage = 0
    current_new_file = False
    for line in lines:
        if line.startswith(("old mode ", "new mode ", "deleted file mode ", "rename from ", "rename to ", "copy from ", "copy to ")):
            raise PatchValidationError("mode changes, renames and copies are not accepted")
        if line.startswith("new file mode "):
            if line != "new file mode 100644" or current is None or header_stage != 0 or current_new_file:
                raise PatchValidationError("only regular 100644 new files are accepted")
            current_new_file = True
            continue
        match = _DIFF_RE.fullmatch(line)
        if match:
            if current is not None:
                if old_new is None:
                    raise PatchValidationError("diff section has no ---/+++ header")
                sections.append((old_new, current_new_file))
            left, right = match.groups()
            if left.startswith('"') or right.startswith('"'):
                raise PatchValidationError("quoted or escaped paths are not accepted")
            current = (_normalize_path(left), _normalize_path(right))
            old_new = None
            header_stage = 0
            current_new_file = False
            continue
        if current is not None and header_stage == 0 and line.startswith("--- "):
            old = line[4:]
            old = old[2:] if old.startswith("a/") else old
            old_new = ("/dev/null" if old == "/dev/null" else _normalize_path(old), "")
            header_stage = 1
            continue
        if current is not None and header_stage == 1 and line.startswith("+++ "):
            if old_new is None:
                raise PatchValidationError("unexpected +++ file header")
            new = line[4:]
            new = new[2:] if new.startswith("b/") else new
            old_new = (old_new[0], "/dev/null" if new == "/dev/null" else _normalize_path(new))
            header_stage = 2

    if current is not None:
        if old_new is None:
            raise PatchValidationError("diff section has no ---/+++ header")
        sections.append((old_new, current_new_file))
    if not sections:
        raise PatchValidationError("no unified diff file sections found")

    changed: list[str] = []
    for (git_old, git_new), ((header_old, header_new), is_new_file) in zip(
        [(_normalize_path(m.group(1)), _normalize_path(m.group(2))) for line in lines if (m := _DIFF_RE.fullmatch(line))],
        sections,
    ):
        if is_new_file != (header_old == "/dev/null") or (is_new_file and header_new == "/dev/null"):
            raise PatchValidationError("new-file mode and unified headers disagree")
        old_path = git_old if header_old == "/dev/null" else header_old
        new_path = git_new if header_new == "/dev/null" else header_new
        if git_old != old_path or git_new != new_path:
            raise PatchValidationError("diff headers disagree")
        if old_path != new_path:
            raise PatchValidationError("renames and copies are not accepted")
        path = old_path
        if path in changed:
            raise PatchValidationError(f"duplicate patch path: {path}")
        if any(_allowed(path, (pattern,)) for pattern in adapter.forbidden_paths):
            raise PatchValidationError(f"forbidden path: {path}")
        if not _allowed(path, adapter.patchable_paths):
            raise PatchValidationError(f"path outside patch allowlist: {path}")
        changed.append(path)

    return ValidatedPatch(diff, tuple(changed), hashlib.sha256(diff).hexdigest())


def apply_patch(source: Path, patch: ValidatedPatch) -> list[str]:
    root = source.resolve(strict=True)
    if not patch.raw:
        return []
    for relative in patch.changed_paths:
        target = root / relative
        cursor = root
        for part in PurePosixPath(relative).parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise PatchValidationError(f"patch path traverses symlink: {relative}")
        if not target.resolve(strict=False).is_relative_to(root):
            raise PatchValidationError(f"patch path escapes source root: {relative}")
    proc = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"],
        input=patch.raw,
        cwd=root,
        capture_output=True,
        check=False,
    )
    if proc.returncode:
        raise PatchValidationError(proc.stderr.decode("utf-8", "replace").strip() or "git apply rejected patch")
    return list(patch.changed_paths)
