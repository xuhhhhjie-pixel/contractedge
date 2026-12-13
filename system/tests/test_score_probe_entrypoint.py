"""Regression for digest-pinned scorer images with their own CLI ENTRYPOINT."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest


@pytest.fixture
def probe(monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / 'scripts'
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location('score_preflight_probe', scripts/'supplemental_score_preflight.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_override_only_for_the_permission_probe(tmp_path, probe):
    adapter = SimpleNamespace(image='helm', image_digest='sha256:'+'a'*64)
    command = ['sh','-c','test -r /work/source']
    old_prefix = ['docker','run','--read-only','--network=none','--user=1000:1000']
    image = f'{adapter.image}@{adapter.image_digest}'
    ordinary = [*old_prefix,image,*command]
    isolation = SimpleNamespace(build_candidate_docker_argv=lambda *a,**kw: ordinary)
    fixed = probe.permission_probe_argv(isolation,adapter,tmp_path,command,uid=1000,gid=1000)
    assert ordinary==[*old_prefix,image,*command]
    assert fixed==[*old_prefix,'--entrypoint=/bin/sh',image,*command[1:]]


@pytest.mark.skipif(os.environ.get('CE_TEST_HELM_SCORE_PROBE')!='1', reason='local frozen Helm image')
def test_helm_cli_image_can_run_the_read_only_probe(tmp_path, probe):
    image = 'alpine/helm@sha256:76c375eed56144c68d6197c55bc5a4552fb42002190b796729901cbab3ae6e51'
    name, digest = image.split('@')
    fixture = tmp_path/'source'
    fixture.write_text('synthetic content\n')
    tmp_path.chmod(0o755)
    command=['sh','-c',probe.PROBE,'probe','/work/source']
    options=['docker','run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
             '--security-opt=no-new-privileges',f'--user={os.getuid()}:{os.getgid()}',
             f'--mount=type=bind,src={tmp_path},dst=/work,readonly']
    old=[*options,image,*command]
    failed=subprocess.run(old,capture_output=True,text=True,timeout=20)
    assert failed.returncode and 'unknown command "sh" for "helm"' in failed.stderr
    adapter=SimpleNamespace(image=name,image_digest=digest)
    isolation=SimpleNamespace(build_candidate_docker_argv=lambda *a,**kw: old)
    new=probe.permission_probe_argv(isolation,adapter,tmp_path,command)
    actual=subprocess.run(new,capture_output=True,text=True,check=True,timeout=20)
    assert 'SHA ' in actual.stdout and '/work/source' in actual.stdout


def test_verify_legacy_locked_broken_directory_modes(tmp_path, probe):
    source = tmp_path/'source'
    files = source/'package'
    files.mkdir(parents=True)
    files.chmod(0o755)
    script = files/'build.sh'
    script.write_text('#!/bin/sh\n')
    script.chmod(0o755)
    expected = probe.inventory(source)
    archive = tmp_path/'signed.tar'
    with tarfile.open(archive,'w') as handle:
        handle.add(script, arcname='checkout/package/build.sh')
    executor = SimpleNamespace(source_tree_sha256=probe.source_tree_sha)
    canonical = executor.source_tree_sha256(source)
    assert probe.verify_registered_broken_source(source, expected, canonical, executor, tmp_path, archive) == (
        canonical, 'canonical-022')
    files.chmod(0o775)
    legacy = executor.source_tree_sha256(source)
    files.chmod(0o755)
    assert probe.verify_registered_broken_source(source, expected, legacy, executor, tmp_path, archive) == (
        canonical, 'legacy-002-directory-projection')
    assert probe.inventory(source) == expected
    with tarfile.open(archive, 'a') as handle:
        handle.add(files, arcname='checkout/package', recursive=False)
    with pytest.raises(ValueError, match='physical SHA mismatch'):
        probe.verify_registered_broken_source(source, expected, legacy, executor, tmp_path, archive)


def test_legacy_locked_broken_does_not_accept_file_or_directory_drift(tmp_path, probe):
    source = tmp_path/'source'
    files = source/'package'
    files.mkdir(parents=True)
    files.chmod(0o755)
    script = files/'build.sh'
    script.write_text('#!/bin/sh\n')
    script.chmod(0o644)
    expected = probe.inventory(source)
    archive = tmp_path/'signed.tar'
    with tarfile.open(archive,'w') as handle:
        handle.add(script, arcname='checkout/package/build.sh')
    executor = SimpleNamespace(source_tree_sha256=probe.source_tree_sha)
    files.chmod(0o775)
    script.chmod(0o664)
    unbound_file_projection = executor.source_tree_sha256(source)
    files.chmod(0o755)
    script.chmod(0o644)
    with pytest.raises(ValueError, match='physical SHA mismatch'):
        probe.verify_registered_broken_source(source, expected, unbound_file_projection, executor, tmp_path, archive)
    files.chmod(0o775)
    with pytest.raises(ValueError, match='signed and normalized Broken'):
        probe.verify_registered_broken_source(source, expected, unbound_file_projection, executor, tmp_path, archive)


def test_permission_probe_accepts_consistent_pinned_image_and_rejects_conflicts(probe, tmp_path):
    digest = 'sha256:' + 'a'*64
    command = ['sh', '-c', 'true']
    for supplied in (digest, 'sha256:' + 'b'*64):
        adapter = SimpleNamespace(image='golang@'+supplied, image_digest=digest)
        built = ['docker', 'run', f'{adapter.image}@{digest}', *command]
        isolation = SimpleNamespace(build_candidate_docker_argv=lambda *a, **kw: built)
        if supplied == digest:
            assert probe.permission_probe_argv(isolation, adapter, tmp_path, command)[3] == 'golang@'+digest
            assert built[2].count('@') == 2
        else:
            with pytest.raises(ValueError, match='Conflicting'):
                probe.permission_probe_argv(isolation, adapter, tmp_path, command)
