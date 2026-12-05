"""The hint experiment holds both complete research arms to one release contract."""
import copy

import pytest

from contractedge.graph_repair.harness import common_entry
from live import render_configs


def research_profile():
    return {
        'case': {'id': 'public-example'},
        'research_fusion': {},
        'research': {'editing': 'literal-c', 'm4': {'kind': 'unregistered'}},
        'shared_public': {'kind': 'published-bridge'},
        'pricing': {'usage_kind': 'PROVIDER_REPORTED'},
        'verification_hint_pair': 'public-bridge-post-edit-v1',
        'fusion_pair': {'arm': 'CONTROL'},
    }


def test_formal_hint_requires_its_frozen_treatment():
    p = research_profile()
    p['post_edit_public_bridge_hint'] = 'public-bridge-post-edit-v1'
    with pytest.raises(ValueError, match='frozen.*arm'):
        common_entry.validate_public_bridge_hint(p)
    p['fusion_pair']['arm'] = 'TREATMENT'
    common_entry.validate_public_bridge_hint(p)
    del p['verification_hint_pair']
    with pytest.raises(ValueError, match='frozen.*arm'):
        common_entry.validate_public_bridge_hint(p)


def test_formal_control_is_a_supported_release_route(tmp_path):
    with pytest.raises(ValueError, match='distinct.*bridge'):
        render_configs(tmp_path, tmp_path, 'public-example', 'CONTROL', 'slot', '1',
                       verification_hint_pair=True, bridge_basis_policy='verified-public-ranges-v1')


def test_authorization_binds_comparison_profile_output_and_digest(tmp_path):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.graph_repair.harness import public_hint_pair

    profile = research_profile()
    profile['round_unit'] = {'root': str(tmp_path), 'number': 1}
    profile_path = tmp_path/'control.json'
    out = tmp_path/'control-live'
    frozen = tmp_path/'freeze.json'
    slot = {'arm': 'CONTROL', 'profile': str(profile_path), 'live_out': str(out),
            'verification_hint_pair': 'public-bridge-post-edit-v1'}
    import json
    frozen.write_text(json.dumps({
        'mode': 'public-bridge-hint-pair', 'round_unit': profile['round_unit'],
        'verification_hint_pair': 'public-bridge-post-edit-v1',
        'slots': {'public-example.CONTROL': {'slot': slot}},
    }))
    exact = file_sha(frozen)
    approval = {'comparison_freeze_sha256': exact, 'files': {str(frozen): exact}}
    public_hint_pair.verify_paid_freeze(profile, profile_path, out, frozen, approval)
    with pytest.raises(ValueError, match='frozen.*output'):
        public_hint_pair.verify_paid_freeze(profile, profile_path, tmp_path/'treatment-live', frozen, approval)
    frozen.write_text(frozen.read_text()+'\n')
    with pytest.raises(ValueError, match='frozen.*output'):
        public_hint_pair.verify_paid_freeze(profile, profile_path, out, frozen, approval)


@pytest.mark.parametrize('field,value', [
    ('case_binding', {'source_sha256': 'foreign-source'}),
    ('score_binding', 'foreign-approval.json'),
    ('score_assets', {'adapter_sha256': 'foreign-adapter'}),
    ('phases', {'different_resources': True}),
    ('shared_public', {'kind': 'published-build'}),
    ('bridge_pair', 'registered-public-bridge-v1'),
])
def test_pair_refuses_mixed_public_and_score_bindings(field, value):
    from contractedge.graph_repair.harness import public_hint_pair

    common = {'id': 'public-example', 'case_binding': {'source_sha256': 'example-source'},
              'shared_public': {'kind': 'published-bridge'}, 'score_binding': 'score.json',
              'score_assets': {'adapter_sha256': 'example-adapter'}, 'phases': {'same_resources': True},
              'verification_hint_pair': 'public-bridge-post-edit-v1'}
    slots = [
        {**common, 'arm': 'CONTROL', 'profile': 'control.json', 'live_out': 'live-c', 'score_out': 'score-c'},
        {**common, 'arm': 'TREATMENT', 'profile': 'treat.json', 'live_out': 'live-t', 'score_out': 'score-t'},
    ]
    public_hint_pair.verify_slots(slots)
    with pytest.raises(ValueError, match='one published bridge'):
        public_hint_pair.verify_slots([slots[0], {**slots[1], field: value}])


def test_changed_candidate_projects_reminder_only_on_the_next_wire(tmp_path):
    import json
    from types import SimpleNamespace
    from minisweagent.agents.default import DefaultAgent
    from live import capture
    from contractedge.graph_repair.harness import common_checks, common_paid, research_fusion
    from contractedge.model.provider import ModelRequest

    candidate = tmp_path/'source'
    candidate.mkdir()
    (candidate/'example.txt').write_text('initial\n')
    result = tmp_path/'live'
    result.mkdir()
    ctl = research_profile()
    trt = copy.deepcopy(ctl)
    trt['fusion_pair']['arm'] = 'TREATMENT'
    trt['post_edit_public_bridge_hint'] = 'public-bridge-post-edit-v1'
    for profile in (ctl, trt):
        common_entry.validate_public_bridge_hint(profile)
        profile['model'] = common_paid.MODEL
        profile['request_capacity'] = common_paid.RESEARCH_CAPACITY
        profile['pricing'].update(common_paid.RATES, limit_cny='7.20')
    checker = research_fusion.FusedChecks(tmp_path/'profile.json', ctl['research'], {},
                                         candidate, None, None, result)
    assert checker.calibrate(100)
    assert checker.observe(1, 100) == (None, True)
    (candidate/'example.txt').write_text('new candidate\n')
    observed, closed = checker.observe(2, 100)
    assert closed
    request_adapter = SimpleNamespace(get_template_vars=lambda: {})
    agent = DefaultAgent(request_adapter, request_adapter)

    def prepared(profile, note):
        text = agent.render_template(common_checks.candidate_observation_template(profile),
                                     output={'system_observation': note} if note else {})
        request = ModelRequest(common_paid.MODEL['id'], 'common-live-v1',
                               ({'role': 'user', 'content': text},), common_paid.MODEL['max_output_tokens'],
                               common_paid.MODEL['temperature'], thinking=common_paid.MODEL['thinking'])
        return capture(profile, request)

    before, base_quote = prepared(ctl, observed)
    after, quote = prepared(trt, observed)
    assert 'standalone `ce-public`' not in json.loads(before)['messages'][-1]['content']
    assert 'standalone `ce-public`' in json.loads(after)['messages'][-1]['content']
    assert quote['bytes'] > base_quote['bytes']
    assert quote['reservation_micro_cny'] > base_quote['reservation_micro_cny']
    assert checker.observe(3, 100) == (None, True)
    assert prepared(ctl, None) == prepared(trt, None)
