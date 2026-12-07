from copy import deepcopy
import fcntl
import json

import pytest

from contractedge.graph_repair.harness import post_edit_public_pair as pair


def test_single_external_secrets_treatment_requires_dedicated_marker():
    row = {'id':'R4-EXTERNAL-SECRETS-6933', 'arm':'TREATMENT',
           pair.MARKER:'post-edit-public-locator-supplement-v1',
           'shared_public':{'kind':'published-bridge'},
           'profile':'profile.json', 'live_out':'live', 'score_out':'score'}
    pair.verify_slots([row])
    for change in ({pair.MARKER:pair.LOCATOR_PAIR}, {'arm':'CONTROL'}, {'id':'RW-PROMETHEUS-17807'},
                   {'bridge_pair':{'unrelated':True}}):
        with pytest.raises(ValueError):
            pair.verify_slots([{**row, **change}])
    with pytest.raises(ValueError):
        pair.verify_slots([row, {**row, 'arm':'CONTROL'}])


def test_origin_activity_rejects_live_writer(tmp_path):
    from locator_supplement import historical_activity

    lock = tmp_path/'ROUND_ACTIVITY.lock'
    lock.touch()
    with lock.open('rb') as active:
        fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match='Historical'):
            with historical_activity(tmp_path):
                pytest.fail('an active historical writer was admitted')
    with historical_activity(tmp_path):
        assert lock.stat().st_size == 0


def test_origin_target_requires_never_started_and_closed_accounting(tmp_path):
    from locator_supplement import TARGET, verify_records

    old, score = tmp_path/'old-live', tmp_path/'old-score'
    unit = tmp_path/'unit-02'
    target = {'slot': TARGET, 'status':'NOT_STARTED', 'attempts': [], 'transport_entries':0,
              'settled_calls':0, 'unknown_reservations':0, 'unknown_reserved_micro_cny':0,
              'score_called':False, 'score_claimed':False, 'score':{},
              'live_directory':str(old), 'score_directory':str(score)}
    result = {'totals': {'transport_entries':58, 'settled_calls':58, 'settled_micro_cny':1216540,
                        'score_called':3, 'unknown_reservations':0, 'unknown_reserved_micro_cny':0}}
    verify_records(target, result, unit)
    for changes in ({'status':'COMPLETED'}, {'transport_entries':1}, {'unknown_reservations':1},
                    {'score_claimed':True}, {'score_called':True}, {'attempts':[{'unknown':True}]}):
        with pytest.raises(ValueError):
            verify_records({**target, **changes}, result, unit)
    unknown = deepcopy(result)
    unknown['totals']['unknown_reserved_micro_cny'] = 1
    with pytest.raises(ValueError):
        verify_records(target, unknown, unit)
    for location in (old, score, unit/'batch/live-supervision'/TARGET, unit/'approvals'/f'{TARGET}.live.json'):
        location.parent.mkdir(parents=True, exist_ok=True)
        location.symlink_to(tmp_path/'missing')
        with pytest.raises(ValueError):
            verify_records(target, result, unit)
        location.unlink()


def test_resource_identity_excludes_only_bound_instance_paths(tmp_path):
    from contractedge.dataset.benchmark import file_sha
    from locator_supplement import resource_method

    def record(name, *, allowance=123, wrong_score_root=False):
        root = tmp_path/name
        root.mkdir(exist_ok=True)
        path = root/'resources.json'
        scratch = str(root/'scratch')
        score_root = str(root if not wrong_score_root else tmp_path)
        path.write_text(json.dumps(dict(score_root=score_root, scratch_root=scratch, allowance=allowance)))
        row = {'inputs':{'research_resources':str(path)}, 'slot':{'score_out':str(root/'score')}}
        profile = {'research_fusion':{'resources':{'sha256':file_sha(path)}}, 'scratch_root':scratch}
        return resource_method(row, profile)

    assert record('old') == record('new') == {'allowance':123}
    assert record('old') != record('new', allowance=1)
    with pytest.raises(ValueError, match='outside'):
        record('new', wrong_score_root=True)


def test_copied_source_round_cannot_supply_a_second_origin(tmp_path):
    from contractedge.dataset.benchmark import file_sha
    from locator_supplement import TARGET, frozen_source

    unit = tmp_path/'unit-02/batch'
    unit.mkdir(parents=True)
    freeze = unit/'freeze.json'
    row = {'slot':TARGET}
    for root in (tmp_path, tmp_path/'another-origin'):
        freeze.write_text(json.dumps({'round_unit':{'root':str(root)}, 'slots':{TARGET:row}}))
        (tmp_path/'ROUND.json').write_text(json.dumps({'units':[{}, {'freeze_sha256':file_sha(freeze)}]}))
        if root == tmp_path:
            assert frozen_source(tmp_path) == row
        else:
            with pytest.raises(ValueError, match='origin directory'):
                frozen_source(tmp_path)
