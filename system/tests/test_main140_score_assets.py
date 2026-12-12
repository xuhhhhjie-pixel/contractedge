from pathlib import Path
import sys

import pytest

system = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(system/'release'), str(system/'scripts')]
from bind_score_assets import indexed_asset


def test_registered_adapter_is_selected_by_unique_digest_not_basename(tmp_path):
    legacy = tmp_path/'adapter-v2.json'
    current = tmp_path/'adapter-v3-readonly.json'
    files = {legacy: 'legacy', current: 'current'}
    assert indexed_asset(files, 'current') == current
    with pytest.raises(ValueError, match='unique'):
        indexed_asset({**files, tmp_path/'shadow.json': 'current'}, 'current')


def test_published_writable_mount_is_pinned_and_separate_from_sources():
    from benchmark_index import valid_published_mounts

    mount = {'archive':'empty-runtime.tar.gz','sha256':'a'*64,
             'target':'/work/.contractedge-deps/runtime-cache','writable':True}
    files = {mount['archive']:mount['sha256']}
    assert valid_published_mounts([mount], files)
    assert not valid_published_mounts([mount], {})
    assert not valid_published_mounts([{**mount,'target':'/work'}], files)
    assert not valid_published_mounts([mount,{**mount,'writable':False}], files)


def test_fusion_pair_paid_preflight_recognizes_the_same_bound_runtime_mount(tmp_path, monkeypatch):
    from contractedge.graph_repair.harness import common_entry
    from contractedge.dataset.benchmark import file_sha

    index = tmp_path/'manifest.jsonl'
    index.write_text('fixture')
    monkeypatch.setattr(common_entry, 'tool_identity', lambda root: 'implementation')
    profile = {'case': {'public_manifest_sha256':file_sha(index)}, 'tools': {'public_seconds':1200},
               'fusion_pair': {'implementation_sha256':'implementation'}}
    mount = {'archive':'empty-runtime.tar.gz','sha256':'d'*64,
             'target':'/work/.contractedge-deps/runtime-cache','writable':True}
    manifest = {'files': [], 'file_sha256': {mount['archive']:mount['sha256']}}
    runtime = {'platform':'linux/amd64','runtime_image':'go@sha256:'+'a'*64,
               'timeout_seconds':1200,'public_mounts':[mount]}
    common_entry.verify_paid_build_inputs(profile,tmp_path,tmp_path,manifest,runtime)
    profile.pop('fusion_pair')
    profile['implementation_sha256']='implementation'
    with pytest.raises(ValueError, match='dependencies'):
        common_entry.verify_paid_build_inputs(profile,tmp_path,tmp_path,manifest,runtime)


def test_formal_score_registration_snapshot_accepts_unrelated_qualification(tmp_path, monkeypatch):
    import json
    import live

    registry = tmp_path/'global-score-lock.json'
    approved = {'case-a': {'score_identity': {'adapter_sha256':'a'*64}}}
    registry.write_text(json.dumps(approved))
    monkeypatch.setattr(live,'SCORE_LOCK',registry)
    snapshot = tmp_path/'score-registration-snapshot.json'
    live.write(snapshot,live.selected_score_registrations({'case-a'}))
    registry.write_text(json.dumps({**approved,'case-b':{'newly_qualified':True}}))
    live.verify_selected_score_registrations(snapshot)
    registry.write_text(json.dumps({'case-a': {'score_identity': {'adapter_sha256':'b'*64}}}))
    with pytest.raises(ValueError,match='registration changed'):
        live.verify_selected_score_registrations(snapshot)


def test_helm_build_relocates_its_binary_without_making_source_writable(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.execution import published_build_compat as public_build

    env = tmp_path/'environment.json'
    env.write_text('registered environment')
    monkeypatch.setattr(public_build,'HELM_ENVIRONMENT_SHA256',file_sha(env))
    assert public_build.build_environment('R3-HELM-9175',env) == ['--env=GOFLAGS=-o=/tmp/contractedge-helm']
    assert public_build.build_environment('other-case',env) == []
    env.write_text('edited environment')
    with pytest.raises(ValueError,match='Helm build environment differs'):
        public_build.build_environment('R3-HELM-9175',env)


def test_permission_probe_only_grants_write_to_disposable_registered_scratch(tmp_path):
    from types import SimpleNamespace
    from supplemental_score_preflight import stage_probe_mounts

    adapter=SimpleNamespace(adapter_path=tmp_path/'adapter.json', public_mounts=[
        {'archive':'setup.tar.gz','sha256':'a'*64,'target':'/work/.contractedge-deps/setup'},
        {'archive':'scratch.tar.gz','sha256':'b'*64,'target':'/work/.contractedge-deps/runtime','writable':True}])

    def extract(archive, dest, digest):
        dest.mkdir()
        (dest/'file').write_text(archive.name)
        return dest

    read_only, writable=stage_probe_mounts(adapter, SimpleNamespace(safe_extract_archive=extract), tmp_path)
    assert read_only[0][0].joinpath('file').stat().st_mode & 0o002 == 0
    assert writable[0][0].joinpath('file').stat().st_mode & 0o002
    adapter.public_mounts[1]['target']='/work/private'
    with pytest.raises(ValueError,match='writable dependency'):
        stage_probe_mounts(adapter,SimpleNamespace(safe_extract_archive=extract),tmp_path)



def test_case_with_baseline_only_lock_refuses_formal_research_arm(tmp_path, monkeypatch):
    import live

    config = {'resource_floors': {'BASELINE': {}}}
    monkeypatch.setattr(live, 'case_assets', lambda *args: (config, {}, tmp_path, {}, '', '', {}))
    with pytest.raises(ValueError, match='phase-resource lock for RESEARCH'):
        live.render_configs(tmp_path, tmp_path, 'case-a', 'RESEARCH', 'case-a.RESEARCH', '0')
