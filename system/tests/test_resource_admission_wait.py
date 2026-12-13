import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'release'))
from host_admission import GIB, enforce


def test_pressure_waits_and_resets_the_stable_window(tmp_path):
    from host_admission import wait
    sequence=iter([2,0,2,0,0,0])
    def probe():
        pressure=next(sequence)
        return enforce({'available':40*GIB,'swap_total':2*GIB,'swap_free':0,
                        'groups':[],'host_pressure':{'some':pressure,'full':pressure}},9*GIB)
    clock=[0]
    def sleep(seconds):
        clock[0]+=seconds
    wait(tmp_path/'score', 'CASE.BASELINE','score',probe,clock=lambda:clock[0],sleep=sleep)
    records=[json.loads(p.read_bytes()) for p in sorted((tmp_path/'score').glob('*.json'))]
    assert sum(rec['state']=='WAITING_FOR_RESOURCE' for rec in records)==2
    assert records[0]['deficits'][0]['layer']=='host'
    assert records[-1]['state']=='ADMITTED'
    assert records[-1]['elapsed_seconds']==150


def test_interrupted_wait_restarts_stability_and_preserves_pause(tmp_path):
    from host_admission import ResourcePaused, ResourceUnavailable, wait
    clock=[0]
    def sleep(seconds):
        clock[0]+=seconds
    def down():
        raise ResourceUnavailable('Docker unavailable',{'docker':'unavailable'},[{'layer':'docker'}])
    with pytest.raises(ResourcePaused):
        wait(tmp_path/'case','CASE.BASELINE','generation',down,timeout=60,
             clock=lambda:clock[0],sleep=sleep)
    first=list((tmp_path/'case').glob('*.json'))
    assert any(json.loads(x.read_bytes())['state']=='PAUSED_FOR_RESOURCE' for x in first)
    wait(tmp_path/'case','CASE.BASELINE','generation',lambda:{'docker':'healthy'},
         clock=lambda:clock[0],sleep=sleep)
    assert len(list((tmp_path/'case').glob('*.json')))==len(first)+3


def test_permanent_identity_error_is_not_retried(tmp_path):
    from host_admission import wait
    def bad():
        raise ValueError('wrong frozen image')
    with pytest.raises(ValueError,match='wrong frozen image'):
        wait(tmp_path/'case','CASE.BASELINE','score',bad,
             sleep=lambda _:pytest.fail('identity errors are never retried'))


def test_score_presence_is_not_a_zero_call_receipt(tmp_path):
    from recovery_score import require_resource_stop
    term={'state':'STOPPED','slots':{'R.BASELINE':{'status':'EXCEPTION_STOP',
                 'detail':'Host or Docker ancestor is under memory pressure'}}}
    empty=tmp_path/'score'
    require_resource_stop(term,'R.BASELINE',empty)
    empty.mkdir()
    (empty/'SCORER_STARTED.json').write_text('{"scorer_invocations":1}')
    with pytest.raises(ValueError,match='score'):
        require_resource_stop(term,'R.BASELINE',empty)


def test_wait_journal_cannot_move_to_another_frozen_action(tmp_path):
    from host_admission import wait
    samples = tmp_path/'admission'
    wait(samples, 'CASE.BASELINE', 'score', lambda: {}, identity={'score_id':'first'})
    with pytest.raises(ValueError, match='another action'):
        wait(samples, 'CASE.BASELINE', 'score', lambda: {}, identity={'score_id':'second'})


def test_frozen_disk_shortfall_waits_but_path_mismatch_does_not(monkeypatch, tmp_path):
    from host_admission import ResourceUnavailable, check_resources
    import host_admission
    from contractedge.graph_repair.harness import ordinary_batch

    monkeypatch.setenv('DOCKER_HOST','fixture')
    layout = {'docker':str(tmp_path)}
    topology = {'docker':{'path':str(tmp_path),'device':'1'}}
    required = {'1':{'bytes':50,'inodes':10}}
    available = {'1':{'bytes':100,'inodes':9}}
    monkeypatch.setattr(host_admission,'memory_snapshot',lambda _: {'docker_root':str(tmp_path)})
    monkeypatch.setattr(ordinary_batch,'measure',lambda _: (available,topology))
    with pytest.raises(ResourceUnavailable, match='inode') as exc:
        check_resources(9*GIB, required, topology, layout)
    assert exc.value.deficits == [
        {'layer':'filesystem','device':'1','unit':'inodes','required':10,'available':9,'shortfall':1}]
    with pytest.raises(ValueError, match='paths changed'):
        check_resources(9*GIB, required, topology, {'docker':str(tmp_path/'different')})


def test_score_resource_observation_precedes_claim(tmp_path, monkeypatch):
    from recovery_score import launch
    from host_admission import ResourcePaused

    score = tmp_path/'score'
    freeze = tmp_path/'FREEZE.json'
    approval = tmp_path/'AUTHORIZATION.json'
    plan = {'output':str(score)}
    phases = []
    monkeypatch.setattr(launch,'accepted_freeze',lambda *args, **kwargs: (plan, {}))
    def pause(_plan, _freeze, phase):
        phases.append(phase)
        raise ResourcePaused('Docker not ready')
    monkeypatch.setattr(launch,'wait_for_score_resources',pause)
    with pytest.raises(ResourcePaused,match='Docker not ready'):
        launch.execute(freeze,approval)
    assert phases == ['before-score-claim']
    assert not score.exists()
