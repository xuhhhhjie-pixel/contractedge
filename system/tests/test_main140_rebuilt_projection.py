import hashlib
import json

import pytest

from contractedge.execution.rebuilt_public import project


def test_rebuilt_projection_keeps_archive_and_public_identity(tmp_path):
    public = tmp_path / 'manifest.json'
    public.write_text(json.dumps({
        'case_id': 'fixture', 'network': 'none', 'runtime_image': 'go@sha256:' + 'a'*64,
        'source_tree_sha256': 'b'*64, 'editable_paths': ['pkg/fixture.go'],
        'entrypoint': ['sh','/work/.contractedge-deps/measurement/entry.sh','1'],
        'dependencies': [{'asset': 'gomod.tar.gz', 'sha256': 'c'*64}],
        'files': {'source.tar.gz': 'd'*64, 'requirement.md': 'e'*64,
                  'measurement/entry.sh': 'f'*64},
    }))
    digest = hashlib.sha256(public.read_bytes()).hexdigest()
    pin = {'case_id': 'fixture', 'task_manifest_sha256': digest,
           'source_sha256': 'd'*64, 'timeout_seconds': 1200,
           'resources': {'cpus': 2, 'memory_bytes': 6442450944, 'pids': 512}}
    result = project(public, pin)
    assert result['task']['requirement_file'] == 'requirement.md'
    assert result['runtime']['scenarios'][0]['argv'][-1] == '1'
    assert result['files']['source.tar.gz'] == 'd'*64
    assert result['runtime']['source_tree_sha256'] == 'b'*64
    assert result['files']['original-public-manifest.json'] == digest
    assert result['files']['dependencies/gomod.tar.gz'] == 'c'*64
    with pytest.raises(ValueError, match='identity'):
        project(public, {**pin, 'source_sha256': 'f'*64})
