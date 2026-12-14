"""Prove that a newer BASELINE round preserves its predecessors' release contract."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

POLICY = 'append-only-score-registrations-v1'
REVIEWED_POLICY = 'reviewed-score-transitions-v1'
POLICIES = frozenset({POLICY, REVIEWED_POLICY})
LOCKS = 'system/release/main140_score_locks.json'
ROSTER = 'system/release/main140_cases.json'
PERMISSION_PROBE = 'system/scripts/supplemental_score_preflight.py'
HELM_SHELL_PROBE_UPDATE = (
    '7f3d852cccd6aa6705478ae9f8ffcb1cf88b1e0bc010ddfa73092e848bcba549',
    'ca927f1618529e9b0f850b9a319b22cd3aeb469831ef1d40202fb6bf38ad5244',
)

LEGACY_BROKEN_MODE_PROBE_SHA256 = 'd2a8adfd5761da845686dc32f70e991e042b619ed034cb84e1ddb23a761799b2'

# A versioned transition needs its own review if runtime, prompt, provider,
# score interpretation, or authorization code changes beyond this bridge.
RELEASE_METADATA = frozenset({
    LOCKS,
    '.github/workflows/development.yml',
    'system/CURRENT_STATUS.json',
    'system/release/CASE_QUALIFICATION.json',
    'system/release/DEVELOP_SYSTEM_SHA256SUMS',
    'system/release/SHA256SUMS',
})
COMPATIBILITY_FILES = frozenset({
    'system/release/baseline_score_successor.py',
    'system/release/round_guard.py',
    'system/docs/development/baseline-score-successors.md',
    'system/tests/test_baseline_score_successor.py',
    'system/tests/test_score_probe_entrypoint.py',
})

REVIEW_VERIFIER = 'system/release/baseline_score_successor.py'
ROUND_GUARD = 'system/release/round_guard.py'
POLICY_BOOTSTRAP_PARENT = '33dca04b2cfc5f0dd0aaec9e52b2d3cf1b621bf5'
POLICY_BOOTSTRAP_GUARD_SHA256 = '9bf91615e733b8ef1c352029c5ca481ca1b06ddc038f04b92bb1748cc205a672'
REVIEW_POLICY_RUNTIME = frozenset({REVIEW_VERIFIER, ROUND_GUARD})


# The review names the ordinary merge's first parent, commit and resulting tree.
# The protected path set is exact. Whole tree verification also pins modes, additions and deletions.
CONTINUATION_REVIEW_PARENT = 'f9733ebcbcda1d8d8db5c217de379dff2e7db156'
REVIEWED_EDGES = {
    ('83565f470d34dc042488f38d822146231164582c',
     'f9733ebcbcda1d8d8db5c217de379dff2e7db156'): (
        'e30ade257021fdbde11b56278e1e720db7044808',
        frozenset({
            'system/docs/development/closed-score-deadline.md',
            'system/release/technical_stop_continuation.py',
            'system/tests/test_closed_score_deadline.py',
        }),
    ),
    ('59081aeee266252d4f8dca80414147985f819b37',
     '83565f470d34dc042488f38d822146231164582c'): (
        'b462671cd0654711a31f3d9cbf215874b7f2ddb6',
        frozenset({
            'system/docs/development/extended-score-bind.md',
            'system/release/recovery_score.py',
            'system/release/score_admin.py',
            'system/release/technical_stop_continuation.py',
            'system/scripts/recovery_score_gate.py',
            'system/tests/test_envelope_binding.py',
        }),
    ),
    ('33dca04b2cfc5f0dd0aaec9e52b2d3cf1b621bf5',
     'b39b799a5907b1fd42fcd5c0689298a9560bfeb5'): (
        '988f4f01a54215b00d97064873393482c88b30c5',
        frozenset({
            'system/release/baseline_score_successor.py',
            'system/release/round_guard.py',
        }),
    ),
    ('14dbec9fdef3bfdd863fca755878f5d5f7173e37',
     'ae1f14c9cff5f64e166c6d468309b918abbfbe7c'): (
        '81ca8e5b08fc1011a9af0f9143a11e8e5ad2d224',
        frozenset({
            'system/docs/development/scored-build-stop.md',
            'system/release/technical_stop_continuation.py',
            'system/tests/test_scored_build_stop.py',
        }),
    ),
    ('ae1f14c9cff5f64e166c6d468309b918abbfbe7c',
     'bb104136d8b847a32d175f4fb9422dac2085fe15'): (
        '6c491f83c123fdc22ab7caa9d6bc9c425098add9',
        frozenset({
            'system/docs/development/tool-timeout-first-score.md',
            'system/release/recovery_score.py',
            'system/release/review_preflight_score_recovery.py',
            'system/release/technical_stop_continuation.py',
            'system/scripts/recovery_score_gate.py',
            'system/tests/test_tool_timeout_first_score.py',
        }),
    ),
    ('bb104136d8b847a32d175f4fb9422dac2085fe15',
     '59081aeee266252d4f8dca80414147985f819b37'): (
        'a868dfd09f37d5fb88381257002e186db015d38b',
        frozenset({
            'system/docs/development/explicit-only-closure.md',
            'system/release/live.py',
            'system/release/round_guard.py',
            'system/release/run_pair.py',
            'system/release/technical_stop_continuation.py',
            'system/tests/test_explicit_only_closure.py',
        }),
    ),
    ('02261d73a236f1af7c334820fb158b9a8b86c7fe',
     '73ce0ae302b9a9c3c61fc2e64c43460fa21b9a1d'): (
        '050be2ef15cdf7fd2e476bb0caebb46c36425724',
        frozenset({
            'system/docs/development/pulumi-score-time-envelope.md',
            'system/release/bind_score_assets.py',
            'system/release/native_release_score.py',
            'system/release/score_time_envelope.py',
            'system/scripts/supplemental_score_launch.py',
            'system/tests/test_score_time_envelope.py',
        }),
    ),
    ('73ce0ae302b9a9c3c61fc2e64c43460fa21b9a1d',
     '33dca04b2cfc5f0dd0aaec9e52b2d3cf1b621bf5'): (
        '4b3a6a4b8a779abec1b259555b8c7eb12cf98602',
        frozenset({
            'system/docs/development/aws-managed-score-adapter.md',
            'system/release/assemble_aws_registration.py',
            'system/release/aws_managed_release.py',
            'system/release/owned_score_runtime_cleanup.py',
            'system/tests/test_assemble_aws_registration.py',
            'system/tests/test_aws_managed_release.py',
            'system/tests/test_owned_score_runtime_cleanup.py',
        }),
    ),
}

# A reviewed edge may change score or admission code, never the generation contract.
# Future additions to this surface require review in addition to their exact edge.
SCORE_REVIEW_SURFACE = frozenset({
    'system/docs/development/closed-score-deadline.md',
    'system/tests/test_closed_score_deadline.py',
    'system/docs/development/extended-score-bind.md',
    'system/release/score_admin.py',
    'system/tests/test_envelope_binding.py',
    'system/docs/development/explicit-only-closure.md',
    'system/docs/development/scored-build-stop.md',
    'system/docs/development/tool-timeout-first-score.md',
    'system/release/baseline_score_successor.py',
    'system/release/live.py',
    'system/release/recovery_score.py',
    'system/release/review_preflight_score_recovery.py',
    'system/release/round_guard.py',
    'system/release/run_pair.py',
    'system/release/technical_stop_continuation.py',
    'system/scripts/recovery_score_gate.py',
    'system/tests/test_explicit_only_closure.py',
    'system/tests/test_scored_build_stop.py',
    'system/tests/test_tool_timeout_first_score.py',
    'system/docs/development/pulumi-score-time-envelope.md',
    'system/release/bind_score_assets.py',
    'system/release/native_release_score.py',
    'system/release/score_time_envelope.py',
    'system/scripts/supplemental_score_launch.py',
    'system/tests/test_score_time_envelope.py',
    'system/docs/development/aws-managed-score-adapter.md',
    'system/release/assemble_aws_registration.py',
    'system/release/aws_managed_release.py',
    'system/release/owned_score_runtime_cleanup.py',
    'system/tests/test_assemble_aws_registration.py',
    'system/tests/test_aws_managed_release.py',
    'system/tests/test_owned_score_runtime_cleanup.py',
    'system/release/host_admission.py',
    'system/tests/test_resource_admission_wait.py',
})


def allowed_path(path):
    return (path in RELEASE_METADATA or path in COMPATIBILITY_FILES
            or bool(re.fullmatch(r'system/docs/development/[a-z0-9-]+\.snapshot\.json', path))
            or bool(re.fullmatch(r'system/configs/trial-isolation-[a-z0-9-]+\.example\.json', path)))


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE)


def changed_paths(repo, previous, current):
    wire = git(repo, 'diff', '--name-only', '--no-renames', '-z', previous, current)
    return wire.decode().rstrip('\x00').split('\x00') if wire else []


def protected_changes(repo, previous, current, *, enforce_review_policy=False):
    protected = set()
    for path in changed_paths(repo, previous, current):
        if path == PERMISSION_PROBE:
            pair = tuple(sha256(git(repo, 'show', f'{oid}:{path}')).hexdigest()
                         for oid in (previous, current))
            approved = (HELM_SHELL_PROBE_UPDATE,
                        (HELM_SHELL_PROBE_UPDATE[0], LEGACY_BROKEN_MODE_PROBE_SHA256),
                        (HELM_SHELL_PROBE_UPDATE[1], LEGACY_BROKEN_MODE_PROBE_SHA256))
            if pair in approved:
                continue
        if not allowed_path(path) or (enforce_review_policy and path in REVIEW_POLICY_RUNTIME):
            protected.add(path)
    return protected


def require_append_only(repo, previous, current):
    protected = protected_changes(repo, previous, current)
    if protected:
        raise ValueError(f'BASELINE version transition changes a protected path: {min(protected)}')


def verify_registrations(repo, previous, current):
    old, new = (json.loads(git(repo, 'show', f'{oid}:{LOCKS}')) for oid in (previous, current))
    roster = json.loads(git(repo, 'show', f'{current}:{ROSTER}'))['cases']
    if any(case not in new or new[case] != lock for case, lock in old.items()):
        raise ValueError('BASELINE version transition changes a previously published scoring registration')
    if not set(new).difference(old) <= set(roster):
        raise ValueError('BASELINE version transition registers a case outside the pinned roster')
    return tuple(sorted(set(new).difference(old)))


def valid_policy_bootstrap(repo, parent, child, paths):
    # The old policy bootstrap is independently pinned in REVIEWED_EDGES.
    # Updating the module cannot change the guard or any other protected file.
    if parent == CONTINUATION_REVIEW_PARENT and paths == {REVIEW_VERIFIER}:
        return git(repo, 'show', f'{child}:{REVIEW_VERIFIER}') == Path(__file__).read_bytes()
    if parent != POLICY_BOOTSTRAP_PARENT or paths != REVIEW_POLICY_RUNTIME:
        return False
    def digest(path):
        return sha256(git(repo, 'show', f'{child}:{path}')).hexdigest()
    return (digest(ROUND_GUARD) == POLICY_BOOTSTRAP_GUARD_SHA256
            and digest(REVIEW_VERIFIER) == sha256(Path(__file__).read_bytes()).hexdigest())


def require_reviewed_chain(repo, previous, current):
    # Walk the actual maintenance line. A reviewed side branch or equivalent tree cannot authorize a release.
    if previous == current:
        return
    spine = [*git(repo, 'rev-list', '--first-parent', f'{previous}..{current}').decode().split(), previous]
    if previous != current and git(repo, 'rev-parse', f'{spine[-2]}^1').decode().strip() != previous:
        raise ValueError('Reviewed score transition requires first-parent release history')
    for parent, child in zip(reversed(spine[1:]), reversed(spine[:-1])):
        review = REVIEWED_EDGES.get((parent, child))
        paths = protected_changes(repo, parent, child, enforce_review_policy=True)
        if review is None:
            if paths and not valid_policy_bootstrap(repo, parent, child, paths):
                raise ValueError(f'BASELINE version transition changes a protected path: {min(paths)}')
        else:
            tree, permitted = review
            if (git(repo, 'rev-parse', f'{child}^{{tree}}').decode().strip() != tree
                    or permitted != paths or not permitted <= SCORE_REVIEW_SURFACE):
                raise ValueError('The reviewed scoring edge differs from the pinned release review')
        verify_registrations(repo, parent, child)


@lru_cache(maxsize=16)
def verified_score_successor(repo, previous, current, policy=POLICY):
    if not isinstance(policy, str) or policy not in POLICIES:
        raise ValueError('Unknown BASELINE score version transition policy')
    if not all(isinstance(oid, str) and re.fullmatch('[a-f0-9]{40}', oid)
               for oid in (previous, current)):
        raise ValueError('BASELINE version transition requires explicit Git commit identities')
    try:
        git(repo, 'merge-base', '--is-ancestor', previous, current)
        if policy == REVIEWED_POLICY:
            require_reviewed_chain(repo, previous, current)
        else:
            require_append_only(repo, previous, current)
        return verify_registrations(repo, previous, current)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError('BASELINE version transition lacks its locally verifiable Git history') from exc
