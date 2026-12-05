"""Freeze identity for the opt-in public bridge reminder comparison."""
from copy import deepcopy
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha

MODE = 'public-bridge-hint-pair'
SCHEMA = 'contractedge.public_bridge_hint_pair.v1'
POLICY = 'public-bridge-post-edit-v1'
MARKER = 'verification_hint_pair'
OPTION = 'post_edit_public_bridge_hint'
ARMS = frozenset({'CONTROL', 'TREATMENT'})


def verify_profile(profile, arm):
    hint = {OPTION: POLICY} if arm == 'TREATMENT' else {}
    if (arm not in ARMS or profile.get(MARKER) != POLICY
            or profile.get('fusion_pair', {}).get('arm') != arm
            or not isinstance(profile.get('research_fusion'), dict)
            or profile.get('shared_public', {}).get('kind') != 'published-bridge'
            or profile['research']['m4'] != {'kind': 'unregistered'}
            or {key: profile[key] for key in (OPTION,) if key in profile} != hint):
        raise ValueError('Public bridge guidance does not match its frozen research arm')


def verify_slots(cases):
    common = ('id', 'case_binding', 'shared_public', 'score_binding', 'score_assets', 'phases')
    if (len(cases) != 2 or {slot['arm'] for slot in cases} != ARMS
            or any(cases[0][key] != cases[1][key] for key in common)
            or cases[0]['shared_public']['kind'] != 'published-bridge'
            or any(slot.get(MARKER) != POLICY or {'bridge_pair', 'bridge_basis_policy'} & slot.keys()
                   for slot in cases)):
        raise ValueError('The verification hint comparison needs two distinct research arms on one published bridge')
    paths = [slot[field] for slot in cases for field in ('profile', 'live_out', 'score_out')]
    if len(paths) != len(set(paths)):
        raise ValueError('Verification hint profiles, Live and score destinations must be distinct')


def same_method(profile):
    normalized = deepcopy(profile)
    normalized.pop(OPTION, None)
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
    if (frozen['mode'] != MODE or frozen.get(MARKER) != POLICY or frozen.get('qualification_only', False)
            or not frozen.get('round_unit') or frozen['round_unit'] != profile.get('round_unit')
            or authorization['files'].get(str(freeze_path)) != digest or file_sha(freeze_path) != digest
            or slot.get('arm') != arm or slot.get(MARKER) != POLICY
            or slot.get('profile') != str(profile_path.resolve()) or slot.get('live_out') != str(out)):
        raise ValueError('Public bridge guidance authorization lacks its frozen research arm or output')
