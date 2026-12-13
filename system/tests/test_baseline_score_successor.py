"""Verify a BASELINE score-only transition using actual Git snapshots."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

spec = importlib.util.spec_from_file_location(
    'baseline_score_successor', Path(__file__).resolve().parents[1] / 'release/baseline_score_successor.py')
succession = importlib.util.module_from_spec(spec)
spec.loader.exec_module(succession)
LOCKS, ROSTER = succession.LOCKS, succession.ROSTER
verified_score_successor = succession.verified_score_successor


def commit(repo, values):
    for name, value in values.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
    subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
    return subprocess.check_output(['git', '-C', str(repo), 'commit-tree',
                                    subprocess.check_output(['git', '-C', str(repo), 'write-tree'], text=True).strip(),
                                    '-m', 'qualification fixture',
                                    *(['-p', (repo/'.git/refs/heads/fixture').read_text().strip()]
                                      if (repo/'.git/refs/heads/fixture').exists() else [])], text=True).strip()


def advance(repo, values):
    result = commit(repo, values)
    subprocess.run(['git','-C',str(repo),'update-ref','refs/heads/fixture',result],check=True)
    return result


@pytest.fixture
def two_releases(tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_AUTHOR_NAME','qualification')
    monkeypatch.setenv('GIT_AUTHOR_EMAIL','qualification@example.invalid')
    monkeypatch.setenv('GIT_COMMITTER_NAME','qualification')
    monkeypatch.setenv('GIT_COMMITTER_EMAIL','qualification@example.invalid')
    subprocess.run(['git', '-C', str(tmp_path), 'init', '-q'], check=True)
    initial={'BOTH': {'source':'old', 'adapter': 'old'}}
    added = {**initial,'LATER':{'source':'new','adapter':'new'}}
    prior=advance(tmp_path,{LOCKS:initial,ROSTER:{'cases':{'BOTH':{},'LATER':{}}},
                           'system/release/live.py':['original'],succession.PERMISSION_PROBE:['initial probe']})
    successor=advance(tmp_path,{LOCKS:added})
    return tmp_path,prior,successor,added


def test_capsule_accepts_only_additions(two_releases):
    repo, prior, successor, _ = two_releases
    assert verified_score_successor(repo,prior,successor)==('LATER',)
    with pytest.raises(ValueError,match='history'):
        verified_score_successor(repo,successor,prior)


@pytest.mark.parametrize(('change','reason'), [
    ({'system/release/live.py':['modified']}, 'protected path'),
    ({succession.PERMISSION_PROBE:['arbitrary probe edit']}, 'protected path'),
    ({'system/src/contractedge/model/provider.py':['modified']}, 'protected path'),
    ({LOCKS:{'BOTH':{'adapter':'changed'},'LATER':{'adapter':'new'}}}, 'previously published'),
    ({LOCKS:{'LATER':{'adapter':'new'}}}, 'previously published'),
    ({LOCKS:{'BOTH':{'source':'old','adapter':'old'},'NOT-IN-ROSTER':{'adapter':'bad'}}}, 'outside the pinned roster'),
])
def test_rejects_changed_contract(two_releases, change, reason):
    repo, prior, _, _ = two_releases
    candidate=advance(repo,change)
    with pytest.raises(ValueError, match=reason):
        verified_score_successor(repo,prior,candidate)



def test_known_score_probe_change_is_a_digest_pair(two_releases, monkeypatch):
    repo, prior, _, _ = two_releases
    patched = advance(repo, {succession.PERMISSION_PROBE: ['reviewed successor fixture']})
    fingerprints = tuple(sha256(succession.git(repo,'show',f'{oid}:{succession.PERMISSION_PROBE}')).hexdigest()
                         for oid in (prior, patched))
    monkeypatch.setattr(succession, 'HELM_SHELL_PROBE_UPDATE', fingerprints)
    assert verified_score_successor(repo,prior,patched) == ('LATER',)


def test_legacy_broken_mode_probe_requires_a_reviewed_endpoint_pair(two_releases, monkeypatch):
    repo, prior, _, _ = two_releases
    helm = advance(repo, {succession.PERMISSION_PROBE: ['earlier accepted Helm probe fixture']})
    legacy = advance(repo, {succession.PERMISSION_PROBE: ['reviewed legacy mode fixture']})
    future = advance(repo, {succession.PERMISSION_PROBE: ['future unreviewed fixture']})

    def script_hash(oid):
        return sha256(succession.git(repo, 'show', f'{oid}:{succession.PERMISSION_PROBE}')).hexdigest()

    monkeypatch.setattr(succession, 'HELM_SHELL_PROBE_UPDATE', (script_hash(prior), script_hash(helm)))
    monkeypatch.setattr(succession, 'LEGACY_BROKEN_MODE_PROBE_SHA256', script_hash(legacy))
    assert verified_score_successor(repo, prior, legacy) == ('LATER',)
    assert verified_score_successor(repo, helm, legacy) == ()
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, legacy, future)
