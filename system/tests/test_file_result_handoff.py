import json

import pytest

from file_result_handoff import attest,digest


def write(path,obj):
    path.write_text(json.dumps(obj))


@pytest.fixture
def receipt(tmp_path):
    case='RW-ISTIO-2944'
    run='istio2944-'+'a'*32
    evidence=tmp_path/'evidence'/run
    evidence.mkdir(parents=True)
    observation=evidence/'observation.json'
    write(observation,{})
    ident=evidence/'run-identity.json'
    patch='b'*64
    values={'case_id':case,'adapter_sha256':'c'*64,'source_archive_sha256':'d'*64,'patch_sha256':patch,
            'run_id':run,'observation_sha256':digest(observation)}
    write(ident,{**values,'dependency_cache_sha256':'e'*64})
    result={**values,'evidence_dir':str(evidence),'identity_path':str(ident),'identity_sha256':digest(ident),
            'observation_path':str(observation)}
    write(tmp_path/'score.json',result)
    runtime=tmp_path/'runtime'
    runtime.mkdir()
    closed={}
    for role in ('candidate','evaluator'):
        path=runtime/f'{role}.json'
        write(path,{'stage':role,'image':'fixture'})
        closed[role]={'closed':True,'forced':False,'ownership_sha256':digest(path)}
    write(tmp_path/'CLOSURE.json',closed)
    scope={'case_id':case,'adapter_sha256':'c'*64,'broken_sha256':'d'*64,'cache_sha256':'e'*64,
           'runtime_images':{r:{'local_id':'fixture'} for r in ('candidate','evaluator')}}
    return scope,patch,result,closed


def test_pair_closure_and_exact_candidate(tmp_path,receipt):
    scope,patch,result,closed=receipt
    assert len(attest(tmp_path,scope,patch)['closure'])==2
    with pytest.raises(ValueError,match='different case'):
        attest(tmp_path,scope,'0'*64)
    with pytest.raises(ValueError,match='cache'):
        attest(tmp_path,{**scope,'cache_sha256':'0'*64},patch)


def test_wrong_evidence_root_and_forced_cleanup_rejected(tmp_path,receipt):
    scope,patch,result,closed=receipt
    write(tmp_path/'score.json',{**result,'evidence_dir':str(tmp_path)})
    with pytest.raises(ValueError,match='outside'):
        attest(tmp_path,scope,patch)
    write(tmp_path/'score.json',result)
    closed['evaluator']['forced']=True
    write(tmp_path/'CLOSURE.json',closed)
    with pytest.raises(ValueError,match='ownership'):
        attest(tmp_path,scope,patch)
