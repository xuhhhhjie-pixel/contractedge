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
