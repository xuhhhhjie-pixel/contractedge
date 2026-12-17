"""Prospective pair contracts include tool environment and the actual outer score time."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

SYSTEM = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SYSTEM / "release"), str(SYSTEM / "scripts")]

import bind_score_assets as binder
import compare_contracts as contracts
import live
from supplemental_score_launch import DEFAULT_SCORE_TIMEOUT_SECONDS

IMAGE = "sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d"


@pytest.mark.parametrize("role, single, use_policy", [
    ("BASELINE", False, True), ("RESEARCH", False, True),
    ("BASELINE", True, False), ("CONTROL", False, False), ("TREATMENT", False, False),
])
def test_same_registered_shell_for_ordinary_arms(role, single, use_policy):
    p = {"method_image": IMAGE, "tools": {"shell_seconds": 120}}
    original = deepcopy(p)
    live.configure_ordinary_shell(p, role, single=single)
    if use_policy:
        assert p["tools"].pop("shell_environment") == "pinned-go-tools-v1"
    assert p == original


@pytest.mark.parametrize("v", ("v2", "v3"))
@pytest.mark.parametrize("inner", (900, 1200, 1500, 1800))
def test_outer_must_not_preempt_even_one_artifact_phase(v, inner):
    adapter = {"schema_version": "contractedge.candidate_artifact_adapter." + v, "timeout_seconds": inner}
    with pytest.raises(ValueError, match="outer score"):
        binder.validate_artifact_score_limit(adapter, None)
    with pytest.raises(ValueError, match="outer score"):
        binder.validate_artifact_score_limit(adapter, inner)
    binder.validate_artifact_score_limit(adapter, 3600)
    binder.validate_artifact_score_limit({**adapter, "timeout_seconds": 600}, None)


def test_native_timeout_has_its_own_validator():
    binder.validate_artifact_score_limit(
        {"schema_version": "contractedge.native_release_score_route.v1", "timeout_seconds": 3600}, 3600)
    with pytest.raises(ValueError, match="outer score"):
        binder.validate_artifact_score_limit(
            {"schema_version": "contractedge.candidate_artifact_adapter.v2", "timeout_seconds": True}, 3600)


def test_pair_identity_checks_the_outer_budget_and_shell(tmp_path):
    score = next(iter(contracts.read(contracts.HERE / "cases.json").values()))
    lock = score["score_admin_lock"]
    lock.pop("scorer_timeout_seconds", None)
    p = {k: {} for k in ["model", "request_capacity", "pricing", "budget", "tools"]}
    p.update(case={"case_version": "v1"}, tools_sha256="0"*64, method_image=IMAGE)
    source = tmp_path / "fixture.json"
    source.write_text(json.dumps(p))
    assets = dict(adapter_sha256=score["score_identity"]["adapter_sha256"], images=score["score_images"],
                  result_contract=lock.get("result_contract"),
                  files={**lock["evaluation"], **lock["tools"]})
    slot = dict(arm="BASELINE", id="case-a", profile=str(source), shared_public={}, score_assets=assets)
    def export():
        return contracts.export({"dataset": "dataset", "slots": {"test": {"slot": slot}}},
                                "test", score, {"release": "test"}, "a"*64, "b"*64)
    old = export()
    assert old["common"]["score"]["outer_timeout_seconds"] == DEFAULT_SCORE_TIMEOUT_SECONDS
    assets["score_timeout_seconds"] = 3600
    with pytest.raises(ValueError, match="frozen contract"):
        export()
    lock["scorer_timeout_seconds"] = 3600
    new = export()
    assert new["pair_key_sha256"] != old["pair_key_sha256"]
    p["tools"]["shell_environment"] = "pinned-go-tools-v1"
    source.write_text(json.dumps(p))
    shell = export()
    assert shell["pair_key_sha256"] != new["pair_key_sha256"]
    slot["arm"] = "RESEARCH"
    assert shell["pair_key_sha256"] == export()["pair_key_sha256"]
