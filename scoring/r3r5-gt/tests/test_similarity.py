"""Offline regression tests with synthetic patches only."""
import argparse
from collections import Counter
import csv
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

import pack
import similarity as m

SOURCE = b"diff --git a/lib/a.go b/lib/a.go\n--- a/lib/a.go\n+++ b/lib/a.go\n"
PATCH = SOURCE + b"@@ -1 +1,2 @@\n-old()\n+new( x )\n+new( x )\n"
OTHER = SOURCE + b"@@ -1 +1 @@\n-new(x)\n+old()\n"


def synthetic():
    return dict(case_id="SYNTHETIC-61", position=61, batch=2, seed=12, primary_class="R3",
                allowed_paths=["lib/*.go"], forbidden_paths=["lib/private*"], case_version="v1",
                source_sha256="a" * 64, task_manifest_sha256="b" * 64, dataset_sha256="c" * 64,
                dataset_tag="public", base_commit="1" * 40, git_tree="2" * 40,
                reference_sha256=m.digest(PATCH))


class Metrics(unittest.TestCase):
    def test_duplicate_counts_whitespace_and_sign(self):
        ref = m.exact.changes(PATCH)
        a = m.exact.changes(OTHER)
        result = m.compare(a, ref)
        self.assertEqual(result["matched_lines"], 0)
        self.assertEqual(result["reference_lines"], 3)
        self.assertEqual(result["lemod_reference_lines"], 2)
        self.assertEqual(result["lemod_f1"], 1)
        self.assertEqual(result["f1"], 0)

    def test_direction_and_filename_are_part_of_the_primary_key(self):
        ref = m.exact.changes(PATCH)
        for other in (OTHER.replace(b"new(x)", b"new( x )"), PATCH.replace(b"a.go", b"b.go")):
            match = m.compare(m.exact.changes(other), ref)
            self.assertEqual(match["f1"], 0)
            self.assertEqual(match["lemod_f1"], 1)

    def test_exact_blank_and_duplicate(self):
        ref = m.exact.changes(PATCH)
        half = m.exact.changes(SOURCE + b"@@ -1 +1,2 @@\n-old()\n+new( x )\n+ \n")
        result = m.compare(half, ref)
        self.assertEqual(result["matched_lines"], 2)
        self.assertEqual(result["f1"], 2 / 3)
        self.assertEqual(result["lemod_f1"], 1)
        self.assertEqual(m.compare(Counter(), Counter())["lemod_f1"], 0)

    def test_missing_and_empty(self):
        ref = m.exact.changes(PATCH)
        row = synthetic()
        a = m.measurement(row, "a", None, ref, True)
        b = m.measurement(row, "a", (b"", Counter()), ref, True)
        c = m.measurement(row, "a", (PATCH, ref), ref, True)
        for k in m.METRICS:
            self.assertIsNone(a[k])
            self.assertEqual(b[k], 0)
            self.assertEqual(c[k], 1)
        self.assertEqual(m.stats([a, b, c])["macro"]["f1"], .5)
        self.assertIsNone(m.stats([a])["macro"]["f1"])

    def test_malformed_hunk_and_forbidden_paths(self):
        for bad in (PATCH[:-1], PATCH.replace(b"+1,2", b"+1,9"), PATCH.replace(b"lib/", b"bad/"),
                    PATCH.replace(b"a.go", b"private.go"), PATCH.replace(b"a.go", b"../x.go"),
                    b"not a git patch\n", b"\xff", b"x" * (m.PATCH_LIMIT + 1)):
            with self.assertRaises(ValueError):
                m.validate(synthetic(), bad)


