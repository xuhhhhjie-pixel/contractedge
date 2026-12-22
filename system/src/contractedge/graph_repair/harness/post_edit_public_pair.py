"""Freeze identity for the opt-in post-edit public validation comparison."""
from copy import deepcopy
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import kubebuilder_product
from contractedge.retrieval.live_source import READ_PRESENTATION_FIELD, READ_PRESENTATION_VERSION

MODE = 'post-edit-public-pair'
SCHEMA = 'contractedge.post_edit_public_pair.v1'
POLICY = 'post-edit-public-validation-v1'
HELM_POLICY = 'post-edit-helm-inspection-v1'
HELM_INPUT_POLICY = 'post-edit-helm-inspection-v2'
HELM_LOG_POLICY = 'post-edit-helm-inspection-v3'
HELM_RECHECK_POLICY = 'post-edit-helm-inspection-v4'
HELM_REPEAT_POLICY = 'post-edit-helm-inspection-v5'
HELM_RECHECK_POLICIES = (HELM_RECHECK_POLICY, HELM_REPEAT_POLICY)
HELM_POLICIES = (HELM_POLICY, HELM_INPUT_POLICY, HELM_LOG_POLICY, *HELM_RECHECK_POLICIES)
MATRIX_POLICY = 'post-edit-public-matrix-v2'
MATRIX_REPEAT_POLICY = 'post-edit-public-matrix-v3'
MATRIX_POLICIES = (MATRIX_POLICY, MATRIX_REPEAT_POLICY)
# At most two automatic runs, on different candidates, with a measured follow-up reserve.
REPEAT_POLICIES = (HELM_REPEAT_POLICY, MATRIX_REPEAT_POLICY)
SERIAL_POLICIES = (*HELM_POLICIES, *MATRIX_POLICIES)
AUTOMATIC_POLICIES = (POLICY, *SERIAL_POLICIES)
MARKER = 'post_edit_public_pair'
OPTION = 'post_edit_public_validation'
LOCATOR_FIELD = 'public_dependency_locator'
LOCATOR_VERSION = 'public-dependency-locator-v1'
LOCATOR_PAIR = 'post-edit-public-locator-pair-v1'
PRODUCT_PAIR = 'kubebuilder-public-product-comparison-v1'
PRODUCT_READ_PAIR = 'kubebuilder-product-read-presentation-comparison-v1'
PRODUCT_POLICIES = frozenset({PRODUCT_PAIR, PRODUCT_READ_PAIR})
RESEARCH_OPT_IN = 'post-edit-public-research-v1'
DEFAULT_CALLS = 24
PRODUCT_FOLLOWUP_CALLS = 26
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
    if marker in PRODUCT_POLICIES:
        return {kubebuilder_product.CASE: ('CONTROL', 'TREATMENT')}
    if marker == LOCATOR_PAIR:
        return LOCATOR_CASE_ORDER
    raise ValueError('Unknown post-edit public comparison policy')


def selection_marker(locator, product=None, read_presentation=None):
    if read_presentation is not None:
        if (locator is not None or product != kubebuilder_product.VERSION
                or read_presentation != READ_PRESENTATION_VERSION):
            raise ValueError('Read presentation requires the registered product-check comparison')
        return PRODUCT_READ_PAIR
    if product is not None:
        if product != kubebuilder_product.VERSION or locator is not None:
            raise ValueError('The product comparison must be the only research change')
        return PRODUCT_PAIR
    if locator is None:
        return POLICY
    if locator == LOCATOR_VERSION:
        return LOCATOR_PAIR
    raise ValueError('Unknown public dependency locator version')


def selection_policy(selection):
    return selection_marker(selection.get(LOCATOR_FIELD), selection.get(kubebuilder_product.OPTION),
                            selection.get(READ_PRESENTATION_FIELD))


def policy_for(record):
    if record.get(MARKER) == PRODUCT_READ_PAIR:
        return PRODUCT_READ_PAIR
    if isinstance(record.get('case'), dict):
        case = record['case']['id']
        arm = record.get('fusion_pair', {}).get('arm')
    else:
        case, arm = record.get('id'), record.get('arm')
    route = record.get('shared_public', {})
    if (case == kubebuilder_product.CASE and arm == 'CONTROL'
            and route.get('kind') == 'published-build' and route.get('scenario') == kubebuilder_product.SCENARIO):
        return PRODUCT_PAIR
    return record.get(MARKER)


