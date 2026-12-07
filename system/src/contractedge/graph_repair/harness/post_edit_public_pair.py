"""Freeze identity for the opt-in post-edit public validation comparison."""
from copy import deepcopy
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha

MODE = 'post-edit-public-pair'
SCHEMA = 'contractedge.post_edit_public_pair.v1'
POLICY = 'post-edit-public-validation-v1'
MARKER = 'post_edit_public_pair'
OPTION = 'post_edit_public_validation'
LOCATOR_FIELD = 'public_dependency_locator'
LOCATOR_VERSION = 'public-dependency-locator-v1'
LOCATOR_PAIR = 'post-edit-public-locator-pair-v1'
LOCATOR_SUPPLEMENT = 'post-edit-public-locator-supplement-v1'
SUPPLEMENT_CASE = 'R4-EXTERNAL-SECRETS-6933'
ARMS = frozenset({'CONTROL', 'TREATMENT'})
CASE_ORDER = {
    'RW-PROMETHEUS-17807': ('CONTROL', 'TREATMENT'),
    'R4-EXTERNAL-SECRETS-6933': ('TREATMENT', 'CONTROL'),
}
LOCATOR_CASE_ORDER = {case: tuple(reversed(arms)) for case, arms in CASE_ORDER.items()}
EXTRA_FLOORS = {
    'live_required_free': {'bytes': 2 * 1024**3, 'inodes': 60_000},
    'sealed_retained': {'bytes': 512 * 1024**2, 'inodes': 8192},
    'post_score_retained': {'bytes': 512 * 1024**2, 'inodes': 8192},
}


def registered_case_order(marker):
    if marker == POLICY:
        return CASE_ORDER
    if marker == LOCATOR_PAIR:
        return LOCATOR_CASE_ORDER
    if marker == LOCATOR_SUPPLEMENT:
        return {SUPPLEMENT_CASE: ('TREATMENT',)}
    raise ValueError('Unknown post-edit public comparison policy')


def selection_marker(locator, supplement=None):
    if supplement is not None:
        if locator != LOCATOR_VERSION:
            raise ValueError('Supplement requires the registered dependency locator')
        return LOCATOR_SUPPLEMENT
    if locator is None:
        return POLICY
    if locator == LOCATOR_VERSION:
        return LOCATOR_PAIR
    raise ValueError('Unknown public dependency locator version')


def verify_profile(profile, arm, *, qualification=False, marker=None):
    policy = profile.get(MARKER)
    order = registered_case_order(policy)
    expected = {}
    if arm == 'TREATMENT' or policy == LOCATOR_PAIR:
        expected[OPTION] = POLICY
    if arm == 'TREATMENT' and policy in (LOCATOR_PAIR, LOCATOR_SUPPLEMENT):
        expected[LOCATOR_FIELD] = LOCATOR_VERSION
    case = profile.get('case', {}).get('id')
    if (arm not in order.get(case, ()) or (marker is not None and policy != marker)
            or (profile.get('fusion_pair', {}).get('arm') != arm
                and not (qualification and arm == 'TREATMENT' and 'fusion_pair' not in profile
                         and profile['pricing']['usage_kind'] == 'SYNTHETIC_LOCAL'))
            or profile.get('public_execution_feedback') != 'public-execution-receipt-v1'
            or 'post_edit_public_bridge_hint' in profile
            or not isinstance(profile.get('research_fusion'), dict)
            or profile.get('shared_public', {}).get('kind') != 'published-bridge'
            or profile['research']['m4'] != {'kind': 'unregistered'}
            or {key: profile[key] for key in (OPTION, LOCATOR_FIELD) if key in profile} != expected):
        raise ValueError('Post-edit public validation does not match its frozen research arm')


def verify_slots(cases):
    common = ('id', 'case_binding', 'shared_public', 'score_binding', 'score_assets', 'phases')
    first = cases[0] if cases else {}
    order = registered_case_order(first.get(MARKER))
    if (tuple(slot['arm'] for slot in cases) != order.get(first['id'])
            or any(first[key] != slot[key] for slot in cases[1:] for key in common)
            or cases[0]['shared_public']['kind'] != 'published-bridge'
            or any(slot.get(MARKER) != cases[0][MARKER] or {'bridge_pair', 'bridge_basis_policy'} & slot.keys()
                   for slot in cases)):
        raise ValueError('The post-edit public validation members differ from the registered published bridge order')
    paths = [slot[field] for slot in cases for field in ('profile', 'live_out', 'score_out')]
    if len(paths) != len(set(paths)):
        raise ValueError('Post-edit public validation profiles, Live and score destinations must be distinct')


def same_method(profile):
    normalized = deepcopy(profile)
    varying_field = LOCATOR_FIELD if profile.get(MARKER) in (LOCATOR_PAIR, LOCATOR_SUPPLEMENT) else OPTION
    normalized.pop(varying_field, None)
    normalized['fusion_pair'].pop('arm')
    normalized['research']['m1'].pop('file')
    normalized['research_fusion']['resources'].pop('file')
    return normalized


def verify_paid_freeze(profile, profile_path, out, freeze_path, authorization):
    """Refuse execution if the loaded research arm was not part of the exact freeze."""
    arm = profile['fusion_pair']['arm']
    verify_profile(profile, arm)
    frozen = json.loads(freeze_path.read_bytes())
    slot = frozen['slots'].get(f"{profile['case']['id']}.{arm}", {}).get('slot', {})
    digest = authorization['comparison_freeze_sha256']
    if (frozen['mode'] != MODE or frozen.get(MARKER) != profile[MARKER] or frozen.get('qualification_only', False)
            or not frozen.get('round_unit') or frozen['round_unit'] != profile.get('round_unit')
            or authorization['files'].get(str(freeze_path)) != digest or file_sha(freeze_path) != digest
            or slot.get('arm') != arm or slot.get(MARKER) != profile[MARKER]
            or slot.get('profile') != str(profile_path.resolve()) or slot.get('live_out') != str(out)):
        raise ValueError('Post-edit public validation authorization lacks its frozen research arm or output')
