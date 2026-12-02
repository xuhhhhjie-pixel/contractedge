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
