"""Regression for digest-pinned scorer images with their own CLI ENTRYPOINT."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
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
