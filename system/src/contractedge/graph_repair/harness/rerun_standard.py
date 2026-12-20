"""Rerun standard v3 (docs/Baseline重跑标准_20261216.md in the research workspace).

One frozen set of limits, first registered for the ordinary Live baseline
rerun and, since 2026-12-18, shared by the RESEARCH arm of ordered research
rounds so that both arms of the comparison run under identical model, budget,
timeout, container and cache settings. Every value here is the effective
value; nothing falls back to the December 24-call profile. Profiles opt in
with ``rerun_standard: VERSION``. Method differences (research tools, prompts
and feedback) stay in their own versioned fields.
"""
from decimal import Decimal

VERSION = 'baseline-rerun-v3-20261216'
FIELD = 'rerun_standard'

MODEL_WINDOW_TOKENS = 1_048_576
MODEL = {'id': 'deepseek-flash', 'temperature': 0, 'thinking': 'disabled',
         'max_output_tokens': 8192, 'request_seconds': 300}
# preflight() checks input <= context_limit and input + output <= context_limit,
# so the model window itself is the registered limit.
CAPACITY = {'context_limit': MODEL_WINDOW_TOKENS, 'wire_limit_bytes': 16 * 1024 ** 2,
            'fee_limit_micro_cny': 10_000_000}
# Standard (not billed) prices, frozen with the configuration. Cache hits use
# their own rate; reservations stay at the conservative miss rate.
RATES = {'input_cny_per_million': '2', 'output_cny_per_million': '8',
         'cache_hit_cny_per_million': '0.04'}
LIMIT_CNY = '10.00'
CALLS = 250
TOKENS = 10_000_000
WALL_SECONDS = (3600, 7200)
FINALIZATION_SECONDS = 180
SHELL_SECONDS = 300
RESOURCES = {'cpus': 2, 'memory_bytes': 4 * 1024 ** 3, 'pids': 256, 'tmp_bytes': 1024 ** 3}
# Only variables whose effect is independent of the image's own Go settings.
# GOFLAGS, GOPATH and GOMODCACHE stay as the image defines them because the
# offline module cache lives there.
GO_ENV = {'GOMAXPROCS': '2', 'GOTOOLCHAIN': 'local', 'GOPROXY': 'off'}
CACHE_MOUNT = '/ce-cache'
CACHE_ENV = {'GOCACHE': CACHE_MOUNT + '/go-build', 'GOTMPDIR': CACHE_MOUNT + '/go-tmp',
             'TMPDIR': CACHE_MOUNT + '/tmp'}
# Git-ignored interpreter caches in /testbed are extra physical entries that the
# seal refuses (round 01 unit 01, R3-KOPF-726: `python -m py_compile` wrote
# __pycache__/*.pyc although PYTHONDONTWRITEBYTECODE=1 was set). Redirect the
# caches to the per-run cache directory; commands and their output are unchanged.
CACHE_DIRS = ('go-build', 'go-tmp', 'tmp', 'pycache', 'pytest')
PYTHON_ENV = {'PYTHONPYCACHEPREFIX': CACHE_MOUNT + '/pycache',
              'PYTEST_ADDOPTS': '-o cache_dir=' + CACHE_MOUNT + '/pytest'}


ARM_MICRO_CNY = int(Decimal(LIMIT_CNY) * 1_000_000)
# Per-arm limits used by the ordered round, its approvals and recovery gates.
DECEMBER_ARM_LIMITS = {'calls_per_arm': 24, 'reservation_micro_cny': 300_000, 'arm_micro_cny': 7_200_000}
STANDARD_ARM_LIMITS = {'calls_per_arm': CALLS, 'reservation_micro_cny': CAPACITY['fee_limit_micro_cny'],
                       'arm_micro_cny': ARM_MICRO_CNY}


def enabled(profile):
    return isinstance(profile, dict) and profile.get(FIELD) == VERSION


# Ordered serial modes (ordinary_batch.BASELINE_MODE / RESEARCH_MODE). The two
# arms of the paired comparison run in separate serial rounds under the same
# limits; mixed 'pairs' units and the post-edit comparison pairs stay December.
MODES = ('baseline', 'research')
ARMS = ('BASELINE', 'RESEARCH')
# Research-method keys. Only an ordered RESEARCH slot may carry them.
RESEARCH_KEYS = ('research', 'research_fusion', 'm2', 'm2_prefer', 'initial_retrieval', 'supplied_source',
                 'm2_usage_task', 'research_investigation', 'research_public_feedback',
                 'post_edit_public_validation', 'post_edit_public_pair', 'public_dependency_locator',
                 'public_request_observation')