def selection_call_limit(selection):
    calls = selection.get('calls_per_arm', DEFAULT_CALLS)
    if type(calls) is int and calls == DEFAULT_CALLS:
        return calls
    if (type(calls) is int and calls == PRODUCT_FOLLOWUP_CALLS
            and selection.get('mode') == MODE
            and selection.get(kubebuilder_product.OPTION) == kubebuilder_product.VERSION
            and selection.get(LOCATOR_FIELD) is None and selection.get('delivery_policy') is None):
        return calls
    raise ValueError('The 26-call budget requires the ordered Kubebuilder product comparison')


def paired_call_limit(profile):
    calls = profile['budget']['calls']
    if (type(calls) is int and calls == PRODUCT_FOLLOWUP_CALLS
            and policy_for(profile) in PRODUCT_POLICIES and profile.get('round_unit')
            and profile['round_unit'].get('delivery_policy') is None):
        return calls
    return DEFAULT_CALLS


def verify_profile(profile, arm, *, qualification=False, marker=None):
    policy = policy_for(profile)
    research_opt_in = policy == RESEARCH_OPT_IN
    helm = research_opt_in and profile.get(OPTION) in HELM_POLICIES
    matrix = profile.get(OPTION) in MATRIX_POLICIES
    if matrix:
        from contractedge.graph_repair.harness import investigation, public_feedback
        if (not research_opt_in or profile.get(public_feedback.FIELD) != public_feedback.FOCUSED
                or profile.get(investigation.FIELD) not in investigation.ADAPTIVE_VERSIONS
                or profile.get('case', {}).get('id') not in public_feedback.rules(public_feedback.FOCUSED)):
            raise ValueError('Matrix summary requires an explicit registered research slot')
    order = CASE_ORDER if research_opt_in else registered_case_order(policy)
    if helm:
        from contractedge.graph_repair.harness import helm_inspection
        helm_inspection.verify_profile(profile)
    if research_opt_in:
        from contractedge.graph_repair.harness import public_feedback
        if public_feedback.FIELD in profile:
            public_feedback.validate(profile)
            order = set(order) | set(public_feedback.rules(profile[public_feedback.FIELD]))
    expected = {}
    if policy in PRODUCT_POLICIES:
        if policy == PRODUCT_READ_PAIR or arm == 'TREATMENT':
            expected[kubebuilder_product.OPTION] = kubebuilder_product.VERSION
        if policy == PRODUCT_READ_PAIR and arm == 'TREATMENT':
            expected[READ_PRESENTATION_FIELD] = READ_PRESENTATION_VERSION
    elif arm == 'TREATMENT' or policy == LOCATOR_PAIR or research_opt_in:
        expected[OPTION] = profile[OPTION] if (helm or matrix) else POLICY
    if arm == 'TREATMENT' and policy == LOCATOR_PAIR:
        expected[LOCATOR_FIELD] = LOCATOR_VERSION
    if research_opt_in and LOCATOR_FIELD in profile:
        expected[LOCATOR_FIELD] = LOCATOR_VERSION
    if (arm not in ({'RESEARCH'} if research_opt_in else ARMS)
            or (marker is not None and policy != marker)
            or ((MARKER in profile) if policy == PRODUCT_PAIR and arm == 'CONTROL'
                else profile.get(MARKER) != policy)
            or (profile.get('fusion_pair', {}).get('arm') != arm
                and not (qualification and arm == 'TREATMENT' and 'fusion_pair' not in profile
                         and profile['pricing']['usage_kind'] == 'SYNTHETIC_LOCAL'))
            or (not helm and profile.get('case', {}).get('id') not in order)
            or profile.get('public_execution_feedback') != 'public-execution-receipt-v1'
            or 'post_edit_public_bridge_hint' in profile
            or not isinstance(profile.get('research_fusion'), dict)
            or (not helm and profile.get('shared_public', {}).get('kind') != (
                'published-build' if policy in PRODUCT_POLICIES else 'published-bridge'))
            or (policy in PRODUCT_POLICIES and profile['shared_public']['scenario'] != kubebuilder_product.SCENARIO)
            or (policy == PRODUCT_READ_PAIR and not profile.get('m2', {}).get('m2_retrieval'))
            or profile['research']['m4'] != {'kind': 'unregistered'}
            or {key: profile[key] for key in (OPTION, LOCATOR_FIELD, kubebuilder_product.OPTION,
                                              READ_PRESENTATION_FIELD) if key in profile} != expected):
        raise ValueError('Post-edit public validation does not match its frozen research arm')


