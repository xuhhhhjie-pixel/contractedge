from copy import deepcopy
import json

import pytest

from contractedge.graph_repair.harness import bridge_checks, common_paid, ordinary_batch


def test_bridge_pair_is_a_separate_frozen_contract(tmp_path):
    identity = bridge_checks.pair_identity()
    assert identity['policy'] == 'registered-public-bridge-v1'
    assert len(identity['check_sha256']) == 64
    public = {'kind': 'published-bridge'}
    rows = [{'id': bridge_checks.CASE, 'arm': arm, 'case_binding': {},
             'shared_public': public, 'score_binding': 'same', 'score_assets': {},
             'bridge_pair': bridge_checks.arm_identity(arm)}
            for arm in ('CONTROL', 'TREATMENT')]
    ordinary_batch.validate_bridge_pair(rows, identity)
    wrong = deepcopy(rows)
    wrong[1]['bridge_pair'] = wrong[0]['bridge_pair']
    with pytest.raises(ValueError, match='bridge'):
        ordinary_batch.validate_bridge_pair(wrong, identity)
    with pytest.raises(ValueError, match='bridge'):
        ordinary_batch.validate_bridge_pair(rows, {**identity, 'policy': 'unknown'})
    wrong[1]['bridge_pair'] = rows[1]['bridge_pair']
    wrong[1]['score_binding'] = 'wrong'
    with pytest.raises(ValueError, match='bridge'):
        ordinary_batch.validate_bridge_pair(wrong, identity)


def test_formal_bridge_freeze_must_match_exact_arm(tmp_path):
    cid = bridge_checks.CASE
    profile_path = tmp_path / 'TREATMENT.json'
    profile_path.write_text('{}')
    (tmp_path/'check.json').write_bytes(bridge_checks.CHECK.read_bytes())
    out = tmp_path / 'live-TREATMENT'
    profile = {'case': {'id': cid}, 'fusion_pair': {'arm': 'TREATMENT'},
               'research': {'m4': {'kind': bridge_checks.KIND, 'id': bridge_checks.CHECK_ID,
                                   'file': 'check.json', 'sha256': bridge_checks.pair_identity()['check_sha256']}}}
    slot = {'id': cid, 'arm': 'TREATMENT', 'profile': str(profile_path), 'live_out': str(out),
            'bridge_pair': bridge_checks.arm_identity('TREATMENT')}
    frozen = {'mode': bridge_checks.MODE, 'public_bridge': bridge_checks.pair_identity(),
              'slots': {f'{cid}.TREATMENT': {'slot': slot}}}
    path = tmp_path / 'freeze.json'
    def write_freeze():
        path.write_text(json.dumps(frozen))
        digest = common_paid.file_sha(path)
        return {'comparison_freeze_sha256': digest,
                'files': {str(path): digest, str(tmp_path/'check.json'): profile['research']['m4']['sha256']}}
    bridge_checks.verify_paid_freeze(profile, profile_path, out, path, write_freeze())
    with pytest.raises(ValueError, match='bridge'):
        bridge_checks.verify_paid_freeze(profile, profile_path, tmp_path/'different', path, write_freeze())
    frozen['mode'] = 'pairs'
    with pytest.raises(ValueError, match='bridge'):
        bridge_checks.verify_paid_freeze(profile, profile_path, out, path, write_freeze())


def test_formal_bridge_pair_binds_new_policy_without_reinterpreting_legacy(tmp_path):
    from pathlib import Path

    from contractedge.graph_repair.harness import common_entry, public_basis_binding

    system = Path(__file__).resolve().parents[1]
    profile = json.loads((system/'release/cases.json').read_text())[bridge_checks.CASE]['profiles']['RESEARCH']
    profile.update(model=common_paid.MODEL, request_capacity=common_paid.RESEARCH_CAPACITY,
                   pricing={**common_paid.RATES, 'usage_kind': 'PROVIDER_REPORTED', 'limit_cny': '7.20'},
                   budget={'calls': 24, 'tokens': 1600000, 'wall_seconds': 3600, 'finalization_seconds': 180})
    profile['research_fusion'].update(implementation_sha256='b'*64,
                                     resources={'file': 'resources.json', 'sha256': 'c'*64})
    profile.update(fusion_pair={'arm': 'TREATMENT', 'manifest': 'resources.json', 'sha256': 'a'*64,
                                'implementation_sha256': 'b'*64})
    profile['research']['m4'] = {
        'kind': bridge_checks.KIND, 'id': bridge_checks.CHECK_ID, 'file': 'check.json',
        'sha256': common_paid.file_sha(bridge_checks.CHECK),
        'basis_binding': {'policy': public_basis_binding.POLICY, 'file': 'kustomize-6237-public-basis-ranges-v1.json',
                          'sha256': common_paid.file_sha(system/'configs/kustomize-6237-public-basis-ranges-v1.json')}}
    profile_path = tmp_path/'profile.json'
    profile_path.write_text(json.dumps(profile))
    assert common_entry.load_profile(profile_path) == profile
    assert bridge_checks.pair_identity()['policy'] == bridge_checks.KIND
    assert bridge_checks.arm_identity('TREATMENT', public_basis_binding.POLICY) == public_basis_binding.POLICY
    assert bridge_checks.arm_identity('CONTROL', public_basis_binding.POLICY) is None


def test_invalid_bound_profile_cannot_enter_formal_pair(tmp_path):
    from contractedge.graph_repair.harness import public_basis_binding

    policy = public_basis_binding.POLICY
    reg = bridge_checks.pair_identity(policy)
    profile = {'case': {'id': bridge_checks.CASE}, 'research': {'m4': {
        'kind': bridge_checks.KIND, 'id': bridge_checks.CHECK_ID, 'file': 'check.json',
        'sha256': reg['check_sha256'], 'basis_binding': {'policy': policy, 'file': bridge_checks.BASIS.name,
                                                        'sha256': reg['basis_binding']['sha256']}}}}
    bridge_checks.verify_profile(profile, 'TREATMENT', policy)
    for ref in ({}, {'policy': policy, 'file': bridge_checks.BASIS.name, 'sha256': '0'*64},
                {'policy': 'invented', 'file': bridge_checks.BASIS.name, 'sha256': reg['basis_binding']['sha256']}):
        bad = deepcopy(profile)
        bad['research']['m4']['basis_binding'] = ref
        with pytest.raises(ValueError):
            bridge_checks.verify_profile(bad, 'TREATMENT', policy)
    with pytest.raises(ValueError):
        bridge_checks.verify_profile(profile, 'CONTROL', policy)
    with pytest.raises(ValueError):
        bridge_checks.verify_profile(profile, 'TREATMENT', None)
