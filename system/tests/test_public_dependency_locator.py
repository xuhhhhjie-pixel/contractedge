"""Prove the opt-in dependency locator at the model wire boundary."""
import dataclasses
import json
from types import SimpleNamespace

from minisweagent.agents.default import AgentConfig, DefaultAgent
import pytest

import live
from contractedge.graph_repair.config import variant
from contractedge.graph_repair.harness import common_entry, common_paid, research_fusion
from contractedge.graph_repair.prompts.build import agent_config
from contractedge.model.provider import ModelRequest


LOCATOR = "public-dependency-locator-v1"
ROUTE = {"kind": "published-bridge"}
ENVIRONMENT = {"public_mounts": [
    {"archive": "deps/modules.tar.gz", "target": "/work/.contractedge-deps/modules"},
    {"target": "/work/.contractedge-deps/scratch", "writable": True},
]}
PROFILE = {"shared_public": ROUTE, "method_image": "fixture", "model": common_paid.MODEL,
           "request_capacity": common_paid.RESEARCH_CAPACITY, "pricing": {"limit_cny": "7.20"}}
OFFLINE_PLATFORM = json.dumps(dict(system="Linux", node="fixture", release="fixture", version="fixture",
                                   machine="x86_64", processor="fixture"))


def test_prepared_wire_describes_mounted_public_archive_only_when_opted_in(monkeypatch):
    monkeypatch.setattr(live.subprocess, "check_output", lambda *args, **kwargs: OFFLINE_PLATFORM)

    def capture(profile):
        request = live.first_request(profile, {}, "Fixture task.", ROUTE, None, ENVIRONMENT)
        return live.capture(profile, request)

    old_body, old_quote = capture(PROFILE)
    body, quote = capture({**PROFILE, "public_dependency_locator": LOCATOR})
    note = common_entry.public_dependency_note(
        {**PROFILE, "public_dependency_locator": LOCATOR}, ENVIRONMENT)
    assert "/inputs/deps/modules.tar.gz" in note
    assert "/work/" not in note
    assert "tar -tf" in note and "tar -xOf" in note
    assert "M2 reads repository files. Use read-only Bash" in note
    decoded = json.loads(body)
    decoded["messages"][1]["content"] = decoded["messages"][1]["content"].replace(note, "", 1)
    assert json.loads(old_body) == decoded
    assert b"/inputs/deps/modules.tar.gz" not in old_body
    assert quote["bytes"] == len(body) > old_quote["bytes"]
    assert quote["input_bound"] > old_quote["input_bound"]


def test_research_live_prompt_uses_same_locator_and_caps():
    active = variant("live-equivalent")
    settings = agent_config(live.TEMPLATE.read_text(), active, formal_live=True)["agent"]
    settings = research_fusion.prompt_settings(
        settings, {"allowed_paths": [], "forbidden_paths": []}, active=active)
    stub = SimpleNamespace(get_template_vars=lambda: {})
    fields = {field.name for field in dataclasses.fields(AgentConfig)}
    agent = DefaultAgent(stub, stub, **{key: value for key, value in settings.items() if key in fields})
    profile = {**PROFILE, "public_dependency_locator": LOCATOR}
    note = common_entry.public_dependency_note(profile, ENVIRONMENT)
    fused = research_fusion.FusedChecks.__new__(research_fusion.FusedChecks)
    fused.runner, fused.handoff = None, {"clear_requirements": [], "pending_requirements": []}
    fused.abstention = lambda: {"status": "ABSTAINED", "reason": "NO_REGISTERED_PUBLIC_SCENARIO"}
    requirement = fused.task("Fixture task.\n\nFor the registered public bridge, issue standalone `ce-public`." + note)
    agent.extra_template_vars = {"task": requirement, **json.loads(OFFLINE_PLATFORM)}
    messages = tuple(
        {"role": role, "content": agent.render_template(settings[template])}
        for role, template in (("system", "system_template"), ("user", "instance_template"))
    )
    model = common_paid.MODEL
    request = ModelRequest(model["id"], "common-live-v1", messages, model["max_output_tokens"],
                           model["temperature"], thinking=model["thinking"])
    body, quote = live.capture(profile, request)
    user_message = json.loads(body)["messages"][1]["content"]
    assert "/inputs/deps/modules.tar.gz" in user_message
    assert "ce-public" in user_message
    assert "NO_REGISTERED_PUBLIC_SCENARIO" in user_message
    assert quote["bytes"] == len(body)


@pytest.mark.parametrize("name", ["../outside.tar.gz", "/host/path", "unsafe\ncommand"])
def test_path_locator_rejects_unusable_names(name):
    with pytest.raises(ValueError, match="archive"):
        common_entry.public_dependency_note({**PROFILE, "public_dependency_locator": LOCATOR},
                                            {"public_mounts": [{"archive": name}]})


def test_no_archives_or_no_opt_in_leave_prompt_unchanged():
    assert common_entry.public_dependency_note(PROFILE, ENVIRONMENT) == ""
    assert common_entry.public_dependency_note({**PROFILE, "public_dependency_locator": LOCATOR},
                                               {"public_mounts": [{"target": "/work/cache"}]}) == ""
