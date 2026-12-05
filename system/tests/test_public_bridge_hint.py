"""Public bridge guidance is additive to one selected observation only."""
import json
from types import SimpleNamespace

import pytest
from minisweagent.agents.default import DefaultAgent

from contractedge.graph_repair.harness import common_checks, common_entry

FLAG='post_edit_public_bridge_hint'
PROFILE={
    FLAG:'public-bridge-post-edit-v1',
    'research_fusion':{},
    'research':{'m4':{'kind':'unregistered'}},
    'shared_public':{'kind':'published-bridge'},
}


def render(profile, observation):
    stub=SimpleNamespace(get_template_vars=lambda:{})
    return DefaultAgent(stub,stub).render_template(
        common_checks.candidate_observation_template(profile),
        output={'system_observation':json.dumps(observation)} if observation is not None else {})


def test_research_bridge_abstention_has_optional_guidance():
    abstained={'status':'ABSTAINED','reason':'NO_REGISTERED_PUBLIC_SCENARIO',
               'source_sha256':'a'*64,'m5_execution':'NOT_RUN','m6_coverage':'UNKNOWN'}
    control=render({},abstained)
    treated=render(PROFILE,abstained)
    assert control.strip()==f'<public_candidate_check>\n{json.dumps(abstained)}\n</public_candidate_check>'
    assert treated.startswith(control)
    assert 'standalone `ce-public`' in treated
    for observation in (None,{'status':'EXECUTION_FAILED'}, {'status':'EXECUTION_PASS'},
                        {'status':'ABSTAINED','reason':'OTHER','public_build':{'status':'EXECUTION_PASS'}}):
        assert render(PROFILE,observation)==render({},observation)


@pytest.mark.parametrize('changes', [
    {FLAG:True},
    {'research_fusion':None},
    {'shared_public':{'kind':'published-build'}},
    {'research':{'m4':{'kind':'offline-krusty'}}},
])
def test_option_fails_closed_outside_unregistered_fusion_bridge(changes):
    with pytest.raises(ValueError,match='public bridge guidance'):
        common_entry.validate_public_bridge_hint({**PROFILE,**changes})
