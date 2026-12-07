"""Freeze the locator comparison with the same one-shot bridge in both roles."""
from copy import deepcopy

import pytest

from contractedge.graph_repair.harness import post_edit_public_pair as pair


LOCATOR_MARKER = "post-edit-public-locator-pair-v1"
LOCATOR_FIELD = "public_dependency_locator"
LOCATOR_VERSION = "public-dependency-locator-v1"


def profile(role, marker=LOCATOR_MARKER):
    item = {
        pair.MARKER: marker, pair.OPTION: pair.POLICY,
        "case": {"id": "RW-PROMETHEUS-17807"},
        "fusion_pair": {"arm": role},
        "public_execution_feedback": "public-execution-receipt-v1",
        "shared_public": {"kind": "published-bridge"},
        "research": {"m4": {"kind": "unregistered"}, "m1": {"file": f"{role}.json"}},
        "research_fusion": {"resources": {"file": f"{role}.resources.json"}},
    }
    if marker == LOCATOR_MARKER and role == "TREATMENT":
        item[LOCATOR_FIELD] = LOCATOR_VERSION
    if marker == pair.POLICY and role == "CONTROL":
        del item[pair.OPTION]
    return item


def test_only_locator_varies_between_the_roles():
    control, treatment = profile("CONTROL"), profile("TREATMENT")
    pair.verify_profile(control, "CONTROL")
    pair.verify_profile(treatment, "TREATMENT")
    left, right = (pair.same_method(item) for item in (control, treatment))
    assert left == right
    assert left[pair.OPTION] == pair.POLICY


@pytest.mark.parametrize("role,field,value", [
    ("CONTROL", LOCATOR_FIELD, LOCATOR_VERSION),
    ("TREATMENT", LOCATOR_FIELD, "unknown"),
    ("CONTROL", pair.OPTION, "unknown"),
    ("TREATMENT", pair.OPTION, None),
])
def test_wrong_intervention_refused(role, field, value):
    row = profile(role)
    row[field] = value
    with pytest.raises(ValueError):
        pair.verify_profile(row, role)


def test_legacy_remains_one_treatment_auto_and_refuses_locator():
    for role in ("CONTROL", "TREATMENT"):
        row = profile(role, pair.POLICY)
        pair.verify_profile(row, role)
        changed = deepcopy(row)
        changed[LOCATOR_FIELD] = LOCATOR_VERSION
        with pytest.raises(ValueError):
            pair.verify_profile(changed, role)


@pytest.mark.parametrize("locator", [False, True])
def test_ordered_research_opt_in_supports_auto_with_or_without_locator(locator):
    row = profile("RESEARCH", pair.RESEARCH_OPT_IN)
    if locator:
        row[pair.LOCATOR_FIELD] = pair.LOCATOR_VERSION
    pair.verify_profile(row, "RESEARCH", marker=pair.RESEARCH_OPT_IN)
    for option in (dict(case={"id": "unqualified"}), dict(shared_public={"kind": "published-build"}),
                   {pair.OPTION: None}, {pair.LOCATOR_FIELD: "unregistered"}):
        with pytest.raises(ValueError):
            pair.verify_profile({**row, **option}, "RESEARCH")
    with pytest.raises(ValueError):
        pair.verify_profile({**row, "fusion_pair": {"arm": "BASELINE"}}, "BASELINE")


def test_research_opt_in_needs_its_own_exact_ordered_freeze(tmp_path):
    import json
    from contractedge.dataset.benchmark import file_sha

    record = profile("RESEARCH", pair.RESEARCH_OPT_IN)
    unit = {"number": 1, "root": str(tmp_path)}
    record["round_unit"] = unit
    profile_path, out, freeze = (tmp_path / n for n in ("profile.json", "live", "freeze.json"))
    label = "RW-PROMETHEUS-17807.RESEARCH"
    slot = {"arm": "RESEARCH", pair.MARKER: pair.RESEARCH_OPT_IN,
            "profile": str(profile_path), "live_out": str(out)}

    def auth():
        digest = file_sha(freeze)
        return {"files": {str(freeze): digest}, "comparison_freeze_sha256": digest}

    plan = {"mode": "pairs", "round_unit": unit, "slots": {label: {"slot": slot}}}
    freeze.write_text(json.dumps(plan))
    pair.verify_paid_freeze(record, profile_path, out, freeze, auth())
    for changed in ({**plan, "mode": pair.MODE}, {**plan, "round_unit": None},
                    {**plan, "slots": {label: {"slot": {**slot, "live_out": str(tmp_path / "other")}}}}):
        freeze.write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="lacks its frozen"):
            pair.verify_paid_freeze(record, profile_path, out, freeze, auth())
