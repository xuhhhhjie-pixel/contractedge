import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import native_release_score as entry


DELEGATE = '''import argparse
import hashlib
import json
from pathlib import Path
import sys

parser = argparse.ArgumentParser()
parser.add_argument('--patch', type=Path)
parser.add_argument('--output', type=Path)
args = parser.parse_args()
case = 'NATIVE-FIXTURE'
patch = hashlib.sha256(args.patch.read_bytes()).hexdigest()
if {directory!r}:
    args.output.mkdir()
    output = args.output / 'score.json'
else:
    output = args.output
output.write_text(json.dumps({{'case_id': case, 'patch_sha256': patch,
    'status': {status!r}, 'reason_code': {reason!r}, 'schema_version': 'fixture.v1',
    'protocol_binding': {{'adapter_sha256': {adapter!r}}}}}))
raise SystemExit({exit_code!r})
'''


def seal(path, relative):
    return {'path': relative, 'sha256': entry.file_sha(path / relative)}


@pytest.mark.parametrize('kind,status,expected_exit', [
    ('directory', 'PASS', 0),
    ('file', 'SEMANTIC_FAIL', 1),
    ('directory', 'BUILD_FAIL', 1),
    ('directory', 'INFRA_ERROR', 2),
])
def test_preserves_native_status_with_common_score_exit(tmp_path, kind, status, expected_exit):
    (tmp_path / 'adapter.json').write_text('{}')
    (tmp_path / 'broken.tar.gz').write_bytes(b'published Broken')
    patch = tmp_path / 'candidate.patch'
    patch.write_bytes(b'candidate bytes')
    adapter = seal(tmp_path, 'adapter.json')
    original_exit = 3 if status == 'INFRA_ERROR' else 0
    runner = tmp_path / 'runner.py'
    runner.write_text(DELEGATE.format(directory=kind == 'directory', status=status,
                                      reason='BOUND_NATIVE_REASON', adapter=adapter['sha256'],
                                      exit_code=original_exit))
    manifest = tmp_path / 'native-release-routes' / 'NATIVE-FIXTURE.json'
    manifest.parent.mkdir()
    route = {'schema_version': entry.ROUTE_SCHEMA, 'case_id': 'NATIVE-FIXTURE',
             'broken': seal(tmp_path, 'broken.tar.gz'), 'native_adapter': adapter,
             'runner': seal(tmp_path, 'runner.py'), 'output_kind': kind, 'timeout_seconds': 15,
             'result': {'schema_version': 'fixture.v1',
                        'bindings': {'case_id': 'case', 'patch_sha256': 'patch',
                                     'protocol_binding.adapter_sha256': 'adapter'},
                        'statuses': {status: {'reason_codes': ['BOUND_NATIVE_REASON'],
                                              'exit_codes': [original_exit]}}}}
    manifest.write_text(json.dumps(route))
    out = tmp_path / 'score'
    assert entry.run(tmp_path, 'NATIVE-FIXTURE', patch, out) == expected_exit
    result = json.loads((out / 'score.json').read_bytes())
    raw = out / ('native/score.json' if kind == 'directory' else 'native-score.json')
    assert result['status'] == status
    assert result['adapter_sha256'] == entry.file_sha(manifest)
    assert result['native_score_sha256'] == entry.file_sha(raw)
    assert result['native_exit_code'] == original_exit

    with pytest.raises(FileExistsError):
        entry.run(tmp_path, 'NATIVE-FIXTURE', patch, out)
    route['runner']['sha256'] = '0' * 64
    manifest.write_text(json.dumps(route))
    with pytest.raises(ValueError, match='digest mismatch'):
        entry.run(tmp_path, 'NATIVE-FIXTURE', patch, tmp_path / 'wrong-digest')