# Go method image and its shell policy (common_runtime.GO_METHOD_IMAGE /
# GO_SHELL_ENVIRONMENT). Both arms of an ordered round must use it.
GO_METHOD_IMAGE = 'sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d'
GO_SHELL_ENVIRONMENT = 'pinned-go-tools-v1'


def selection_enabled(selection):
    """A round selection opts in explicitly; any other value is refused."""
    if FIELD not in selection:
        return False
    if selection[FIELD] != VERSION:
        raise ValueError('Unknown rerun standard in the round selection')
    if selection.get('mode') not in MODES or 'calls_per_arm' in selection:
        raise ValueError('The rerun standard is registered for ordered baseline and research rounds only')
    return True


def arm_limits(standard):
    return dict(STANDARD_ARM_LIMITS if standard else DECEMBER_ARM_LIMITS)


def round_limits(standard, arms):
    limits = arm_limits(standard)
    return {**limits, 'total_calls': arms * limits['calls_per_arm'],
            'total_micro_cny': arms * limits['arm_micro_cny'], 'scores': arms}


def check_arm_ledger(profile, ledger, *, max_calls=None):
    """Settled ledger bounds for one arm under its own registered limits."""
    limits = arm_limits(enabled(profile))
    calls = limits['calls_per_arm'] if max_calls is None else max_calls
    return (len(ledger) <= calls
            and all(type(c.get('charged_micro_cny')) is int
                    and 0 <= c['charged_micro_cny'] <= limits['reservation_micro_cny'] for c in ledger)
            and sum(c['charged_micro_cny'] for c in ledger) <= limits['arm_micro_cny'])


def budget(wall_seconds=WALL_SECONDS[0]):
    if wall_seconds not in WALL_SECONDS:
        raise ValueError('The rerun standard allows only the registered time limits')
    return {'calls': CALLS, 'tokens': TOKENS, 'wall_seconds': wall_seconds,
            'finalization_seconds': FINALIZATION_SECONDS}


def pricing(usage_kind):
    return {**RATES, 'limit_cny': LIMIT_CNY, 'version': VERSION + '-standard-cny',
            'usage_kind': usage_kind}


def apply(profile, *, usage_kind, wall_seconds=WALL_SECONDS[0]):
    """Overwrite every limit in a rendered profile with the standard values."""
    profile[FIELD] = VERSION
    profile['model'] = dict(MODEL)
    profile['request_capacity'] = dict(CAPACITY)
    profile['pricing'] = pricing(usage_kind)
    profile['budget'] = budget(wall_seconds)
    profile['tools'] = {**profile['tools'], 'shell_seconds': SHELL_SECONDS}
    profile['resources'] = dict(RESOURCES)
    return profile


def validate(profile):
    if not enabled(profile):
        raise ValueError('Not a rerun standard profile')
    if profile['model'] != MODEL:
        raise ValueError('The rerun model settings differ from the standard')
    if profile.get('request_capacity') != CAPACITY:
        raise ValueError('The rerun request capacity differs from the standard')
    price = profile['pricing']
    if (any(price.get(k) != v for k, v in RATES.items()) or price.get('limit_cny') != LIMIT_CNY
            or Decimal(price['limit_cny']) <= 0):
        raise ValueError('The rerun pricing differs from the standard')
    limits = profile['budget']
    if limits != budget(limits.get('wall_seconds')):
        raise ValueError('The rerun budget differs from the standard')
    if profile['tools'].get('shell_seconds') != SHELL_SECONDS:
        raise ValueError('The rerun shell timeout differs from the standard')
    if profile.get('resources') != RESOURCES:
        raise ValueError('The rerun container resources differ from the standard')
    if 'action_budget_diagnostic' in profile:
        raise ValueError('The action budget diagnostic keeps its own December profile')
    arm = profile.get('fusion_pair', {}).get('arm') if 'fusion_pair' in profile else None
    if arm is not None and arm not in ARMS:
        raise ValueError('The rerun standard covers the ordinary and research arms only')
    if arm != 'RESEARCH' and any(key in profile for key in RESEARCH_KEYS):
        raise ValueError('Research-method settings require an ordered RESEARCH slot')
    if arm is not None and profile.get('method_image') == GO_METHOD_IMAGE and (
            profile['tools'].get('shell_environment') != GO_SHELL_ENVIRONMENT):
        # Both arms must see the same Go toolchain on PATH (login-shell reset).
        raise ValueError('Ordered rerun slots on the Go image require the pinned Go shell environment')
