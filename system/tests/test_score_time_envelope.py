"""No-transmission regression for the new case-scoped scoring timeout."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest


SYSTEM = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SYSTEM / 'release'), str(SYSTEM / 'scripts')]

from score_time_envelope import ASSETS, CASE, VERSION, require_closed_roles, validate, validate_registration
from supplemental_score_launch import score_timeout


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def route(tmp_path):
    config = {'case_id':CASE,'output_kind':'directory','timeout_seconds':5460,
        'result':{'bindings':{'case_id':'case','patch_sha256':'patch',
                              'adapter_sha256':'adapter','source_sha256':'broken'}},
        'score_time_envelope':{'schema_version':VERSION,'outer_seconds':5550,
            'phase_seconds':{'assembly':300,'candidate':5100,'oracle':60,'closure':90},
            'runtime_images':{'candidate':'candidate@sha256:'+'a'*64,'oracle':'oracle@sha256:'+'b'*64}}}
    for key in ASSETS:
        path = tmp_path / key
        path.write_text(key)
        config[key] = {'path':key,'sha256':checksum(path)}
    return config


def test_existing_and_case_timeouts(route,tmp_path):
    assert score_timeout({}) == 900
    assert score_timeout({'score_timeout_seconds':3600}) == 3600
    with pytest.raises(ValueError, match='Invalid pinned scorer timeout'):
        score_timeout({'case_id':'another-case','score_timeout_seconds':5550})
    assert validate(route,CASE) == 5550
    child = tmp_path/'native-release-routes'
    child.mkdir()
    adapter = child/f'{CASE}.json'
    adapter.write_text(json.dumps(route))
    expected = checksum(adapter)
    files = {str(tmp_path / route[key]['path']):route[key]['sha256'] for key in ASSETS}
    helper = SYSTEM/'release'/'score_time_envelope.py'
    files.update({str(adapter):expected,str(tmp_path/helper.name):checksum(helper)})
    images = dict.fromkeys(route['score_time_envelope']['runtime_images'].values(),'sha256:'+'c'*64)
    args = dict(case_id=CASE,score_timeout_seconds=5550,adapter_path=str(adapter),
                adapter_sha256=expected,files=files,images=images)
    assert score_timeout(args) == 5550
    with pytest.raises(ValueError,match='unregistered transport_shim'):
        validate_registration(CASE,5550,adapter,expected,
                              {k:v for k,v in files.items() if Path(k).name!='transport_shim'},images)
    adapter.write_text('{}')
    with pytest.raises(ValueError,match='route changed'):
        score_timeout(args)


@pytest.mark.parametrize('mutation', ['wrong-case','short-inner','short-outer','short-cleanup','no-oracle',
                                      'wrong-native-timeout','wrong-result-binding','unpinned-image'])
def test_reject_conflicting_contract(route,mutation):
    case = CASE
    policy = route['score_time_envelope']
    if mutation == 'wrong-case': case = 'OTHER'
    if mutation == 'short-inner': policy['phase_seconds']['candidate'] = 5000
    if mutation == 'short-outer': policy['outer_seconds'] = 5400
    if mutation == 'short-cleanup': policy['phase_seconds']['closure'] = 1
    if mutation == 'no-oracle': del route['oracle']
    if mutation == 'wrong-native-timeout': route['timeout_seconds'] = 5550
    if mutation == 'wrong-result-binding': del route['result']['bindings']['source_sha256']
    if mutation == 'unpinned-image': policy['runtime_images']['candidate'] = 'candidate:rolling'
    with pytest.raises(ValueError):
        validate(route,case)


def test_receipts_must_bind_two_distinct_closed_containers(route):
    policy = route['score_time_envelope']
    patch = 'd'*64
    records = [{'role':role,'container_id':cid*64,'status':'ALREADY_REMOVED',
                'patch_sha256':patch,'image_ref':policy['runtime_images'][role]}
               for role,cid in (('candidate','a'),('oracle','b'))]
    require_closed_roles(records,policy,patch)
    for invalid in (records[:1],records[:1]*2,deepcopy(records)):
        if invalid == records:
            invalid[1].update(container_id=records[0]['container_id'])
        with pytest.raises(ValueError):
            require_closed_roles(invalid,policy,patch)
    for wrong in ({'patch_sha256':'e'*64},{'status':'REMOVED_EXACT_OWNED_CONTAINER'},{'image_ref':'wrong'}):
        with pytest.raises(ValueError):
            require_closed_roles([records[0],{**records[1],**wrong}],policy,patch)
