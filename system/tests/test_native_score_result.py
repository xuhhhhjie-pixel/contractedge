"""Opt-in native score result contract (contractedge.case_score.v2), as used by RW-ARGO-ROLLOUTS-4604.

The fixtures are result files written by the frozen case runner for real scoring runs of that case:
the reference patch (PASS), a valid patch that changes no behavior (SEMANTIC_FAIL) and an empty patch
(SEMANTIC_FAIL). All three came from scoring through the package's own score_case.py on lab-server.
"""
import copy
import json
from pathlib import Path
import sys

import pytest

from contractedge.graph_repair.harness import native_score_result as native
from contractedge.graph_repair.harness import ordinary_batch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
try:
    import supplemental_score_launch as launcher
finally:
    sys.path.pop(0)

FIXTURES = Path(__file__).with_name('fixtures')/'native_4604'
CONTRACT = 'contractedge.case_score.v2'
CASE = 'RW-ARGO-ROLLOUTS-4604'
ADAPTER = '2bd7de0b8c4677e1ca82aad24af76d6da2e9752fdeb8ce37dbe52076e598c145'
REAL = {'pass': ('reference_patch_pass.json', 'PASS', 'ALL_EXPECTED_CELLS_MATCH', 0),
        'noop': ('noop_patch_semantic_fail.json', 'SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED', 1),
        'empty': ('empty_patch_semantic_fail.json', 'SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED', 1)}


def real(name):
    return json.loads((FIXTURES/REAL[name][0]).read_bytes())


def view(raw, **override):
    patch = raw.get('patch_sha256', 'x') if isinstance(raw, dict) else 'x'
    args = dict(contract=CONTRACT, case_id=CASE, patch_sha256=patch, adapter_sha256=ADAPTER)
    args.update(override)
    return native.interpret(raw, **args)


@pytest.mark.parametrize('name', sorted(REAL))
def test_real_results_map_to_the_pair_contract(name):
    _, status, reason, exit_code = REAL[name]
    result = view(real(name))
    assert result == {'status': status, 'reason_code': reason, 'adapter_sha256': ADAPTER, 'exit_code': exit_code}
    if status == 'PASS':
        assert (status, reason) in launcher.PAIR_EXITS and launcher.PAIR_EXITS[(status, reason)] == exit_code
    else:
        assert status != 'PASS' and launcher.PAIR_EXITS[(status, reason)] == exit_code


TABLE = [('PASS', 'PASS', 'ALL_EXPECTED_CELLS_MATCH', 0), ('SEMANTIC_FAIL', 'SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED', 1),
         ('INVALID_PATCH', 'INVALID_PATCH', 'NATIVE_INVALID_PATCH', 1), ('BUILD_FAIL', 'BUILD_FAIL', 'NATIVE_BUILD_FAIL', 1),
         ('BUDGET_EXCEEDED', 'BUILD_FAIL', 'NATIVE_BUDGET_EXCEEDED', 1),
         ('BUDGET_EXCEEDED', 'OBSERVER_FAIL', 'NATIVE_BUDGET_EXCEEDED', 1),
         ('INVALID_OBSERVATION', 'OBSERVER_FAIL', 'NATIVE_INVALID_OBSERVATION', 2),
         ('INFRA_ERROR', 'EXECUTION_ERROR', 'NATIVE_INFRA_ERROR', 2), ('INFRA_ERROR', 'BUILD_FAIL', 'NATIVE_INFRA_ERROR', 2),
         ('INFRA_ERROR', 'OBSERVER_FAIL', 'NATIVE_INFRA_ERROR', 2)]


@pytest.mark.parametrize('status,outcome,reason,exit_code', TABLE)
def test_each_native_status_maps_through_the_fixed_table(status, outcome, reason, exit_code):
    raw = real('pass')
    raw.update(status=status, native_outcome=outcome, passed=(status == 'PASS'))
    assert view(raw) == {'status': status, 'reason_code': reason, 'adapter_sha256': ADAPTER, 'exit_code': exit_code}
    # Only the first two rows are behaviour results the pair contract accepts.
    assert ((status, reason) in launcher.PAIR_EXITS) == (status in ('PASS', 'SEMANTIC_FAIL'))


def mutate(raw, change):
    raw = copy.deepcopy(raw)
    change(raw)
    return raw


