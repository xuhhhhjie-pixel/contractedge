from pathlib import Path
import json

import pytest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))

from assemble_aws_registration import CASE, RESULTS, ROLES, STAGE_FLOORS, digest, proposed_record


def save(path, obj):
    path.write_text(json.dumps(obj))
    return {'path':path.name,'sha256':digest(path)}


def fixture(root):
    assets = {}
    for name in ('runner','runner_binding','managed_cleanup','native_adapter','broken'):
        assets[name] = save(root/name, {'identity':name})
    route = {'case_id':CASE,'output_kind':'directory',**assets,
             'result':{'statuses':{name:{'exit_codes':[0],'reason_codes':['fixture']} for name in RESULTS}}}
    route_file = save(root/'route.json',route)
    registration = {'score_admin_lock':{'sample':'fixture',
        'evaluation':{row['path']:row['sha256'] for row in (*assets.values(),route_file)}},
        'score_identity':{'adapter_sha256':route_file['sha256']},
        'score_public_identity':{'broken-source.tar.gz':assets['broken']['sha256']},
        'resource_floors':{'BASELINE':{name:{'bytes':50,'inodes':11} for name in STAGE_FLOORS}}}
    approved = {'case_id':CASE,'assets':[*assets.values(),route_file],
                'registration':registration,'reference_sha256':'reference',
                'public_phase_evidence_sha256':'synthetic-public'}
    result = save(root/'engineering.json',{'status':'PASS','qualification_only':True,'official_scores':0,
                  'reference_sha256':'reference','closures':[{'stage':r,'closed':True} for r in ROLES]})
    recorded = save(root/'samples.jsonl',{'all_owned_results_and_scratch':{'bytes':42,'inodes':9},
                                           'stages':dict.fromkeys(ROLES)})
    for item in (result,recorded):
        item['path'] = str(root / item['path'])
    save(root/'AWS_MEASUREMENT_CLOSED.json',{'mode':'ENGINEERING_ONLY','formal_calls':0,
                                            'result':result,'measurements':recorded})
    return approved


def test_resource_registration_requires_actual_measurement_and_keeps_review_state(tmp_path):
    approved = fixture(tmp_path)
    out = proposed_record(tmp_path,approved,tmp_path)
    assert out['observed_scoring_peak']=={'bytes':42,'inodes':9}
    assert out['state']=='PROPOSED_FOR_REVIEW' and not out['write_to_registry']
    (tmp_path/'AWS_MEASUREMENT_CLOSED.json').unlink()
    with pytest.raises(FileNotFoundError):
        proposed_record(tmp_path,approved,tmp_path)


def test_fails_for_changed_inputs_or_phase_floor_smaller_than_measured(tmp_path):
    approved = fixture(tmp_path)
    floors = approved['registration']['resource_floors']['BASELINE']
    floors['score_required_free']['bytes']=40
    with pytest.raises(ValueError,match='stage floors'):
        proposed_record(tmp_path,approved,tmp_path)
    (tmp_path/'managed_cleanup').write_text('substitute')
    with pytest.raises(ValueError,match='identity changed'):
        proposed_record(tmp_path,approved,tmp_path)
