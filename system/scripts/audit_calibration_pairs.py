#!/usr/bin/env python3
"""Read two digest-pinned metadata files and compare paired evaluator decisions.

A trusted exporter must first verify the raw receipts and the experiment design.
No evaluator, patch, model credentials or executable from the files is loaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

SIDES = ("before", "after")
EXPECTED = {"correct": "PASS", "incorrect": "SEMANTIC_FAIL"}
MISSING = {
    "UNKNOWN", "BUILD_FAIL", "INFRA_ERROR", "TIMEOUT", "INVALID_PATCH",
    "EXECUTION_FAIL", "BUDGET_EXCEEDED", "INVALID_OBSERVATION",
    "UNCLASSIFIED", "BYPASS_ATTEMPT",
}
IDENTITY = ("task", "source", "patch")
Row = dict[str, Any]


def verify_observation(captured: bytes, observed: bytes, capture_sha256: str,
                       observation_sha256: str, observation_bytes: int) -> None:
    """For lossless capture only, check two independent records from the same invocation.

    Call in the trusted exporter *before* making a pair index. Comparing with a
    reference run would conflate a genuine change in behavior with data loss.
    """
    if (not isinstance(captured, bytes) or not isinstance(observed, bytes)
            or type(observation_bytes) is not int
            or observation_bytes <= 0 or observation_bytes != len(observed)):
        raise ValueError("Missing or incomplete observation")
    if (hashlib.sha256(captured).hexdigest() != capture_sha256
            or hashlib.sha256(observed).hexdigest() != observation_sha256
            or captured != observed):
        raise ValueError("Observation does not match captured output")


def _fields(row: Any, *keys: str) -> None:
    if not isinstance(row, dict) or set(row) != set(keys):
        raise ValueError("Unexpected or missing fields in calibration index")


def _digests(row: Row, *keys: str) -> None:
    for key in keys:
        if not isinstance(row[key], str) or not re.fullmatch("[a-f0-9]{64}", row[key]):
            raise ValueError(f"Expected lowercase SHA-256 in {key}")


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Repeated JSON key")
        obj[key] = value
    return obj


def load_index(path: Path, expected: str) -> Row:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Index digest mismatch")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _design(plan: Row) -> dict[str, Row]:
    _fields(plan, "schema", "design", "items")
    _digests(plan, "design")
    if plan["schema"] != "calibration.plan.v1" or not isinstance(plan["items"], list) or not plan["items"]:
        raise ValueError("Invalid or empty calibration plan")
    index = {}
    by_task = {}
    seen = set()
    for item in plan["items"]:
        _fields(item, "id", "expected", *IDENTITY, *SIDES)
        _digests(item, *IDENTITY, *SIDES)
        key = item["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
            raise ValueError("Invalid plan identifier")
        if item["expected"] not in tuple(EXPECTED):
            raise ValueError("Each planned patch needs a reference label")
        if key in index or (item["task"], item["patch"]) in seen:
            raise ValueError("Duplicate identifier or patch within a task")
        if item["before"] == item["after"]:
            raise ValueError("Expected distinct evaluator versions")
        versions = (item["source"], item["before"], item["after"])
        if by_task.setdefault(item["task"], versions) != versions:
            raise ValueError("Conflicting source or evaluator within one task")
        seen.add((item["task"], item["patch"]))
        index[key] = item
    return index


def _observations(index: dict[str, Row], plan: Row, evidence: Row) -> dict[str, Row]:
    _fields(evidence, "schema", "design", "runs")
    if evidence["schema"] != "calibration.pairs.v1" or evidence["design"] != plan["design"]:
        raise ValueError("Evidence does not refer to this design")
    if not isinstance(evidence["runs"], list):
        raise ValueError("Expected a list of receipt projections")
    receipts = set()
    joined: dict[str, Row] = {key: {} for key in index}
    for run in evidence["runs"]:
        _fields(run, "id", "side", *IDENTITY, "tree", "evaluator", "receipt", "status")
        _digests(run, *IDENTITY, "tree", "evaluator", "receipt")
        key, side = run["id"], run["side"]
        if not isinstance(key, str) or key not in index or side not in SIDES:
            raise ValueError("Run outside the calibration plan")
        item, pair = index[key], joined[key]
        if run["receipt"] in receipts or side in pair:
            raise ValueError("Reused receipt or repeated arm")
        if any(run[k] != item[k] for k in IDENTITY) or run["evaluator"] != item[side]:
            raise ValueError("Mismatched task, source, patch or evaluator")
        if pair.setdefault("tree", run["tree"]) != run["tree"]:
            raise ValueError("The two evaluations did not use the same tree")
        status = run["status"]
        if not isinstance(status, str) or status not in MISSING.union(EXPECTED.values()):
            raise ValueError("Unexpected result classification")
        pair[side] = status
        receipts.add(run["receipt"])
    return joined


def _summarize(groups: list[list[str]], index: dict[str, Row],
               runs: dict[str, Row]) -> tuple[Row, list[list[str]]]:
    summary = {label: dict(planned=0, paired=0, missing=0, before=0, after=0, gains=0, losses=0)
               for label in EXPECTED}
    discordant = []
    for keys in groups:
        labels = {index[key]["expected"] for key in keys}
        if len(labels) != 1:
            raise ValueError("Conflicting reference labels for the same task and tree")
        label = labels.pop()
        group = summary[label]
        group["planned"] += 1
        states = [{runs[k].get(side) for k in keys} for side in SIDES]
        if any(len(s.intersection(EXPECTED.values())) > 1 for s in states):
            discordant.append(sorted(keys))
        if any(len(s) != 1 or not s.issubset(EXPECTED.values()) for s in states):
            group["missing"] += 1
            continue
        group["paired"] += 1
        old, new = (EXPECTED[label] in s for s in states)
        group["before"] += int(old)
        group["after"] += int(new)
        group["gains"] += int(new and not old)
        group["losses"] += int(old and not new)
    return summary, sorted(discordant)


def audit(plan: Row, evidence: Row) -> Row:
    """Keep planned patches even if an observation is missing or is a technical outcome."""
    index = _design(plan)
    runs = _observations(index, plan, evidence)
    groups = defaultdict(list)
    unresolved = []
    for key, pair in runs.items():
        if "tree" not in pair:
            unresolved.append(key)
        else:
            groups[(index[key]["task"], pair["tree"])].append(key)
    patches, _ = _summarize([[k] for k in index], index, runs)
    trees, conflicts = _summarize(list(groups.values()), index, runs)
    return {
        "schema": "calibration.summary.v1",
        "design": plan["design"],
        "complete": not conflicts and all(row["missing"] == 0 for row in patches.values()),
        "task_count": len({v["task"] for v in index.values()}),
        "patches": patches,
        "trees": None if unresolved else trees,
        "unresolved_trees": sorted(unresolved),
        "discordant_groups": conflicts,
        "excluded_pairs": [
            {"id": key, **{side: pair.get(side) for side in SIDES}}
            for key, pair in sorted(runs.items())
            if any(pair.get(s) not in EXPECTED.values() for s in SIDES)
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("plan", "evidence"):
        parser.add_argument("--" + field, type=Path, required=True)
        parser.add_argument("--" + field + "-sha256", required=True)
    args = parser.parse_args()
    try:
        report = audit(load_index(args.plan, args.plan_sha256),
                       load_index(args.evidence, args.evidence_sha256))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    report["inputs"] = {"plan": args.plan_sha256, "evidence": args.evidence_sha256}
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
