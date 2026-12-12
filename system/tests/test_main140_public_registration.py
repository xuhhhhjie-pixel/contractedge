import hashlib
import json
from pathlib import Path
import sys

import pytest

from contractedge.graph_repair.harness import common_entry

RELEASE = Path(__file__).resolve().parents[1] / 'release'
sys.path.insert(0, str(RELEASE))


def test_release_registry_includes_every_pinned_member():
    import live

    registered = live.case_index()
    assert len(registered) == 150
    assert 'RW-TEMPO-6509' in registered
    assert len({row['track'] for row in registered.values() if 'track' in row}) == 5


def test_inline_bridge_keeps_declared_offline_scenario(tmp_path):
    env = {'schema_version': 'contractedge.public_execution.v1', 'network': 'none',
           'scenarios': [{'name': 'public-bridge', 'argv': ['sh', '/work/.contractedge-deps/bridge/run.sh']}]}
    env_body = json.dumps(env).encode()
    (tmp_path / 'environment.json').write_bytes(env_body)
    task_body = b'requirement: Public task\n'
    (tmp_path / 'task.yaml').write_bytes(task_body)
    files = {name: hashlib.sha256(body).hexdigest()
             for name, body in [('environment.json', env_body), ('task.yaml', task_body)]}
    binding = {'kind': 'published-bridge', 'environment_sha256': files['environment.json'],
               'scenario': 'public-bridge'}
    task = {'execution_config': 'environment.json', 'requirement': 'Public task'}
    manifest = {'files': list(files), 'file_sha256': files}
    assert common_entry.published_task_inputs(tmp_path, manifest, task, binding)[:3] == (
        'task.yaml', 'Public task', task_body)
    with pytest.raises(ValueError, match='exact'):
        common_entry.published_task_inputs(tmp_path, manifest, task, {**binding, 'scenario': 'different'})
    with pytest.raises(ValueError, match='runner'):
        common_entry.published_task_inputs(tmp_path, manifest,
                                           {**task, 'public_self_check_runner': 'dedicated'}, binding)


    inline = {'requirement': 'Public task'}
    assert common_entry.published_task_inputs(tmp_path, manifest, inline, binding)[1] == 'Public task'
    with pytest.raises(ValueError, match='environment'):
        common_entry.published_task_inputs(tmp_path, manifest,
                                           {**inline, 'execution_contract': 'other.json'}, binding)


def test_case_without_score_lock_fails_before_preparation(tmp_path, monkeypatch):
    import live

    lock = tmp_path / 'unregistered_cases.json'
    lock.write_text('{}')
    monkeypatch.setattr(live, 'SCORE_LOCK', lock)
    batch = tmp_path / 'unbound'
    with pytest.raises(ValueError, match='scoring and phase-resource lock'):
        live.prepare_batch(tmp_path, batch, ['CRI-O-7954'], 1, tmp_path, 'pairs')
    assert not batch.exists()


def test_main_public_staging_preserves_path_and_identity(tmp_path, monkeypatch):
    import stage_benchmark

    public = tmp_path / 'public'
    public.mkdir()
    (public / 'source.tar.gz').write_bytes(b'public source fixture')
    (public / 'task.yaml').write_bytes(b'requirement: public task')
    files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in public.iterdir()}
    manifest = {'case_id': 'FIXTURE', 'files': list(files), 'file_sha256': files,
                'source_sha256': files['source.tar.gz']}
    (public / 'manifest.json').write_text(json.dumps(manifest))
    pin = {'track': 'R5', 'task_manifest_sha256': common_entry.file_sha(public/'manifest.json'),
           'source_sha256': manifest['source_sha256']}
    monkeypatch.setattr(stage_benchmark, 'case_index', lambda: {'FIXTURE': pin})
    target = stage_benchmark.stage(tmp_path, 'FIXTURE', public)
    assert (target/'task/task.yaml').read_bytes() == (public/'task.yaml').read_bytes()
    assert (target/'manifest.jsonl').read_bytes() == stage_benchmark.member_wire('FIXTURE', pin)
    with pytest.raises(FileExistsError):
        stage_benchmark.stage(tmp_path, 'FIXTURE', public)
    (public/'task.yaml').write_bytes(b'modified')
    with pytest.raises(ValueError, match='hash mismatch'):
        stage_benchmark.stage(tmp_path, 'FIXTURE', public)
