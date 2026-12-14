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


def review_edge(repo, parent, child, paths):
    tree = succession.git(repo, 'rev-parse', f'{child}^{{tree}}').decode().strip()
    return {(parent, child): (tree, frozenset(paths))}


def test_exact_review_is_opt_in_and_allows_later_metadata(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    scorer = 'system/release/native_release_score.py'
    child = advance(repo, {scorer: ['explicitly reviewed scorer']})
    descendant = advance(repo, {'system/CURRENT_STATUS.json': {'status': 'updated'}})
    monkeypatch.setattr(succession, 'REVIEWED_EDGES', review_edge(repo, parent, child, [scorer]))
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, descendant)
    assert verified_score_successor(repo, prior, descendant, succession.REVIEWED_POLICY) == ('LATER',)
    unreviewed = advance(repo, {scorer: ['unknown continuation change']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, unreviewed, succession.REVIEWED_POLICY)


def test_review_refuses_unlisted_path_or_tree(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    scorer = 'system/release/native_release_score.py'
    unrelated = 'system/release/host_admission.py'
    child = advance(repo, {scorer: ['reviewed'], unrelated: ['unknown']})
    edges = review_edge(repo, parent, child, [scorer])
    monkeypatch.setattr(succession, 'REVIEWED_EDGES', edges)
    with pytest.raises(ValueError, match='pinned release review'):
        verified_score_successor(repo, prior, child, succession.REVIEWED_POLICY)
    edges[parent, child] = ('a'*40, frozenset({scorer, unrelated}))
    with pytest.raises(ValueError, match='pinned release review'):
        verified_score_successor(repo, prior, child, succession.REVIEWED_POLICY)


def test_review_cannot_cover_prompt_or_existing_score_changes(two_releases, monkeypatch):
    repo, prior, parent, initial = two_releases
    prompt = 'system/src/contractedge/graph_repair/harness/common_entry.py'
    child = advance(repo, {prompt: ['changed']})
    edges = review_edge(repo, parent, child, [prompt])
    monkeypatch.setattr(succession, 'REVIEWED_EDGES', edges)
    with pytest.raises(ValueError, match='pinned release review'):
        verified_score_successor(repo, prior, child, succession.REVIEWED_POLICY)
    scorer = 'system/release/native_release_score.py'
    another = advance(repo, {scorer: ['changed'], LOCKS:{**initial,'BOTH':{'adapter':'changed'}}})
    edges.update(review_edge(repo, child, another, [scorer]))
    with pytest.raises(ValueError, match='previously published'):
        verified_score_successor(repo, child, another, succession.REVIEWED_POLICY)


def test_unreviewed_intermediate_edit_is_never_hidden_by_revert(two_releases):
    repo, prior, parent, _ = two_releases
    path = 'system/release/live.py'
    advance(repo, {path: ['unreviewed']})
    restored = advance(repo, {path: ['original']})
    assert verified_score_successor(repo, prior, restored) == ('LATER',)
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, parent, restored, succession.REVIEWED_POLICY)


@pytest.mark.parametrize('path', sorted(succession.REVIEW_POLICY_RUNTIME))
def test_review_cannot_silently_change_successor_protection(two_releases, path):
    repo, prior, _, _ = two_releases
    successor = advance(repo, {path: ['unknown policy change']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, successor, succession.REVIEWED_POLICY)


def test_policy_bootstrap_checks_its_parent_and_both_runtime_contents(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    (repo/succession.REVIEW_VERIFIER).write_bytes(Path(succession.__file__).read_bytes())
    guard = ['reviewed bootstrap guard']
    patched = advance(repo, {succession.ROUND_GUARD: guard})
    monkeypatch.setattr(succession, 'POLICY_BOOTSTRAP_PARENT', parent)
    monkeypatch.setattr(succession, 'POLICY_BOOTSTRAP_GUARD_SHA256', sha256(json.dumps(guard).encode()).hexdigest())
    assert verified_score_successor(repo, prior, patched, succession.REVIEWED_POLICY) == ('LATER',)
    wrong = advance(repo, {succession.ROUND_GUARD: ['replacement guard']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, wrong, succession.REVIEWED_POLICY)


def test_policy_review_updater_cannot_edit_round_guard_or_scorer(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    monkeypatch.setattr(succession, 'CONTINUATION_REVIEW_PARENT', parent)
    (repo/succession.REVIEW_VERIFIER).write_bytes(Path(succession.__file__).read_bytes())
    guard = ['same guard is required']
    altered = advance(repo, {succession.ROUND_GUARD: guard})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, altered, succession.REVIEWED_POLICY)


def test_only_the_matching_review_module_can_add_the_review(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    monkeypatch.setattr(succession, 'CONTINUATION_REVIEW_PARENT', parent)
    (repo/succession.REVIEW_VERIFIER).write_bytes(Path(succession.__file__).read_bytes())
    added = advance(repo, {'system/CURRENT_STATUS.json': ['metadata']})
    assert verified_score_successor(repo, prior, added, succession.REVIEWED_POLICY) == ('LATER',)
    later = advance(repo, {succession.REVIEW_VERIFIER: ['unrelated policy']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, later, succession.REVIEWED_POLICY)


def test_closure_paths_are_never_globally_allowlisted(two_releases):
    repo, prior, parent, _ = two_releases
    for path in ('system/release/technical_stop_continuation.py',
                 'system/release/recovery_score.py', 'system/release/live.py',
                 'system/release/run_pair.py', 'system/release/round_guard.py'):
        changed = advance(repo, {path: ['a different change']})
        with pytest.raises(ValueError, match='protected path'):
            verified_score_successor(repo, parent, changed, succession.REVIEWED_POLICY)
        parent = changed


def test_extended_binding_review_is_exact():
    parent = '59081aeee266252d4f8dca80414147985f819b37'
    child = '83565f470d34dc042488f38d822146231164582c'
    tree, paths = succession.REVIEWED_EDGES[parent, child]
    assert tree == 'b462671cd0654711a31f3d9cbf215874b7f2ddb6'
    assert (child, succession.CONTINUATION_REVIEW_PARENT) in succession.REVIEWED_EDGES
    assert paths == {
        'system/docs/development/extended-score-bind.md',
        'system/release/recovery_score.py',
        'system/release/score_admin.py',
        'system/release/technical_stop_continuation.py',
        'system/scripts/recovery_score_gate.py',
        'system/tests/test_envelope_binding.py',
    }
    assert paths <= succession.SCORE_REVIEW_SURFACE


def test_another_binding_commit_is_not_inherited(two_releases, monkeypatch):
    repo, prior, parent, _ = two_releases
    file = 'system/release/score_admin.py'
    child = advance(repo, {file: ['preflight receives the registered file map']})
    monkeypatch.setattr(succession, 'REVIEWED_EDGES', review_edge(repo, parent, child, [file]))
    assert verified_score_successor(repo, prior, child, succession.REVIEWED_POLICY) == ('LATER',)
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, prior, child)
    replacement = advance(repo, {file: ['a different binding']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, parent, replacement, succession.REVIEWED_POLICY)


def test_a_sibling_of_the_execution_commit_cannot_replace_it(two_releases):
    repo, _, parent, _ = two_releases
    sibling = commit(repo, {'system/CURRENT_STATUS.json': ['alternate branch']})
    latest = advance(repo, {'system/CURRENT_STATUS.json': ['successor']})
    merge = subprocess.check_output([
        'git', '-C', str(repo), 'commit-tree', latest+'^{tree}',
        '-p', latest, '-p', sibling, '-m', 'sibling merge',
    ], text=True).strip()
    with pytest.raises(ValueError, match='first-parent'):
        verified_score_successor(repo, sibling, merge, succession.REVIEWED_POLICY)
    assert verified_score_successor(repo, parent, merge, succession.REVIEWED_POLICY) == ()


def test_sealed_deadline_is_bound_to_the_exact_reviewed_edge():
    parent = '83565f470d34dc042488f38d822146231164582c'
    child = 'f9733ebcbcda1d8d8db5c217de379dff2e7db156'
    tree, paths = succession.REVIEWED_EDGES[parent, child]
    assert succession.CONTINUATION_REVIEW_PARENT == child
    assert tree == 'e30ade257021fdbde11b56278e1e720db7044808'
    assert paths == {
        'system/docs/development/closed-score-deadline.md',
        'system/release/technical_stop_continuation.py',
        'system/tests/test_closed_score_deadline.py',
    }
    assert paths <= succession.SCORE_REVIEW_SURFACE


def test_a_new_score_deadline_change_needs_its_own_review(two_releases, monkeypatch):
    repo, _, parent, _ = two_releases
    path = 'system/release/technical_stop_continuation.py'
    child = advance(repo, {path: ['bound timeout evidence']})
    review = review_edge(repo, parent, child, [path])
    monkeypatch.setattr(succession, 'REVIEWED_EDGES', review)
    assert verified_score_successor(repo, parent, child, succession.REVIEWED_POLICY) == ()
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, parent, child)
    replacement = advance(repo, {path: ['unreviewed deadline']})
    with pytest.raises(ValueError, match='protected path'):
        verified_score_successor(repo, parent, replacement, succession.REVIEWED_POLICY)


def test_entire_baseline_roster_has_score_and_stage_registration():
    release = Path(__file__).resolve().parents[1] / 'release'
    roster = json.loads((release/'main140_cases.json').read_bytes())['cases']
    base = json.loads((release/'cases.json').read_bytes())
    extra = json.loads((release/'main140_score_locks.json').read_bytes())
    assert len(roster) == 150
    assert not set(base) & set(extra)
    assert set(base) | set(extra) == set(roster)
    for case, registered in extra.items():
        assert registered['score_public_identity']['broken-source.tar.gz'] == roster[case]['source_sha256']
        # Legacy assets can have distinct publisher and case version labels.
        assert registered['case_version'] and registered['score_published_release']
        assert registered['score_images']
        assert 'BASELINE' in registered['resource_floors']


@pytest.mark.parametrize('case', ['RW-ALLOY-6818', 'RW-DAPR-10220', 'RW-ISTIO-2944',
                                 'RW-HAPROXY-0D540394', 'RW-HAPROXY-REDIRECT-QS-001',
                                 'RW-HAPROXY-HASH-NUMERIC-001'])
def test_third_batch_r5_direct_locks_and_measurement_evidence(case):
    release = Path(__file__).resolve().parents[1] / 'release'
    row = json.loads((release/'main140_score_locks.json').read_bytes())[case]
    data = json.loads((release/'CASE_QUALIFICATION.json').read_bytes())['cases'][case]
    proof = data['baseline_score_registration_qualification']
    assert row['case_version'] == row['score_published_release'] == data['case_version']
    assert row['case_version'] == json.loads((release/'main140_cases.json').read_bytes())['cases'][case]['release']
    assert proof['scope'] == 'BASELINE' and proof['official_score_calls'] == 0
    assert proof['rootless_permissions'] == proof['synthetic_public_delivery'] == 'PASSED'
    assert proof['engineering_reference_count'] == 1 and proof['engineering_reference_result'] == 'PASS'
    for k in ('engineering_closure_sha256', 'engineering_score_receipt_sha256'):
        assert len(proof[k]) == 64 and len(bytes.fromhex(proof[k])) == 32
    lock = row['score_admin_lock']
    assert lock['entry'] == 'native_release_score.py' and lock['scorer_timeout_seconds'] == 3600
    mapping = lock['evaluation']
    assert mapping[f'native-release-routes/{case}.json'] == row['score_identity']['adapter_sha256']
    folder = f'R5/{case}/native/'
    assert folder+'NATIVE.json' in mapping
    assert list(mapping.values()).count(data['public_broken_sha256']) == 1
    assert len(mapping) == (6 if case == 'RW-DAPR-10220' else 8)
    assert all(not Path(name).is_absolute() and '..' not in Path(name).parts and
               not name.endswith('.patch') and len(bytes.fromhex(value)) == 32
               for name, value in mapping.items())
    assert set(row['resource_floors']) == {'BASELINE'}
    phases = row['resource_floors']['BASELINE']
    for phase in ('live_required_free', 'sealed_retained', 'score_required_free', 'post_score_retained'):
        assert all(type(phases[phase][k]) is int and phases[phase][k] > 0 for k in ('bytes', 'inodes'))
    assert phases['score_required_free']['bytes'] >= 8 * 1024**3