def verify_slots(cases):
    common = ('id', 'case_binding', 'shared_public', 'score_binding', 'score_assets', 'phases')
    if len(cases) != 2:
        raise ValueError('The post-edit comparison requires exactly two arms')
    first, second = cases
    policy = policy_for(first)
    order = registered_case_order(policy)
    expected_markers = ((None, PRODUCT_PAIR) if policy == PRODUCT_PAIR else (policy, policy))
    if (tuple(slot['arm'] for slot in cases) != order.get(first['id'])
            or any(first[key] != second[key] for key in common)
            or first['shared_public']['kind'] != ('published-build' if policy in PRODUCT_POLICIES else 'published-bridge')
            or tuple(slot.get(MARKER) for slot in cases) != expected_markers
            or (policy == PRODUCT_PAIR and MARKER in first)
            or any({'bridge_pair', 'bridge_basis_policy'} & slot.keys() for slot in cases)):
        raise ValueError('The post-edit comparison needs two distinct research arms with one registered route')
    paths = [slot[field] for slot in cases for field in ('profile', 'live_out', 'score_out')]
    if len(paths) != len(set(paths)):
        raise ValueError('Post-edit public validation profiles, Live and score destinations must be distinct')
    return policy


def same_method(profile):
    normalized = deepcopy(profile)
    varying_fields = {LOCATOR_PAIR: (LOCATOR_FIELD,),
                      PRODUCT_PAIR: (MARKER, kubebuilder_product.OPTION),
                      PRODUCT_READ_PAIR: (READ_PRESENTATION_FIELD,)}.get(policy_for(profile), (OPTION,))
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
    policy = policy_for(profile)
    research_opt_in = policy == RESEARCH_OPT_IN
    if policy in PRODUCT_POLICIES:
        ordered = [frozen['slots'][label]['slot'] for label in frozen['order']]
        if verify_slots(ordered) != policy:
            raise ValueError('Product check authorization lacks its frozen pair')
        if policy == PRODUCT_READ_PAIR or profile.get('budget', {}).get('calls', DEFAULT_CALLS) != DEFAULT_CALLS:
            selection = Path(frozen['round_unit']['root'])/'SELECTION.json'
            expected = frozen['preregistration'].get(str(selection))
            if (not expected or frozen['files'].get(str(selection)) != expected
                    or file_sha(selection) != expected
                    or selection_policy(json.loads(selection.read_bytes())) != policy
                    or selection_call_limit(json.loads(selection.read_bytes())) != profile['budget']['calls']
                    or authorization['max_calls'] != profile['budget']['calls']):
                raise ValueError('Product follow-up authorization differs from the frozen request limit')
    allowed_modes = ('pairs', 'research') if research_opt_in else (MODE,)
    if profile.get(OPTION) in MATRIX_POLICIES and frozen['mode'] != 'research':
        raise ValueError('Automatic matrix feedback requires a research-only selection')
    if profile.get(OPTION) in HELM_POLICIES and frozen['mode'] != 'research':
        raise ValueError('Automatic Helm inspection requires a research-only selection')
    if frozen['mode'] == 'research':
        # The serial release has one independently approved research slot per case.
        selection = Path(frozen['round_unit']['root'])/'SELECTION.json'
        if (frozen['files'].get(str(selection)) != file_sha(selection)
                or json.loads(selection.read_bytes())['research_case_options'].get(
                    profile['case']['id'], {}).get(OPTION) != profile.get(OPTION)):
            raise ValueError('Unregistered research-only automatic validation')
    if (frozen['mode'] not in allowed_modes
            or (not research_opt_in and frozen.get(MARKER) != policy)
            or frozen.get('qualification_only', False)
            or not frozen.get('round_unit') or frozen['round_unit'] != profile.get('round_unit')
            or authorization['files'].get(str(freeze_path)) != digest or file_sha(freeze_path) != digest
            or slot.get('arm') != arm or policy_for(slot) != policy or slot.get(MARKER) != profile.get(MARKER)
            or slot.get('profile') != str(profile_path.resolve()) or slot.get('live_out') != str(out)):
        raise ValueError('Post-edit public validation authorization lacks its frozen research arm or output')
