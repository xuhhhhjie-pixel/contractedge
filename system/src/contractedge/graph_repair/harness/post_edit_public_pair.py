"""Freeze identity for the opt-in post-edit public validation comparison."""
from copy import deepcopy
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import kubebuilder_product

MODE = 'post-edit-public-pair'
SCHEMA = 'contractedge.post_edit_public_pair.v1'
POLICY = 'post-edit-public-validation-v1'
MARKER = 'post_edit_public_pair'
OPTION = 'post_edit_public_validation'
LOCATOR_FIELD = 'public_dependency_locator'
LOCATOR_VERSION = 'public-dependency-locator-v1'
LOCATOR_PAIR = 'post-edit-public-locator-pair-v1'
PRODUCT_PAIR = 'kubebuilder-public-product-comparison-v1'
RESEARCH_OPT_IN = 'post-edit-public-research-v1'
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
    if marker == PRODUCT_PAIR:
        return {kubebuilder_product.CASE: ('CONTROL', 'TREATMENT')}
    if marker == LOCATOR_PAIR:
        return LOCATOR_CASE_ORDER
    raise ValueError('Unknown post-edit public comparison policy')


def selection_marker(locator, product=None):
    if product is not None:
        if product != kubebuilder_product.VERSION or locator is not None:
            raise ValueError('The product comparison must be the only research change')
        return PRODUCT_PAIR
    if locator is None:
        return POLICY
    if locator == LOCATOR_VERSION:
        return LOCATOR_PAIR
    raise ValueError('Unknown public dependency locator version')


def verify_profile(profile, arm, *, qualification=False, marker=None):
    policy = profile.get(MARKER)
    research_opt_in = policy == RESEARCH_OPT_IN
    order = CASE_ORDER if research_opt_in else registered_case_order(policy)
    expected = {}
    if policy == PRODUCT_PAIR:
        if arm == 'TREATMENT':
            expected[kubebuilder_product.OPTION] = kubebuilder_product.VERSION
    elif arm == 'TREATMENT' or policy == LOCATOR_PAIR or research_opt_in:
        expected[OPTION] = POLICY
    if arm == 'TREATMENT' and policy == LOCATOR_PAIR:
        expected[LOCATOR_FIELD] = LOCATOR_VERSION
    if research_opt_in and LOCATOR_FIELD in profile:
        expected[LOCATOR_FIELD] = LOCATOR_VERSION
    if (arm not in ({'RESEARCH'} if research_opt_in else ARMS)
            or (marker is not None and policy != marker)
            or (profile.get('fusion_pair', {}).get('arm') != arm
                and not (qualification and arm == 'TREATMENT' and 'fusion_pair' not in profile
                         and profile['pricing']['usage_kind'] == 'SYNTHETIC_LOCAL'))
            or profile.get('case', {}).get('id') not in order
            or profile.get('public_execution_feedback') != 'public-execution-receipt-v1'
            or 'post_edit_public_bridge_hint' in profile
            or not isinstance(profile.get('research_fusion'), dict)
            or profile.get('shared_public', {}).get('kind') != (
                'published-build' if policy == PRODUCT_PAIR else 'published-bridge')
            or (policy == PRODUCT_PAIR and profile['shared_public']['scenario'] != kubebuilder_product.SCENARIO)
            or profile['research']['m4'] != {'kind': 'unregistered'}
            or {key: profile[key] for key in (OPTION, LOCATOR_FIELD, kubebuilder_product.OPTION) if key in profile} != expected):
        raise ValueError('Post-edit public validation does not match its frozen research arm')


def verify_slots(cases):
    common = ('id', 'case_binding', 'shared_public', 'score_binding', 'score_assets', 'phases')
    marker = (cases[0].get(MARKER) or cases[1].get(MARKER)) if len(cases) == 2 else None
    order = registered_case_order(marker) if len(cases) == 2 else {}
    product_control = (cases[0].get(MARKER) is None
                       and cases[1].get(MARKER) == PRODUCT_PAIR
                       and cases[0]['arm'] == 'CONTROL'
                       and cases[1]['arm'] == 'TREATMENT')
    marker_pair = product_control if cases[1].get(MARKER) == PRODUCT_PAIR else \
        all(slot.get(MARKER) == cases[0].get(MARKER) for slot in cases)
    if (len(cases) != 2 or tuple(slot['arm'] for slot in cases) != order.get(cases[0]['id'])
            or any(cases[0][key] != cases[1][key] for key in common)
            or cases[0]['shared_public']['kind'] != (
                'published-build' if marker == PRODUCT_PAIR else 'published-bridge')
            or not marker_pair
            or any({'bridge_pair', 'bridge_basis_policy'} & slot.keys()
                   for slot in cases)):
        raise ValueError('The post-edit public validation comparison needs two distinct research arms on one published bridge')
    paths = [slot[field] for slot in cases for field in ('profile', 'live_out', 'score_out')]
    if len(paths) != len(set(paths)):
        raise ValueError('Post-edit public validation profiles, Live and score destinations must be distinct')


def same_method(profile):
    normalized = deepcopy(profile)
    varying_fields = {
        LOCATOR_PAIR: (LOCATOR_FIELD,),
        PRODUCT_PAIR: (MARKER, kubebuilder_product.OPTION),
    }.get(profile.get(MARKER), (OPTION,))
    for field in varying_fields:
        normalized.pop(field, None)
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
    research_opt_in = profile[MARKER] == RESEARCH_OPT_IN
    if (frozen['mode'] != ('pairs' if research_opt_in else MODE)
            or (not research_opt_in and frozen.get(MARKER) != profile[MARKER])
            or frozen.get('qualification_only', False)
            or not frozen.get('round_unit') or frozen['round_unit'] != profile.get('round_unit')
            or authorization['files'].get(str(freeze_path)) != digest or file_sha(freeze_path) != digest
            or slot.get('arm') != arm or slot.get(MARKER) != profile[MARKER]
            or slot.get('profile') != str(profile_path.resolve()) or slot.get('live_out') != str(out)):
        raise ValueError('Post-edit public validation authorization lacks its frozen research arm or output')
