"""Prove that a newer BASELINE round preserves its predecessors' release contract."""
from functools import lru_cache
from hashlib import sha256
import json
import re
import subprocess

POLICY = 'append-only-score-registrations-v1'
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


def allowed_path(path):
    return (path in RELEASE_METADATA or path in COMPATIBILITY_FILES
            or bool(re.fullmatch(r'system/docs/development/[a-z0-9-]+\.snapshot\.json', path))
            or bool(re.fullmatch(r'system/configs/trial-isolation-[a-z0-9-]+\.example\.json', path)))


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE)


@lru_cache(maxsize=16)
def verified_score_successor(repo, previous, current):
    if not all(isinstance(oid, str) and re.fullmatch('[0-9a-f]{40}', oid)
               for oid in (previous, current)):
        raise ValueError('BASELINE version transition requires explicit Git commit identities')
    try:
        git(repo, 'merge-base', '--is-ancestor', previous, current)
        changed = git(repo, 'diff', '--name-only', '--no-renames', '-z', previous, current)
        changed_paths = changed.decode().strip('\x00').split('\x00') if changed else []
        for path in changed_paths:
            if path == PERMISSION_PROBE:
                actual = tuple(sha256(git(repo, 'show', f'{oid}:{path}')).hexdigest()
                               for oid in (previous, current))
                reviewed = (HELM_SHELL_PROBE_UPDATE,
                            (HELM_SHELL_PROBE_UPDATE[0], LEGACY_BROKEN_MODE_PROBE_SHA256),
                            (HELM_SHELL_PROBE_UPDATE[1], LEGACY_BROKEN_MODE_PROBE_SHA256))
                if actual in reviewed:
                    continue
            if not allowed_path(path):
                raise ValueError(f'BASELINE version transition changes a protected path: {path}')
        old, new = (json.loads(git(repo, 'show', f'{oid}:{LOCKS}')) for oid in (previous, current))
        roster = json.loads(git(repo, 'show', f'{current}:{ROSTER}'))['cases']
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError('BASELINE version transition lacks its locally verifiable Git history') from exc
    if any(case not in new or new[case] != lock for case, lock in old.items()):
        raise ValueError('BASELINE version transition changes a previously published scoring registration')
    if not set(new).difference(old) <= set(roster):
        raise ValueError('BASELINE version transition registers a case outside the pinned roster')
    return tuple(sorted(set(new).difference(old)))
