"""Prepare a baseline's editable workspace from public artifacts only."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

from scorer.executor import safe_extract_archive, source_tree_sha256


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inside(root, relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("unsafe package path")
    resolved = (root / path).resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("path escapes public package")
    return resolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-root", required=True, type=Path)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--git", action="store_true", help="create a fresh local git baseline, without historical commits")
    parser.add_argument("--source-tree-sha256")
    args = parser.parse_args()
    try:
        public = args.public_root.resolve(strict=True)
        rows = [json.loads(line) for line in (public / "manifest.jsonl").read_text().splitlines() if line.strip()]
        selected = [row for row in rows if row["case_id"] == args.case_id]
        if len(selected) != 1:
            raise ValueError("case must occur exactly once in public manifest")
        row = selected[0]
        task_root = inside(public, row["task_path"])
        manifest_path = inside(task_root, "manifest.json")
        if sha(manifest_path) != row["task_manifest_sha256"]:
            raise ValueError("task manifest identity mismatch")
        task = json.loads(manifest_path.read_text())
        if task["source_sha256"] != row["source_sha256"]:
            raise ValueError("source identity conflict")
        for relative, expected in task.get("file_sha256", {}).items():
            if sha(inside(task_root, relative)) != expected:
                raise ValueError("public input identity mismatch")
        workspace = args.workspace.resolve(strict=False)
        workspace.mkdir(parents=True, exist_ok=False)
        source_root = safe_extract_archive(inside(task_root, "source.tar.gz"), workspace / "source", row["source_sha256"])
        if args.source_tree_sha256 and source_tree_sha256(source_root) != args.source_tree_sha256:
            raise ValueError("Public source archive tree differs from the release")
        if "published_task_manifest_sha256" in task:
            contract = json.loads(inside(task_root, "environment.json").read_bytes())
            for name, mode in contract["source_file_mode_overrides"].items():
                if (source_root / name).is_symlink():
                    raise ValueError("Unexpected rebuilt source mode override")
                path = inside(source_root, name)
                if not path.is_file() or mode not in ("0644", "0664", "0755", "644", "664", "755", 0o644, 0o664, 0o755):
                    raise ValueError("Unexpected rebuilt source mode override")
                path.chmod(int(mode, 8) if isinstance(mode, str) else mode)
            if source_tree_sha256(source_root) != contract["source_tree_sha256"]:
                raise ValueError("Rebuilt source tree identity differs")
        inputs = workspace / "inputs"
        inputs.mkdir()
        for relative in task["files"]:
            if relative == "source.tar.gz":
                continue
            source = inside(task_root, relative)
            target = inputs / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        if args.git:
            subprocess.run(["git", "init", "--quiet", str(source_root)], check=True)
            # A large snapshot can trigger detached Git maintenance after commit,
            # racing workspace cleanup or a method's edits. Keep it repo-local.
            subprocess.run(["git", "-C", str(source_root), "config", "--local", "gc.auto", "0"], check=True)
            subprocess.run(["git", "-C", str(source_root), "config", "--local", "maintenance.auto", "false"], check=True)
            subprocess.run(["git", "-C", str(source_root), "add", "--all"], check=True)
            subprocess.run(["git", "-C", str(source_root), "-c", "user.name=Benchmark", "-c", "user.email=benchmark@localhost", "commit", "--quiet", "-m", "Public Broken snapshot"], check=True)
        record = {"case_id": args.case_id, "source_root": str(source_root), "inputs_root": str(inputs),
                  "source_sha256": row["source_sha256"], "git_initialized": args.git,
                  "private_materials_loaded": False}
        if row.get('primary_class') == 'R1':
            record['public_helm_run'] = True
        if args.git:
            record["baseline_commit"] = subprocess.check_output(
                ["git", "-C", str(source_root), "rev-parse", "HEAD"], text=True
            ).strip()
        (workspace / "workspace.json").write_text(json.dumps(record, indent=2) + "\n")
        print(json.dumps(record, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"status": "PREPARATION_FAILED", "reason": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
