"""Draft validation and lossless routing for the Dapr directory score receipt."""

from hashlib import sha256
import json
from pathlib import Path
import re


CASE = "RW-DAPR-10220"
SCHEMA = "contractedge.dapr_native_routing_proposal.v1"
DIGEST = re.compile("[0-9a-f]{64}")
STATUS = {"PASS", "SEMANTIC_FAIL", "BUILD_FAIL", "INVALID_PATCH", "INFRA_ERROR"}
PHASES = {"build", "observe"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    check = sha256()
    require(not path.is_symlink() and path.is_file(), "Dapr receipt references a non-regular result")
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            check.update(block)
    return check.hexdigest()


def read_json(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size < 4 * 1024**2,
            "Dapr receipt is not a bounded regular JSON file")
    obj = json.loads(path.read_bytes())
    require(isinstance(obj, dict), "Expected an object")
    return obj


def result_contract():
    """Metadata for the existing generic native-release result interpreter."""
    return {
        "schema_version": SCHEMA,
        "bindings": {"case_id": "case", "source_sha256": "broken",
                     "adapter_sha256": "adapter", "patch_sha256": "patch"},
        "statuses": {status: {"exit_codes": [0 if status == "PASS" else 1],
                              "reason_codes": [f"DAPR_{status}"]}
                     for status in sorted(STATUS)},
    }


def validate_phases(root, native):
    exits = {}
    for phase in sorted(PHASES & native.keys()):
        evidence = native[phase]
        require(isinstance(evidence, dict) and type(evidence.get("exit")) is int,
                "Malformed Dapr phase receipt")
        exits[phase] = evidence["exit"]
        for channel in ("stdout", "stderr"):
            require(digest(root / f"{phase}.{channel}") == evidence.get(f"{channel}_sha256"),
                    "Dapr phase log digest differs from native receipt")
    if "observe" in exits:
        require(exits.get("build") == 0, "Dapr observe phase bypassed candidate build")
        require(digest(root / "daprd") == native.get("binary_sha256"), "Dapr observed a different binary")
    return exits


def route(result, binding_path, closure_path, *, expected_binding, expected_patch, expected_broken,
          recorded_native_exit):
    """Validate exact identities and artifact hashes. No native scorer is invoked."""
    source = result / "score.json"
    native = read_json(source)
    binding = read_json(binding_path)
    closure = read_json(closure_path)
    require(all(isinstance(x, str) and DIGEST.fullmatch(x)
                for x in (expected_binding, expected_patch, expected_broken)), "Malformed expected identity")
    require(digest(binding_path) == native.get("binding_sha256") == expected_binding
            and native.get("patch_sha256") == expected_patch,
            "Dapr native input binding differs")
    require(binding.get("case_id") == native.get("case_id") == CASE
            and binding["inputs"]["source"]["sha256"] == expected_broken,
            "Dapr result belongs to another case or source")
    adapter = binding["inputs"]["approved_adapter"]["sha256"]
    require(native.get("adapter_sha256") == adapter and DIGEST.fullmatch(adapter),
            "Dapr result references another adapter")
    status = native.get("status")
    require(status in STATUS and type(recorded_native_exit) is int
            and recorded_native_exit == (0 if status == "PASS" else 1),
            "Dapr native exit and status disagree")
    require(not closure.get("native_timeout") and not closure.get("error"),
            "Dapr supervisor reported an incomplete native invocation")
    records = closure.get("records")
    require(isinstance(records, list), "Dapr closure records missing")
    closed = set()
    for record in records:
        stage = record.get("stage")
        require(stage in PHASES and stage not in closed and
                record.get("closed", record.get("runtime_closed")) is True and
                record.get("forced") is False and
                DIGEST.fullmatch(record.get("owner_record_sha256", record.get("ownership_sha256", ""))),
                "Dapr runtime closure does not confirm the declared phase")
        closed.add(stage)
    exits = validate_phases(result, native)
    require(set(exits) <= closed and not (closed == {"observe"}), "Dapr phase records lack proven closure")
    if status in {"PASS", "SEMANTIC_FAIL"}:
        require(exits == {"build": 0, "observe": 0} and closed == PHASES,
                "Dapr semantic outcome is missing successful build, observation or closure")
    if status == "BUILD_FAIL":
        require(set(exits) == {"build"} and exits["build"] not in {0, 125, 126, 127}
                and closed == {"build"}, "Dapr build failure could be a Docker runtime launch error")
    if status == "INVALID_PATCH":
        require(not exits and not closed, "Dapr patch validation unexpectedly executed a container")
    return {"schema_version": SCHEMA, "case_id": CASE, "source_sha256": expected_broken,
            "adapter_sha256": adapter, "patch_sha256": expected_patch, "status": status,
            "reason_code": f"DAPR_{status}", "native_score_sha256": digest(source),
            "native_binding_sha256": expected_binding, "native_closure_sha256": digest(closure_path)}
