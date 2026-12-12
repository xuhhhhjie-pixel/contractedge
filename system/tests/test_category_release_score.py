"""The host wrapper retains the publisher result and requires a closed bound run."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import native_score_result

SYSTEM = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SYSTEM/'release'), str(SYSTEM/'scripts')]
try:
    import category_release_score as category
    import supplemental_score_launch as launcher
finally:
    del sys.path[:2]

CID = 'CE-EXAMPLE-101'
IMAGE = 'example@sha256:' + 'a' * 64


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


@pytest.fixture
def publisher(tmp_path):
    evaluation = tmp_path/'evaluation'
    native = evaluation/'publisher'
    judge = native/'rebuilt_release_judges.py'
    judge.parent.mkdir(parents=True)
    judge.write_text('# synthetic judge identity fixture\n')
    broken = evaluation/'broken.tar.gz'
    broken.write_bytes(b'identity-only source fixture')
    binding = write(native/CID/'BINDING.json', {'case_id':CID, 'version':'a frozen publisher',
                     'image':IMAGE, 'judge_sha256':category.digest(judge)})
    index = write(native/'CASES.private.json', {CID:{'name':'BINDING.json', 'sha256':category.digest(binding)}})
    entry = native/'score_rebuilt_release.py'
    entry.write_text("""
from types import SimpleNamespace
from pathlib import Path
import sys,json
from hashlib import sha256

def run_container_bounded(argv, *_args, **_kwargs):
    assert argv[:3] == ['docker','run','--name']
    assert argv[3].startswith('ce-category-score-')
    return SimpleNamespace(returncode=0,timed_out=False,output_limited=False)

def main():
    output = Path(sys.argv[6])
    output.mkdir()
    run_container_bounded(['docker','run',IMAGE])
    case = Path(__file__).parent / sys.argv[2]
    binding = case/'BINDING.json'
    def digest(path):
        return sha256(path.read_bytes()).hexdigest()
    config = json.loads(binding.read_text())
    (output/'observation').write_text('{}\\n')
    (output/'stderr').write_text('')
    tree = 'b' * 64
    (output/'RUN.json').write_text(json.dumps({'source_tree_sha256':tree}))
    (output/'score.json').write_text(json.dumps({
        'case_id':sys.argv[2], 'version':config['version'], 'status':'PASS', 'exit':0,
        'runtime_image':IMAGE,'binding_sha256':digest(binding),'judge_sha256':config['judge_sha256'],
        'source_tree_sha256':tree,'observation_sha256':digest(output/'observation'),
        'stderr_sha256':digest(output/'stderr'),'patch_sha256':digest(Path(sys.argv[4]))}))
    return 0
""".replace("from types import SimpleNamespace", f"IMAGE = {IMAGE!r}\nfrom types import SimpleNamespace"))
    route = {'schema_version':category.SCHEMA, 'case_id':CID, 'version':'a frozen publisher',
             'permission':{'runtime_image':IMAGE, 'broken_archive':'broken.tar.gz',
                           'broken_sha256':category.digest(broken)}}
    for name,path in [('delegate',entry),('judge',judge),('binding',binding),('index',index)]:
        route[name] = {'path':str(path.relative_to(evaluation)), 'sha256':category.digest(path)}
    route_path = write(evaluation/'category-release-routes'/f'{CID}.json', route)
    patch = tmp_path/'candidate.patch'
    patch.write_text('synthetic patch identity')
    return evaluation, route_path, patch


def test_publisher_cli_and_container_closure(publisher, tmp_path, monkeypatch):
    evaluation, route, patch = publisher
    snapshots = iter(['short-test-id\n', ''])
    removed = []
    monkeypatch.setattr(category.subprocess, 'check_output', lambda *args, **kwargs: next(snapshots))
    monkeypatch.setattr(category.subprocess, 'run', lambda argv, **kwargs: removed.append(argv))
    out = tmp_path/'result'
    assert category.score(evaluation, CID, patch, out) == 0
    assert removed == [['docker','rm','-f','short-test-id']]
    result = category.read(out/'score.json')
    assert result['category_result']['sha256'] == category.digest(out/'category-result'/'score.json')
    view = native_score_result.interpret(result, contract=category.RESULT_SCHEMA, case_id=CID,
        patch_sha256=category.digest(patch), adapter_sha256=category.digest(route))
    assert view['status'] == 'PASS'
    assert category.read(out/'category-closure.json')['container']['remaining'] == []
    with pytest.raises(FileExistsError):
        category.score(evaluation, CID, patch, out)


@pytest.mark.parametrize('key', ['delegate', 'judge', 'binding', 'index'])
def test_modified_source_is_rejected(publisher, tmp_path, key):
    evaluation, route, patch = publisher
    path = evaluation/category.read(route)[key]['path']
    path.write_text('forged scoring asset')
    with pytest.raises(ValueError, match='asset digest differs'):
        category.score(evaluation, CID, patch, tmp_path/'result')
    assert not (tmp_path/'result').exists()


@pytest.mark.parametrize('case', ['OTHER-CASE-123', '../../other'])
def test_other_case_or_path_rejected(publisher, tmp_path, case):
    evaluation, _, patch = publisher
    with pytest.raises((ValueError, FileNotFoundError)):
        category.score(evaluation, case, patch, tmp_path/'result')


@pytest.mark.parametrize(('status', 'delegate_code', 'docker_exit', 'timeout', 'mapped', 'code'), [
    ('SEMANTIC_FAIL', 1, 0, False, 'SEMANTIC_FAIL', 1),
    ('BUILD_OR_RUN_ERROR', 1, 137, False, 'INFRA_ERROR', 2),
    ('TIMEOUT', 1, -9, True, 'BUDGET_EXCEEDED', 1),
    ('OBSERVATION_INVALID', 1, -9, False, 'INVALID_OBSERVATION', 2),
])
def test_category_technical_statuses_remain_distinct(publisher, tmp_path, monkeypatch,
        status, delegate_code, docker_exit, timeout, mapped, code):
    evaluation, route_file, patch = publisher
    out = tmp_path/'result'
    monkeypatch.setattr(category.subprocess, 'check_output', lambda *args, **kwargs: '')
    assert category.score(evaluation, CID, patch, out) == 0
    native = out/'category-result'
    raw = category.read(native/'score.json')
    raw.update(status=status, exit=docker_exit)
    write(native/'score.json', raw)
    closure = {'remaining':[], 'exit_code':docker_exit, 'timed_out':timeout,
               'output_limited':status=='OBSERVATION_INVALID'}
    args = {'route':category.read(route_file), 'patch_digest':category.digest(patch),
            'adapter_digest':category.digest(route_file)}
    result, observed_code = category.validate_result(native, delegate_code, closure, **args)
    assert (result['status'], observed_code) == (mapped, code)
    assert result['category_result']['status'] == status
    with pytest.raises(ValueError):
        category.validate_result(native, 0, closure, **args)
    closure['remaining'] = ['not-reaped']
    with pytest.raises(ValueError):
        category.validate_result(native, delegate_code, closure, **args)


@pytest.mark.parametrize(('timeout', 'valid'), [(900,True),(1200,True),(3600,True),(True,False),
                                             (899,False),(3601,False),('900',False)])
def test_frozen_score_timeout_unchanged_by_default(timeout, valid):
    assert launcher.score_timeout({}) == 900
    if valid:
        assert launcher.score_timeout({'score_timeout_seconds':timeout}) == timeout
    else:
        with pytest.raises(ValueError, match='pinned scorer timeout'):
            launcher.score_timeout({'score_timeout_seconds':timeout})
