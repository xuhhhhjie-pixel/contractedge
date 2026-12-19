"""Check the closed suffix before a deferred engineering job.

Only a supplementary check. Callers still need the actual predecessor
verifier, host admission and an exclusive work slot.
"""
import hashlib
import json
from pathlib import Path


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular receipt")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(directory: Path, expected: str):
    terminal = json.loads((directory / "SUPERVISION_TERMINAL.json").read_bytes())
    base = directory / "remaining-23"
    plan = base / "ROUND.json"
    if (digest(plan) != expected or terminal.get("round_sha256") != expected
            or terminal.get("stage") != "CLOSED"
            or terminal.get("planned") != 23 or terminal.get("completed") != 23):
        raise ValueError("Continuation not closed at the pinned round")
    seen = set()
    for i, unit in enumerate(json.loads(plan.read_bytes())["units"], start=1):
        root = base / f"unit-{i:02d}"
        if unit["number"] != i or digest(root / "batch/freeze.json") != unit["freeze_sha256"]:
            raise ValueError("Unit identity mismatch")
        report = json.loads((root / "logs/BATCH_TERMINAL.json").read_bytes())
        slots = [r["slot"] for r in unit["slots"]]
        if (report["state"] != "COMPLETED" or set(report["slots"]) != set(slots)
                or len(set(slots)) != len(slots) or seen.intersection(slots)):
            raise ValueError("Incomplete or duplicate slots")
        for row in report["slots"].values():
            score = row["score"]
            if (row["status"] != "COMPLETED" or score["scorer_invocations"] != 1
                    or not row["patch_sha256"] or score["patch_sha256"] != row["patch_sha256"]
                    or (score["status"], score["exit_code"]) not in
                    {("PASS", 0), ("SEMANTIC_FAIL", 1)}):
                raise ValueError("Incomplete original score")
        seen.update(slots)
    if len(seen) != 23:
        raise ValueError("Incomplete suffix")
    return terminal