BAD = {
    'unknown status': lambda r: r.update(status='ALMOST_PASS'),
    'unhashable status': lambda r: r.update(status=['PASS']),
    'missing status': lambda r: r.pop('status'),
    'outcome does not fit status': lambda r: r.update(native_outcome='SEMANTIC_FAIL'),
    'missing outcome': lambda r: r.pop('native_outcome'),
    'wrong schema': lambda r: r.update(schema_version='contractedge.case_score.v1'),
    'other case': lambda r: r.update(case_id='RW-OTHER-1'),
    'patch digest': lambda r: r.update(patch_sha256='0' * 64),
    'submitted patch digest': lambda r: r.update(submitted_patch_sha256='0' * 64),
    'missing submitted patch': lambda r: r.pop('submitted_patch_sha256'),
    'tampered adapter in binding': lambda r: r['protocol_binding'].update(adapter_sha256='1' * 64),
    'missing binding': lambda r: r.pop('protocol_binding'),
    'binding not an object': lambda r: r.update(protocol_binding='x'),
    'pass flag false on PASS': lambda r: r.update(passed=False),
    'pass flag true on failure': lambda r: r.update(status='SEMANTIC_FAIL', native_outcome='SEMANTIC_FAIL', passed=True),
    'conflicting reason_code': lambda r: r.update(reason_code='SOMETHING_ELSE'),
    'conflicting adapter_sha256': lambda r: r.update(adapter_sha256='2' * 64),
}


@pytest.mark.parametrize('label', sorted(BAD))
def test_malformed_unknown_or_tampered_results_are_rejected(label):
    with pytest.raises(ValueError, match='Native score result rejected'):
        view(mutate(real('pass'), BAD[label]))


@pytest.mark.parametrize('bad', [None, [], 'PASS', 7])
def test_non_object_results_are_rejected(bad):
    with pytest.raises(ValueError, match='Native score result rejected'):
        view(bad, patch_sha256='x')


@pytest.mark.parametrize('override', [{'contract': 'contractedge.case_score.v3'}, {'contract': None},
                                      {'adapter_sha256': 'not-a-digest'}, {'adapter_sha256': None},
                                      {'case_id': 'RW-OTHER-1'}, {'patch_sha256': '3' * 64}])
def test_wrong_binding_arguments_are_rejected(override):
    with pytest.raises(ValueError, match='Native score result rejected'):
        view(real('pass'), **override)


def test_a_passing_record_can_never_come_from_the_negative_fixture():
    raw = real('noop')
    assert raw['passed'] is False
    assert view(raw)['status'] != 'PASS'
    with pytest.raises(ValueError):
        view(mutate(raw, lambda r: r.update(status='PASS', native_outcome='PASS')))


# --- through the launcher's result validation -------------------------------------------------

def scorer_script(tmp_path, record_bytes, exit_code):
    source = tmp_path/'record.json'
    source.write_bytes(record_bytes)
    script = tmp_path/'fake_native_scorer.py'
    script.write_text('import sys\nfrom pathlib import Path\nout = Path(sys.argv[1])\nout.mkdir()\n'
                      f'(out/"score.json").write_bytes(Path({str(source)!r}).read_bytes())\nraise SystemExit({exit_code})\n')
    return script


def launch(tmp_path, raw_bytes, *, exit_code, contract=CONTRACT, adapter=ADAPTER, patch=None):
    output = tmp_path/'run'
    output.mkdir()
    (output/'preflight.stdout').write_text('probe ok')
    score = output/'independent-score'
    script = scorer_script(tmp_path, raw_bytes, exit_code)
    freeze = {'argv': [sys.executable, str(script), str(score)], 'case_id': CASE, 'adapter_sha256': adapter,
              'patch_sha256': patch or json.loads(raw_bytes)['patch_sha256']}
    if contract is not None:
        freeze['result_contract'] = contract
    code = launcher.invoke_scorer(freeze, output)
    return code, json.loads((output/'RESULT.json').read_text())


@pytest.mark.parametrize('name', sorted(REAL))
def test_real_native_results_pass_launcher_validation(tmp_path, name):
    _, status, reason, exit_code = REAL[name]
    code, result = launch(tmp_path, (FIXTURES/REAL[name][0]).read_bytes(), exit_code=exit_code)
    assert code == exit_code and (result['status'], result['reason']) == (status, reason)
    assert launcher.PAIR_EXITS.get((result['status'], result['reason'])) == result['exit_code']
    assert result['score_sha256'] == launcher.digest(tmp_path/'run/independent-score/score.json')


