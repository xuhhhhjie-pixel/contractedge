"""Read the actual BASELINE registration tables at an explicit commit.

Example usage from a clean maintainer clone
    python3 tools/baseline_registration_audit.py --commit <full-sha> \
        --plan /private/TOTAL_PLAN.json --plan-sha256 <digest>

This reports table coverage only. It never binds assets, freezes or launches work.
No historical resource estimate counts as a registration.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

PHASES = ("live_required_free", "sealed_retained", "score_required_free",
          "score_start_margin", "post_score_retained")


def assess(row):
    reasons = []
    lock = row.get("score_admin_lock")
    if not isinstance(lock, dict) or not lock:
        reasons.append("missing_score_lock")
    floors = row.get("resource_floors", {}).get("BASELINE", {})
    for phase in PHASES:
        values = floors.get(phase)
        if not isinstance(values, dict) or any(
                type(values.get(k)) is not int or values[k] < 0 for k in ("bytes", "inodes")):
            reasons.append(phase)
    return reasons


def verified(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Plan or selection identity mismatch")
    return json.loads(data)


def audit(commit, plan, digest):
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Full commit required")

    def table(name):
        data = subprocess.check_output(["git", "show", f"{commit}:system/release/{name}.json"])
        return json.loads(data)

    rows = table("cases") | table("main140_score_locks")
    batches = verified(plan, digest)["batches"]
    if [b["batch"] for b in batches] != [1, 2, 3]:
        raise ValueError("Expected three ordered batches")
    seen = set()
    result = []
    for item in batches:
        path = (plan.parent / item["selection"]).resolve(strict=True)
        if not path.is_relative_to(plan.parent.resolve()):
            raise ValueError("Selection outside plan root")
        selection = verified(path, item["sha256"])
        cases = [cid for unit in selection["units"] for cid in unit["case_order"]]
        if (selection["mode"] != "baseline" or len(cases) != 50
                or len(set(cases)) != 50 or seen.intersection(cases)):
            raise ValueError("Expected 50 distinct BASELINE cases per batch")
        seen.update(cases)
        missing = {cid: issues for cid in cases if (issues := assess(rows.get(cid, {})))}
        result.append(dict(batch=item["batch"], registered=50-len(missing), missing=missing))
    if seen != set(table("main140_cases")["cases"]):
        raise ValueError("Roster mismatch")
    return dict(commit=commit, plan_sha256=digest, scope="REGISTRATION_TABLES_ONLY", batches=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.commit, args.plan, args.plan_sha256), indent=2))