class Handoffs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.row = synthetic()
        self.folder = self.root / "handoff/first" / self.row["case_id"]
        self.folder.mkdir(parents=True)
        self.patch = self.folder / "candidate.patch"
        self.patch.write_bytes(PATCH)
        self.meta = self.folder / "submission.json"
        self.identity = dict(
            **{k: self.row[k] for k in m.BINDING}, method="first", patch_sha256=m.digest(PATCH),
            patch_bytes=len(PATCH), delivery="PATCH", independent_behavior="NOT_SCORED",
            changed_paths=["lib/a.go"],
        )
        self.meta.write_text(m.encode(self.identity))

    def test_public_layout_options(self):
        for root in (self.root, self.folder.parent.parent, self.folder.parent):
            self.assertEqual(m.handoff(self.row, "first", [root])[0], PATCH)
        self.assertIsNone(m.handoff(self.row, "second", [self.root]))

    def test_identity_and_duplicate_key(self):
        for k in self.identity:
            self.meta.write_text(m.encode({**self.identity, k: None}))
            with self.assertRaises(ValueError):
                m.handoff(self.row, "first", [self.root])
        self.meta.write_text('{"method":"first",' + m.encode(self.identity)[1:])
        with self.assertRaises(ValueError):
            m.handoff(self.row, "first", [self.root])

    def test_damaged_submission(self):
        self.patch.write_bytes(OTHER)
        with self.assertRaises(ValueError):
            m.handoff(self.row, "first", [self.root])
        self.patch.unlink()
        with self.assertRaises(ValueError):
            m.handoff(self.row, "first", [self.root])
        self.patch.symlink_to(self.meta)
        with self.assertRaises(ValueError):
            m.handoff(self.row, "first", [self.root])

    def test_multiple_sources(self):
        (self.root / "first" / self.row["case_id"]).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            m.handoff(self.row, "first", [self.root])

    def test_partial_output_and_existing_out(self):
        rows = [self.row, dict(self.row, case_id="SYNTHETIC-62", position=62)]
        refs = {r["case_id"]: m.exact.changes(PATCH) for r in rows}
        args = argparse.Namespace(handoff=[self.root / "handoff"], method="first",
                                  case=None, batch=2, track=None, out=self.root / "reports")
        summary = m.score(args, rows, refs, "test")
        self.assertEqual(summary["aggregate"]["computed"], 1)
        self.assertEqual(summary["aggregate"]["missing"], 1)
        with (args.out / "results.csv").open(newline="") as f:
            records = list(csv.DictReader(f))
        self.assertEqual(records[1]["f1"], "")
        self.assertEqual(records[0]["lemod_f1"], "1.0")
        with self.assertRaisesRegex(ValueError, "new directory"):
            m.score(args, rows, refs, "test")
        args.out = self.folder / "reports"
        with self.assertRaisesRegex(ValueError, "outside"):
            m.score(args, rows, refs, "test")

    def test_raw_mode_does_not_attest_identity(self):
        refs = {self.row["case_id"]: m.exact.changes(PATCH)}
        args = argparse.Namespace(handoff=None, method=None, case=["61"], patch=self.patch,
                                  batch=None, track=None, out=self.root / "reports")
        m.score(args, [self.row], refs, "test")
        self.assertEqual(m.parse((args.out / "results.json").read_bytes())[0]["binding"], "RAW_UNBOUND")


class Distribution(unittest.TestCase):
    def test_published_index(self):
        blob = (m.HERE / "index.json").read_bytes()
        self.assertEqual(m.digest(blob), m.INDEX_SHA256)
        rows = m.catalog(blob)
        self.assertEqual(Counter(r["primary_class"] for r in rows), {"R3": 30, "R4": 30, "R5": 30})
        self.assertEqual(len({r["reference_sha256"] for r in rows}), 90)
        with (m.HERE / "GT_CASES.csv").open(newline="") as stream:
            records = list(csv.DictReader(stream))
        for row, record in zip(rows, records, strict=True):
            self.assertEqual({k: str(row[k]) if row[k] is not None else "" for k in record}, record)

    def test_catalog_rejects_duplicates_and_cross_version(self):
        blob = (m.HERE / "index.json").read_bytes()
        for key, bad in (("reference", "../reference.patch"), ("primary_class", "R5"),
                         ("case_id", "R3-KUSTOMIZE-5940"), ("batch", 3)):
            index = m.parse(blob)
            index["cases"][0][key] = bad
            with self.assertRaises(ValueError):
                m.catalog(m.encode(index).encode())

    def test_reproducible_package(self):
        tiny = {"references/R3/X/reference.patch": PATCH, "README.md": b"example\n"}
        archive = pack.build(tiny)
        self.assertEqual(archive, pack.build(dict(reversed(tiny.items()))))
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            self.assertEqual(tf.getnames(), [f"{pack.ROOT}/{key}" for key in sorted(tiny)])

    def test_parser_matches_frozen_implementation(self):
        original = m.HERE.parents[1] / "system/release/patch_line_prf.py"
        self.assertEqual(original.read_bytes(), Path(m.exact.__file__).read_bytes())
        self.assertEqual(m.digest(original.read_bytes()),
                         "97134b65119a8d7ebcb65c639995c01d7d7d33802941ad0b2a1a223b6bfb1f49")
