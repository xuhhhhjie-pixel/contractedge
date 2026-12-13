"""Host a bound native file score in a directory alongside runtime ownership."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


BINDING = "contractedge.native_file_envelope.v1"
DIGEST = re.compile(r"[a-f0-9]{64}")
MAX_SCORE_SIZE = 16 * 1024 * 1024


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def asset(root, relative):
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or ".." in parts:
        raise ValueError("Envelope asset escaped its release root")
    path = root / relative
    if not path.resolve(strict=True).is_relative_to(root) or path.is_symlink() or not path.is_file():
        raise ValueError("Envelope asset is not a confined regular file")
    return path


def read_raw_score(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Native score is not a regular file")
        raw = stream.read(MAX_SCORE_SIZE + 1)
    if len(raw) > MAX_SCORE_SIZE:
        raise ValueError("Native score exceeds the maximum allowed size")
    return raw


def run(root, patch, output):
    root = root.resolve(strict=True)
    binding = json.loads(asset(root, "NATIVE.json").read_bytes())
    if binding.get("schema_version") != BINDING or set(binding) != {"schema_version", "entry", "assets"}:
        raise ValueError("Invalid native file envelope binding")
    expected = binding["assets"]
    if not isinstance(expected, dict) or binding["entry"] not in expected:
        raise ValueError("Native delegate is not covered by the file envelope binding")
    for relative, sha in expected.items():
        if not isinstance(sha, str) or not DIGEST.fullmatch(sha) or digest(asset(root, relative)) != sha:
            raise ValueError("Bound envelope asset digest differs")
    delegate = asset(root, binding["entry"])
    patch = patch.resolve(strict=True)
    if not patch.is_file():
        raise ValueError("Native score submission is not a regular file")
    output.mkdir(mode=0o700, exist_ok=False)
    output = output.resolve(strict=True)
    original = output / "original-native-score.json"
    argv = [sys.executable, "-B", str(delegate), "--patch", str(patch), "--output", str(original)]
    env = os.environ.copy()
    env["CE_SCORE_MANAGED_RUNTIME_ROOT"] = str(output)
    # The native release gate owns the process group. The delegate remains in it
    # so that the bound cleanup sees the same output root after interruption.
    process = subprocess.run(argv, stdin=subprocess.DEVNULL, cwd=root, env=env)
    if not original.exists() and not original.is_symlink():
        return process.returncode
    raw = read_raw_score(original)
    fd = os.open(output / "score.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    return process.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    return run(Path(__file__).parent, args.patch, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