@pytest.mark.parametrize('exit_code', [1, 2, 3])
def test_a_pass_record_with_a_failing_exit_is_not_scored(tmp_path, exit_code):
    code, result = launch(tmp_path, (FIXTURES/REAL['pass'][0]).read_bytes(), exit_code=exit_code)
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT' and code == 2


def test_a_failure_record_with_a_zero_exit_is_not_scored(tmp_path):
    code, result = launch(tmp_path, (FIXTURES/REAL['noop'][0]).read_bytes(), exit_code=0)
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


@pytest.mark.parametrize('label', sorted(BAD))
def test_tampered_native_results_are_not_scored_by_the_launcher(tmp_path, label):
    raw = mutate(real('pass'), BAD[label])
    code, result = launch(tmp_path, json.dumps(raw).encode(), exit_code=0, patch=real('pass')['patch_sha256'])
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


def test_adapter_digest_comes_from_the_freeze_not_from_the_result(tmp_path):
    code, result = launch(tmp_path, (FIXTURES/REAL['pass'][0]).read_bytes(), exit_code=0, adapter='4' * 64)
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


def test_without_the_declaration_the_native_record_is_not_accepted(tmp_path):
    code, result = launch(tmp_path, (FIXTURES/REAL['pass'][0]).read_bytes(), exit_code=0, contract=None)
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


def test_unsupported_contract_is_not_scored(tmp_path):
    code, result = launch(tmp_path, (FIXTURES/REAL['pass'][0]).read_bytes(), exit_code=0,
                          contract='contractedge.case_score.v9')
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


@pytest.mark.parametrize('status,reason,exit_code', [('PASS', 'ALL_EXPECTED_CELLS_MATCH', 0),
                                                     ('SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED', 1)])
def test_existing_route_is_unchanged_by_the_new_branch(tmp_path, status, reason, exit_code):
    legacy = {'case_id': CASE, 'patch_sha256': 'a' * 64, 'status': status, 'reason_code': reason,
              'adapter_sha256': ADAPTER}
    code, result = launch(tmp_path, json.dumps(legacy).encode(), exit_code=exit_code, contract=None)
    assert code == exit_code and (result['status'], result['reason']) == (status, reason)


def test_existing_route_still_rejects_an_inconsistent_exit(tmp_path):
    legacy = {'case_id': CASE, 'patch_sha256': 'a' * 64, 'status': 'PASS',
              'reason_code': 'ALL_EXPECTED_CELLS_MATCH', 'adapter_sha256': ADAPTER}
    code, result = launch(tmp_path, json.dumps(legacy).encode(), exit_code=1, contract=None)
    assert result['status'] == 'NOT_SCORED' and result['reason'] == 'INVALID_SCORE_RESULT'


# --- through the batch predecessor check ------------------------------------------------------

def predecessor(tmp_path, raw, scored_extra, contract, adapter=ADAPTER):
    from contractedge.dataset.benchmark import file_sha

    live, score = (tmp_path/name for name in ('live', 'score'))
    live.mkdir()
    score.mkdir()
    (score/'independent-score').mkdir()
    assets = {'adapter_sha256': adapter}
    if contract is not None:
        assets['result_contract'] = contract
    case = {'id': CASE, 'live_out': str(live), 'score_out': str(score), 'score_assets': assets}

    def write(root, name, value):
        (root/name).write_text(json.dumps(value))
    (live/'candidate.patch').write_bytes(b'')
    sha = file_sha(live/'candidate.patch')
    write(live, 'batch_preflight.json', {'batch_manifest_sha256': 'batch', 'case_id': CASE})
    write(live, 'generation_closed.json', {'closed': True, 'model_calls': 1, 'run_status': 'BudgetStop'})
    write(live, 'writer_closure.json', {'dispatch_closed': True, 'remaining': []})
    write(live, 'money.json', {'calls': [{'status': 'SETTLED'}]})
    delivery = {'patch_sha256': sha, 'status': 'EMPTY_PATCH'}
    write(live, 'delivery.json', delivery)
    write(live, 'result.json', {'delivery': delivery})
    (live/'candidate-checks').mkdir()
    (live/'candidate-checks/actions.jsonl').write_text('{"status":"UNCHANGED"}\n')
    (score/'preflight.stdout').touch()
    write(score, 'CLAIM.json', {'max_score_invocations': 1})
    write(score, 'INVOCATION.json', {'max_calls': 1, 'umask': '022', 'patch_sha256': sha,
                                     'preflight_sha256': file_sha(score/'preflight.stdout')})
    raw = {**raw, 'patch_sha256': sha, 'submitted_patch_sha256': sha}
    write(score, 'independent-score/score.json', raw)
    mapped = native.interpret(raw, contract=CONTRACT, case_id=CASE, patch_sha256=sha, adapter_sha256=ADAPTER)
    write(score, 'RESULT.json', {'status': mapped['status'], 'reason': mapped['reason_code'], 'scorer_invocations': 1,
                                 'patch_sha256': sha, 'exit_code': mapped['exit_code'],
                                 'score_sha256': file_sha(score/'independent-score/score.json'), **scored_extra})
    return case


