"""M2 abstention is byte-identical to the baseline (e9abe0e).

The expected digests were computed from the unmodified clean-baseline-20261126 (e9abe0e) before the M2 skeleton
was added: sha256 of `dumps(variant)` and of `json.dumps(agent_config(fixture, variant), sort_keys=True)`.
"""
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from contractedge.graph_repair import m2
from contractedge.graph_repair.config import VARIANTS, Variant, dumps
from contractedge.graph_repair.prompts.build import agent_config

FIXTURE = Path(__file__).with_name('livesweagent.fixture.yaml')

BASELINE_DUMPS = {
    'behavior': '1d171468c8312c793a46dc51cdce40311cb2e810a59039984c5551a1f1ce9947',
    'behavior-examples': '107fb2f249cf7a8ea97a1fccecde45d8ae1ad841916a4ad9b449a881f9f8f079',
    'behavior-requirements-only': 'cea98ac4ab6f5643b0090abc2c402aed4a0bc5de291db23964e92ea7bc4fa1ab',
    'full': '28109a4f9411a6edb77c82a8a64bfc8a61114ba5c25fe0469ddc48cf2050ead0',
    'live-equivalent': 'fa0b6350e13214a86939c1bc17dedeeeae22fd05a897b7e2818f0101242ff392',
    'no-closure': '3266dd5ac8fae7a7d567704756fdac48d8dd2e91a702d0afd6b0216105c23120',
    'no-probes': '68f59206a271e2f598147c1fdc76fd4e1d98f6b782a8585af5d2c35784083b79',
    'no-stop-rule': '54106f14d85d888598a08536fa8dbf4cd060dd46f7b73fb0ddc3df98b4f132e7',
    'submit-only': '81296cb1a3f235a876680ca00ad0c11344e84fea7b82ab8a9e1708740159a581',
}
BASELINE_AGENT_CONFIG = {
    'behavior': '56627ac7e10ef986d94c2606c259239f4a74c82cf7ac21282949a7f389619cc3',
    'behavior-examples': 'fb6143a1b1203fa4afa93a1b0b0b32103bbc170a4e6b92b5b0d14f89284e29b0',
    'behavior-requirements-only': 'dcfbe2276f7dea06608f6bc7b714ae5d6ce8bfd40a7aeac20db7280d3ade6a47',
    'full': '1548ef8379cf3c4f587720677fd449a96fd8fdec801c6b6913b03f38efce6a73',
    'live-equivalent': '08e6a213f7e114788ff680794f7fd13cf35e1bf5b2c70088b796614cae0f3d0a',
    'no-closure': 'f6da5c6c482d57262fa8b8d0abc12c345d63367ebdfdbbd89bcfed6115779e38',
    'no-probes': '079b26b81c0ce6f507aebdd1e8be8b132de03a508a885dc6926f27ecba7c010f',
    'no-stop-rule': '63398309c6212a88ea799119c5f6d477bd796563076c10cbcbcd53c49fde4748',
    'submit-only': '08e6a213f7e114788ff680794f7fd13cf35e1bf5b2c70088b796614cae0f3d0a',
}


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize('name', sorted(BASELINE_DUMPS))
def test_variant_identity_unchanged(name):
    assert set(VARIANTS) == set(BASELINE_DUMPS)
    assert not VARIANTS[name].m2_active
    assert _sha(dumps(VARIANTS[name])) == BASELINE_DUMPS[name]


@pytest.mark.parametrize('name', sorted(BASELINE_AGENT_CONFIG))
def test_model_visible_config_unchanged(name):
    cfg = agent_config(FIXTURE.read_text(encoding='utf-8'), VARIANTS[name])
    assert _sha(json.dumps(cfg, sort_keys=True, ensure_ascii=False)) == BASELINE_AGENT_CONFIG[name]


def test_abstaining_observation_is_the_same_object():
    v = VARIANTS['submit-only']
    text = 'line 1\nline 2\n'
    assert m2.augment_observation(v, text, ['note']) is text
    assert m2.prompt_section(v) == ''
    assert m2.dedupe_key(v, 'cat x', text) is None


def test_active_switches_append_only():
    v = replace(VARIANTS['submit-only'], name='m2', m2_retrieval=True, m2_summarizer='12B')
    assert v.m2_active and dumps(v) != dumps(VARIANTS['submit-only'])
    text = 'original output'
    out = m2.augment_observation(v, text, ['values.podSecurityContext -> templates/job.yaml:12'])
    assert out.startswith(text) and '[ce-m2]' in out
    cfg = agent_config(FIXTURE.read_text(encoding='utf-8'), v)
    assert '## Local retrieval notes' in cfg['agent']['instance_template']


def test_json_round_trip_and_validation():
    v = Variant('x', m2_checks=True)
    assert Variant.from_json(v.to_json()) == v
    assert 'm2_checks' in v.to_json() and 'm2_dedupe' not in v.to_json()
    with pytest.raises(ValueError):
        Variant('bad', m2_summarizer='12B')          # summarizer needs retrieval
    with pytest.raises(ValueError):
        Variant('bad', m2_retrieval=True, m2_summarizer='70B')
