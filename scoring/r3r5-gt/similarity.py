"""Compare finalized R3–R5 submissions against the released references offline."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import statistics
import sys

if sys.version_info < (3, 10):
    raise SystemExit("Python 3.10+ required")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import patch_line_prf as exact
from scorer.model import Adapter
from scorer.patches import validate_submission

HERE = Path(__file__).resolve().parent
RELEASE = "r3r5-gt-20261216"
INDEX_SHA256 = "8dae73fb89a7998fb32bc971dd431aa05d28cf18a1832e675b72d2de3bcd5691"
SCORE = "r3r5-score-20261215"
SCORE_MANIFEST = "a6dff3d496418444f5dd80062a3ec6e81603d1dee079efdd0877982610019872"
LEMOD = "92fe5587af3e4eed05df25cf366056da660a5044"
PATCH_LIMIT = 4 * 1024**2
BINDING = (
    "dataset_tag", "dataset_sha256", "position", "case_id", "batch", "seed",
    "source_sha256", "task_manifest_sha256", "base_commit", "git_tree",
)
METRICS = ("precision", "recall", "f1", "lemod_precision", "lemod_recall", "lemod_f1")
SHIPPED = (
    "similarity.py", "patch_line_prf.py", "scorer/__init__.py", "scorer/model.py",
    "scorer/patches.py", "index.json", "GT_CASES.csv", "README.md",
    "THIRD_PARTY_NOTICES.md", "VALIDATION_ZH.md",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(blob):
    return sha256(blob).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, ensure_ascii=False)


def parse(blob):
    def unique(items):
        result = {}
        for key, value in items:
            require(key not in result, f"Duplicate JSON key {key}")
            result[key] = value
        return result
    return json.loads(blob.decode("utf-8"), object_pairs_hook=unique)


def read_file(path, limit=PATCH_LIMIT):
    require(not path.is_symlink() and path.is_file(), f"Missing or unsafe file {path}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"Oversized file {path}")
    return data


def child(root, name):
    path = root
    for part in name.split("/"):
        require(part not in ("", ".", "..") and "\\" not in part, "Invalid relative path")
        path = path / part
        require(not path.is_symlink(), f"Refusing linked path {path}")
    return path


def validate(row, data):
    adapter = Adapter(row["case_id"], tuple(row["allowed_paths"]), tuple(row["forbidden_paths"]))
    patch = validate_submission(data, adapter)
    # Also check hunk syntax, lengths and the actual paths used to count lines.
    lines = exact.changes(data)
    require({k[0].decode("utf-8") for k in lines} == set(patch.changed_paths),
            "Git headers and changed line paths disagree")
    return patch, lines


def lemod_text(counts):
    """Project only the changed hunk text as in the frozen get_linePRF call."""
    return {re.sub(r"\s+", "", text) for _, _, raw in counts
            if (text := raw.decode("utf-8")).strip()}


def compare(candidate, reference):
    predicted, expected = lemod_text(candidate), lemod_text(reference)
    hits = len(predicted & expected)
    p = hits / len(predicted) if predicted else 0.0
    r = hits / len(expected) if expected else 0.0
    return dict(
        **exact.prf(candidate, reference),
        lemod_candidate_lines=len(predicted), lemod_reference_lines=len(expected),
        lemod_matched_lines=hits, lemod_precision=p, lemod_recall=r,
        lemod_f1=2 * (p * r) / (p + r) if p + r else 0.0,
    )


def catalog(blob):
    index = parse(blob)
    require(index["schema"] == "contractedge.gt.lines.v1" and index["release"] == RELEASE,
            "Unsupported reference version")
    require(index["score_release"] == SCORE and index["score_manifest_sha256"] == SCORE_MANIFEST,
            "Wrong scoring release")
    rows = index["cases"]
    require([row["position"] for row in rows] == list(range(61, 151)),
            "Expected all 90 positions in published order")
    require(len({r["case_id"] for r in rows}) == 90, "Duplicate case identity")
    for row in rows:
        key = row["case_id"]
        pos = row["position"]
        track = "R" + str(3 + (pos - 61) // 30)
        require(re.fullmatch("[A-Za-z0-9-]+", key) and row["primary_class"] == track
                and row["batch"] == (2 if pos <= 100 else 3)
                and row["reference"] == f"references/{track}/{key}/reference.patch",
                f"Invalid reference binding at {pos}")
    return rows


def verify(root=HERE):
    index = read_file(root / "index.json")
    require(digest(index) == INDEX_SHA256, "Wrong GT index for this tool version")
    rows = catalog(index)
    paths = set(SHIPPED) | {row["reference"] for row in rows}
    if not (root / "SHA256SUMS").is_file():
        raise ValueError("Download the GT release tar.gz; the source checkout contains no references")
    expected = {}
    for line in read_file(root / "SHA256SUMS").decode("ascii").splitlines():
        value, path = line.split("  ", 1)
        require(path in paths and path not in expected, "Unexpected or duplicate digest entry")
        expected[path] = value
    require(expected.keys() == paths, "Incomplete checksum list")
    for name in SHIPPED:
        data = index if name == "index.json" else read_file(child(root, name))
        require(digest(data) == expected[name], f"Checksum mismatch for {name}")
    found = {p.relative_to(root).as_posix() for p in child(root, "references").rglob("*")
             if p.is_symlink() or not p.is_dir()}
    require(found == paths - set(SHIPPED), "Missing or unexpected reference files")
    references = {}
    for row in rows:
        key, name = row["case_id"], row["reference"]
        data = read_file(child(root, name))
        require(len(data) == row["reference_bytes"] and digest(data) ==
                expected[name] == row["reference_sha256"], f"Reference mismatch for {key}")
        patch, ref = validate(row, data)
        require(len(patch.changed_paths) == row["changed_files"] and
                sum(n for (_, d, _), n in ref.items() if d == b"+") == row["added_lines"] and
                sum(n for (_, d, _), n in ref.items() if d == b"-") == row["deleted_lines"],
                f"Reference counts mismatch for {key}")
        same, empty = compare(ref, ref), compare(Counter(), ref)
        require(all(same[k] == 1 and empty[k] == 0 for k in METRICS), f"Invalid GT for {key}")
        references[key] = ref
    return rows, references, digest(index)


def check_score_package(folder, rows):
    """Verify identities against a local, unmodified standalone scorer manifest."""
    blob = read_file(folder / "manifest.json", 8 * 1024**2)
    require(digest(blob) == SCORE_MANIFEST, "Wrong r3r5-score manifest")
    original = parse(blob)
    require(original["release"] == SCORE, "Wrong scoring tag")
    keys = (*BINDING, "primary_class", "case_version", "allowed_paths", "forbidden_paths")
    for row, other in zip(rows, original["cases"], strict=True):
        require(all(row[k] == other[k] for k in keys)
                and row["packaged_adapter_sha256"] == other["adapter_sha256"]
                and row["score_release"] == other["release"], f"Case mismatch at {row['position']}")


def handoff(row, method, roots):
    key = row["case_id"]
    matches = set()
    for root in roots:
        prefixes = [f"handoff/{method}/", f"{method}/"]
        if root.name == method:
            prefixes.append("")
        for prefix in prefixes:
            path = child(root, prefix + key)
            if path.exists():
                matches.add(path)
    if not matches:
        return None
    require(len(matches) == 1, "Ambiguous handoff")
    folder = matches.pop()
    require(folder.is_dir() and {p.name for p in folder.iterdir()} ==
            {"candidate.patch", "submission.json"}, "Unexpected handoff contents")
    data = read_file(folder / "candidate.patch")
    identity = parse(read_file(folder / "submission.json", 1024**2))
    patch, changes = validate(row, data)
    expected = dict(
        **{k: row[k] for k in BINDING}, method=method, patch_sha256=digest(data),
        patch_bytes=len(data), changed_paths=list(patch.changed_paths),
        delivery="PATCH" if data else "EMPTY", independent_behavior="NOT_SCORED",
    )
    require(encode(identity) == encode(expected), "Wrong handoff identity or changed patch")
    return data, changes


def measurement(row, method, candidate, reference, bound):
    base = {k: row[k] for k in
            ("position", "case_id", "primary_class", "batch", "case_version",
             "source_sha256", "task_manifest_sha256", "reference_sha256")}
    if candidate is None:
        blank = {name: None for name in compare(Counter(), reference)}
        return dict(**base, method=method, binding=None, delivery="MISSING",
                    patch_sha256=None, patch_bytes=None, status="NOT_SUBMITTED", **blank)
    raw, counts = candidate
    return dict(**base, method=method, binding="HANDOFF" if bound else "RAW_UNBOUND",
                delivery="PATCH" if raw else "EMPTY", patch_sha256=digest(raw),
                patch_bytes=len(raw), status="COMPUTED", **compare(counts, reference))


def stats(records):
    scored = [x for x in records if x["status"] == "COMPUTED"]
    return dict(planned=len(records), computed=len(scored), missing=len(records) - len(scored),
                empty=sum(x["delivery"] == "EMPTY" for x in scored),
                macro={k: statistics.fmean(x[k] for x in scored) if scored else None
                       for k in METRICS})


def save(out, records, summary):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(records[0]))
    writer.writeheader()
    writer.writerows(records)
    out.mkdir(parents=True, exist_ok=False)
    (out / "results.csv").write_bytes(buf.getvalue().encode("utf-8"))
    for name, value in [("results", records), ("summary", summary)]:
        (out / f"{name}.json").write_text(
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def score(args, rows, refs, index_hash):
    if args.case:
        requested = set(args.case)
        known = {key for r in rows for key in (r["case_id"], str(r["position"]))}
        require(requested <= known, "Unknown case ID or position outside 61–150")
        rows = [r for r in rows if requested.intersection((r["case_id"], str(r["position"])))]
        require(len(rows) == len(args.case), "Duplicate case requested")
    elif args.track:
        rows = [r for r in rows if args.track == r["primary_class"]]
    elif args.batch:
        rows = [r for r in rows if args.batch == r["batch"]]
    require(rows, "No matching R3–R5 case")
    bound = args.handoff is not None
    method = args.method or ("single" if not bound else "")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", method), "Specify a valid --method")
    require(bound or (args.case and len(rows) == 1), "A raw --patch needs one --case")
    roots = []
    for root in args.handoff or []:
        require(root.is_dir() and not root.is_symlink(), f"Invalid handoff root {root}")
        roots.append(root.resolve(strict=True))
    require(not args.out.exists() and not args.out.is_symlink(), "Output must be a new directory")
    target = args.out.resolve()
    for root in [*roots, HERE / "references", HERE / "scorer"]:
        require(not target.is_relative_to(root), "Use a new output directory outside input folders")
    records = []
    for row in rows:
        key = row["case_id"]
        try:
            if bound:
                pair = handoff(row, method, roots)
            else:
                blob = read_file(args.patch)
                pair = blob, validate(row, blob)[1]
        except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
            raise ValueError(f"{key}: {exc}") from exc
        records.append(measurement(row, method, pair, refs[key], bound))
    require(any(x["status"] == "COMPUTED" for x in records), "No matching submissions")
    summary = dict(
        release=RELEASE, index_sha256=index_hash, score_release=SCORE,
        method=method, metric=exact.METRIC, lemod_upstream=LEMOD,
        aggregate=stats(records),
        by_track={t: stats([x for x in records if x["primary_class"] == t])
                  for t in sorted({r["primary_class"] for r in rows})},
    )
    save(args.out, records, summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("verify", help="Check the archive, references and metrics")
    check.add_argument("--score-dir", type=Path, help="Optional unpacked r3r5-score-20261215 directory")
    cmd = commands.add_parser("score", help="Measure a raw Git patch or ce100/ce3 submissions")
    sel = cmd.add_mutually_exclusive_group(required=True)
    sel.add_argument("--all", action="store_true", help="Original positions 61 to 150")
    sel.add_argument("--case", action="append", help="Case ID or original position, repeat for handoffs")
    sel.add_argument("--batch", type=int, choices=[2, 3])
    sel.add_argument("--track", choices=["R3", "R4", "R5"])
    src = cmd.add_mutually_exclusive_group(required=True)
    src.add_argument("--handoff", type=Path, action="append", help="Repeat for distinct batches")
    src.add_argument("--patch", type=Path, help="Raw Git unified diff for a single --case")
    cmd.add_argument("--method", help="Required for handoff, e.g. swe-agent or openhands-codeact")
    cmd.add_argument("--out", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    try:
        rows, refs, index_hash = verify()
        if args.command == "score":
            result = score(args, rows, refs, index_hash)
        else:
            if args.score_dir:
                check_score_package(args.score_dir, rows)
            result = dict(release=RELEASE, index_sha256=index_hash, verified=len(rows),
                          score_manifest_checked=bool(args.score_dir),
                          by_track=dict(Counter(row["primary_class"] for row in rows)))
        print(encode(result))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