@pytest.mark.parametrize('changes,exit_code', [
    ({'case_id': 'ANOTHER-FIXTURE'}, 0),
    ({'patch_sha256': 'wrong'}, 0),
    ({'adapter_sha256': 'wrong'}, 0),
    ({'source_sha256': 'wrong'}, 0),
    ({'reason_code': 'UNKNOWN'}, 0),
    ({'passed': False}, 0),
    ({'status': []}, 0),
    ({}, 1),
])
def test_result_mismatches_cannot_become_pass(changes, exit_code):
    identities = {'case': 'NATIVE-FIXTURE', 'patch': 'p', 'adapter': 'a', 'broken': 'b'}
    bindings = {'case_id': 'case', 'patch_sha256': 'patch', 'adapter_sha256': 'adapter',
                'source_sha256': 'broken'}
    raw = {'case_id': 'NATIVE-FIXTURE', 'patch_sha256': 'p', 'adapter_sha256': 'a',
           'source_sha256': 'b', 'status': 'PASS', 'reason_code': None, **changes}
    contract = {'schema_version': None, 'bindings': bindings,
                'statuses': {'PASS': {'exit_codes': [0], 'reason_codes': [None]}}}
    with pytest.raises(ValueError):
        entry.interpret(raw, contract, identities=identities, returncode=exit_code)


def test_timeout_closes_native_process_group(tmp_path):
    target = tmp_path / 'after-wait'
    shell = ('import subprocess,sys,time; '
             'subprocess.Popen([sys.executable, "-c", '
             '"import pathlib,time,sys; time.sleep(2); pathlib.Path(sys.argv[1]).touch()", sys.argv[1]]); '
             'time.sleep(30)')
    with pytest.raises(subprocess.TimeoutExpired):
        entry.run_native([sys.executable, '-c', shell, str(target)], timeout=1)
    assert not target.exists()


def test_symlink_and_fifo_results_fail_without_blocking(tmp_path):
    (tmp_path / 'actual').write_text('{}')
    (tmp_path / 'link').symlink_to('actual')
    with pytest.raises(OSError):
        entry.read_regular_result(tmp_path / 'link')
    import os
    os.mkfifo(tmp_path / 'fifo')
    with pytest.raises(ValueError, match='regular file'):
        entry.read_regular_result(tmp_path / 'fifo')


def test_managed_closure_requires_complete_owned_container_receipts(tmp_path):
    target, out = tmp_path/'native', tmp_path/'out'
    target.mkdir()
    out.mkdir()
    state = target/'owned-container-fixture.json'
    state.write_text('{}')
    tool = tmp_path/'cleanup.py'
    tool.write_text(f'print({json.dumps(json.dumps({"reports":[], "failures":[]}))})')
    with pytest.raises(ValueError, match='closure'):
        entry.verify_managed_cleanup(tool, target, out)
    other = tmp_path/'other'
    other.mkdir()
    records = [{'state': str(state), 'status':'ALREADY_REMOVED'}]
    tool.write_text(f'print({json.dumps(json.dumps({"reports": records, "failures": []}))})')
    assert entry.verify_managed_cleanup(tool, target, other) == records


def test_named_native_runtime_checks_patch_bound_evidence(tmp_path, monkeypatch):
    prefix = 'published-'
    name = prefix + 'f'*32
    evidence = tmp_path / ('evidence-' + name)
    evidence.mkdir()
    patch = evidence/'candidate.patch'
    patch.write_bytes(b'bound patch')
    calls = []
    def docker(argv, **kwargs):
        calls.append(argv)
        return ''
    monkeypatch.setattr(entry.subprocess,'check_output',docker)
    closure = entry.named_runtime_closure(tmp_path,prefix,entry.file_sha(patch))
    assert closure == [{'run_id':name, 'evidence_dir':str(evidence), 'closed':True,'removed_after_delegate':False}]
    assert calls == [['docker','ps','-aq','--no-trunc','--filter',f'name=^/{name}$']]
    with pytest.raises(ValueError, match='submitted patch'):
        entry.named_runtime_closure(tmp_path,prefix,'a'*64)
    assert len(calls)==1
