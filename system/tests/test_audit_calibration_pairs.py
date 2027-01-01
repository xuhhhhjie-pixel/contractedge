"""Small, artificial examples only. No evaluator or runtime is needed."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from audit_calibration_pairs import audit, load_index, verify_observation
finally:
    sys.path.pop(0)


def digest(x):
    return hashlib.sha256(x.encode()).hexdigest()


def sample():
    plan = {"schema": "calibration.plan.v1", "design": digest("locked design"), "items": []}
    evidence = {"schema": "calibration.pairs.v1", "design": plan["design"], "runs": []}
    # Two patches materialize the same tree. One other error is lost after the revision.
    for key, kind, tree, before, after in [
        ("variant1", "incorrect", "one", "PASS", "SEMANTIC_FAIL"),
        ("variant2", "incorrect", "one", "PASS", "SEMANTIC_FAIL"),
        ("variant3", "incorrect", "two", "SEMANTIC_FAIL", "PASS"),
        ("alternative", "correct", "three", "PASS", "PASS"),
    ]:
        p = dict(id=key, expected=kind, task=digest("task"), source=digest("broken"),
                 patch=digest(key), before=digest("earlier"), after=digest("revised"))
        plan["items"].append(p)
        for side, status in (("before", before), ("after", after)):
            evidence["runs"].append(dict(
                id=key, side=side, task=p["task"], source=p["source"], patch=p["patch"],
                tree=digest(tree), evaluator=p[side], receipt=digest(key + side), status=status))
    return plan, evidence


class CalibrationTests(unittest.TestCase):
    def test_lossless_capture_checks_the_exact_bytes_of_this_run(self):
        wire = b'{"result": "ok"}\n'
        tag = hashlib.sha256(wire).hexdigest()
        verify_observation(wire, wire, tag, tag, len(wire))
        for actual in (wire.rstrip(), wire + b" ", b"", b'{"result": null}\n'):
            with self.subTest(actual=actual), self.assertRaises(ValueError):
                # Both files match their own checksums but the capture changed on the way.
                verify_observation(wire, actual, tag, hashlib.sha256(actual).hexdigest(), len(actual))
        for length in (0, len(wire) + 1, float(len(wire))):
            with self.assertRaises(ValueError):
                verify_observation(wire, wire, tag, tag, length)
        with self.assertRaises(ValueError):
            verify_observation(b"x", b"x", digest("x"), digest("x"), True)

    def test_empty_or_modified_capture_is_not_adjudicable(self):
        with self.assertRaises(ValueError):
            verify_observation(b"", b"", digest(""), digest(""), 0)
        for first, second in (("x", "y"), ("y", "x"), ("y", "y")):
            with self.assertRaises(ValueError):
                verify_observation(b"x", b"x", digest(first), digest(second), 1)

    def test_equal_tree_counts_once_for_one_task(self):
        p, r = sample()
        result = audit(p, r)
        self.assertEqual(result["patches"]["incorrect"]["planned"], 3)
        self.assertEqual(result["patches"]["incorrect"]["gains"], 2)
        bad = result["trees"]["incorrect"]
        self.assertEqual([bad[k] for k in ("planned", "paired", "before", "after", "gains", "losses")],
                         [2, 2, 1, 1, 1, 1])
        self.assertEqual(result["trees"]["correct"]["after"], 1)
        self.assertEqual(result["task_count"], 1)

    def test_equal_tree_in_another_task_is_separate(self):
        p, r = sample()
        p["items"][0]["task"] = digest("other")
        for v in r["runs"][:2]:
            v["task"] = digest("other")
        report = audit(p, r)
        self.assertEqual(report["trees"]["incorrect"]["planned"], 3)
        self.assertEqual(report["task_count"], 2)

    def test_incomplete_pair_does_not_reward_rejection(self):
        for state in ("BUILD_FAIL", "UNKNOWN", "INFRA_ERROR", "TIMEOUT", "INVALID_PATCH", None):
            p, r = sample()
            if state is None:
                r["runs"].pop(1)
            else:
                r["runs"][1]["status"] = state
            result = audit(p, r)
            self.assertEqual(result["patches"]["incorrect"]["paired"], 2)
            self.assertEqual(result["trees"]["incorrect"]["paired"], 1)
            self.assertEqual(result["trees"]["incorrect"]["gains"], 0)
            self.assertFalse(result["complete"])

    def test_technical_outcomes_remain_distinguishable(self):
        for status in ("EXECUTION_FAIL", "BUDGET_EXCEEDED", "INVALID_OBSERVATION",
                       "UNCLASSIFIED", "BYPASS_ATTEMPT"):
            with self.subTest(status=status):
                plan, receipts = sample()
                receipts["runs"][1]["status"] = status
                result = audit(plan, receipts)
                self.assertEqual(result["excluded_pairs"], [
                    {"id": "variant1", "before": "PASS", "after": status}
                ])
                self.assertEqual(result["trees"]["incorrect"]["missing"], 1)
                self.assertEqual(result["patches"]["incorrect"]["paired"], 2)
                self.assertFalse(result["complete"])

    def test_a_receipt_for_an_unknown_outcome_does_not_count(self):
        plan, receipts = sample()
        receipts["runs"][1]["status"] = "OTHER_OUTCOME"
        with self.assertRaises(ValueError):
            audit(plan, receipts)

    def test_both_sides_missing_are_still_planned(self):
        p, r = sample()
        del r["runs"][-2:]
        report = audit(p, r)
        self.assertEqual(report["patches"]["correct"]["planned"], 1)
        self.assertEqual(report["patches"]["correct"]["paired"], 0)
        self.assertIsNone(report["trees"])
        self.assertEqual(report["unresolved_trees"], ["alternative"])

    def test_conflicting_replicates_are_not_a_vote(self):
        p, r = sample()
        r["runs"][0]["status"] = "SEMANTIC_FAIL"
        m = audit(p, r)
        self.assertFalse(m["complete"])
        self.assertEqual(m["trees"]["incorrect"]["paired"], 1)
        self.assertEqual(m["discordant_groups"], [["variant1", "variant2"]])

    def test_same_tree_must_not_have_two_truth_labels(self):
        p, r = sample()
        p["items"][1]["expected"] = "correct"
        with self.assertRaises(ValueError):
            audit(p, r)

    def test_no_silent_switch_of_bindings(self):
        for field in ("task", "source", "tree", "patch", "evaluator"):
            p, r = sample()
            r["runs"][1][field] = digest("other")
            with self.assertRaises(ValueError, msg=field):
                audit(p, r)
        p, r = sample()
        r["design"] = digest("other")
        with self.assertRaises(ValueError):
            audit(p, r)
        p, r = sample()
        p["items"][0]["before"] = r["runs"][0]["evaluator"] = digest("other")
        with self.assertRaises(ValueError):
            audit(p, r)

    def test_no_reuse_or_unplanned_or_malformed_entries(self):
        for field, value in (("id", "not_planned"), ("side", "new"), ("receipt", "x"),
                             ("receipt", digest("variant1before")), ("status", "OK"),
                             ("status", True), ("extra", "data")):
            p, r = sample()
            r["runs"][1][field] = value
            with self.assertRaises(ValueError, msg=field):
                audit(p, r)
        for which in ("runs", "items"):
            p, r = sample()
            rows = (p if which == "items" else r)[which]
            copy = deepcopy(rows[0])
            if which == "runs":
                copy["receipt"] = digest("second attempt")
            rows.append(copy)
            with self.assertRaises(ValueError):
                audit(p, r)

    def test_plan_uniqueness(self):
        for field, value in (("expected", "pass"), ("source", digest("other")),
                             ("patch", digest("variant2")), ("after", digest("earlier"))):
            p, r = sample()
            p["items"][0][field] = value
            with self.assertRaises(ValueError):
                audit(p, {**r, "runs": []})

    def test_file_identity_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "test.json"
            for raw in ('{"items":[],"items":[]}', '{"items":{"x":33,"x":5}}'):
                f.write_bytes(raw.encode())
                with self.assertRaises(ValueError):
                    load_index(f, digest(raw))
            with self.assertRaises(ValueError):
                load_index(f, digest("other"))

    def test_cli_roundtrip_and_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [sys.executable, str(SCRIPTS / "audit_calibration_pairs.py")]
            p, r = sample()
            for name, data in (("plan", p), ("evidence", r)):
                f = Path(tmp) / name
                raw = json.dumps(data)
                f.write_bytes(raw.encode())
                cmd.extend(["--" + name, str(f), "--" + name + "-sha256", digest(raw)])
            match = subprocess.run(cmd, check=True, capture_output=True, text=True)
            report = json.loads(match.stdout)
            self.assertEqual(report["trees"], audit(p, r)["trees"])
            self.assertEqual(report["inputs"]["evidence"], cmd[-1])
            bad = subprocess.run(cmd[:-1] + [digest("other")], capture_output=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, b"")


if __name__ == "__main__":
    unittest.main()
