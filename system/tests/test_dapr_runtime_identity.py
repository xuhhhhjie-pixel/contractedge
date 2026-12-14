import json
from subprocess import CompletedProcess

import pytest

import run_dapr_score_release as dapr


@pytest.fixture
def observed(tmp_path):
    owner='1'*32
    name=dapr.owned_name(owner)
    image='sha256:'+'2'*64
    marker=tmp_path/'owned-container-build.json'
    marker.write_text(json.dumps({'stage':'build','owner':owner,'image':image,'name':name}))
    cid='3'*64
    return marker,name,cid


def test_no_cid_is_not_a_natural_completed_runtime(monkeypatch,observed):
    marker,_,_=observed
    monkeypatch.setattr(dapr,'inspect_owned',lambda *_:None)
    result=dapr.clean(marker.parent)
    assert result['reports'][0]['status']=='NO_CID_FILE'
    assert result["reports"][0]["closed"] is False


def test_name_alone_cannot_hide_active_cid(monkeypatch,observed):
    marker,name,cid=observed
    marker.with_suffix('.cid').write_text(cid)
    monkeypatch.setattr(dapr,'inspect_owned',lambda target,*_:None if target==name else object())
    result=dapr.clean(marker.parent)
    assert not result['reports'] and result['failures']


def test_transport_error_does_not_claim_absence(monkeypatch,observed):
    marker,_,_=observed
    monkeypatch.setattr(dapr,'docker',lambda *args:CompletedProcess(args,1,'','disconnected'))
    result=dapr.clean(marker.parent)
    assert not result['reports'] and result['failures']