def test_batch_predecessor_accepts_the_native_pass_and_failure(tmp_path):
    for name, sub in (('pass', 'a'), ('noop', 'b'), ('empty', 'c')):
        root = tmp_path/sub
        root.mkdir()
        ordinary_batch.require_predecessor(predecessor(root, real(name), {}, CONTRACT), 'batch')


@pytest.mark.parametrize('label', ['tampered adapter in binding', 'unknown status', 'outcome does not fit status'])
def test_batch_predecessor_rejects_tampered_native_results(tmp_path, label):
    case = predecessor(tmp_path, real('pass'), {}, CONTRACT)
    score = tmp_path/'score'
    raw = mutate(json.loads((score/'independent-score/score.json').read_text()), BAD[label])
    (score/'independent-score/score.json').write_text(json.dumps(raw))
    result = json.loads((score/'RESULT.json').read_text())
    from contractedge.dataset.benchmark import file_sha
    result['score_sha256'] = file_sha(score/'independent-score/score.json')
    (score/'RESULT.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='did not close'):
        ordinary_batch.require_predecessor(case, 'batch')


def test_batch_predecessor_rejects_an_exit_code_that_differs_from_the_record(tmp_path):
    case = predecessor(tmp_path, real('pass'), {'exit_code': 1}, CONTRACT)
    with pytest.raises(ValueError, match='did not close'):
        ordinary_batch.require_predecessor(case, 'batch')


def test_batch_predecessor_without_the_declaration_does_not_accept_a_native_record(tmp_path):
    case = predecessor(tmp_path, real('pass'), {}, None)
    with pytest.raises(ValueError, match='did not close'):
        ordinary_batch.require_predecessor(case, 'batch')


# --- permission probe view ---------------------------------------------------------------------

def test_permission_probe_view_of_the_native_adapter(tmp_path):
    release = Path(__file__).resolve().parents[1]/'release'
    sys.path.insert(0, str(release))
    try:
        import score_permission_tools as tools
    finally:
        sys.path.pop(0)
    adapter = {'case_id': CASE, 'patchable_paths': ['*.go'], 'forbidden_paths': ['go.mod'],
               'runtime_image': 'golang@sha256:' + '5' * 64, 'resources': {'cpus': 2, 'memory_bytes': 1, 'pids': 3},
               'timeouts_seconds': {'build': 1800, 'observe': 60}, 'broken_archive': 'assets/broken-source.tar.gz',
               'broken_sha256': '6' * 64, 'source_mount_mode': 'readonly'}
    path = tmp_path/'adapter.json'
    path.write_text(json.dumps(adapter))
    seen = tools.native_adapter(path)
    assert (seen.case_id, seen.image_digest, seen.timeout_seconds, seen.public_mounts, seen.source_mount_mode) == \
        (CASE, 'sha256:' + '5' * 64, 1800, (), 'readonly')
    for broken in ({'runtime_image': 'golang:latest'}, {'broken_sha256': 'x'}, {'source_mount_mode': 'rw'}):
        path.write_text(json.dumps({**adapter, **broken}))
        with pytest.raises(ValueError):
            tools.native_adapter(path)
    path.write_text(json.dumps({k: v for k, v in adapter.items() if k != 'resources'}))
    with pytest.raises(ValueError):
        tools.native_adapter(path)
