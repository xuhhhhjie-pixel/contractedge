"""Strict, explicit RESEARCH-only selection. Never authorize or recover another arm."""
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import field_observation
from contractedge.graph_repair.harness import investigation, ordinary_batch, public_feedback, rerun_standard
from contractedge.graph_repair.harness import post_edit_public_pair as post

FIELD = 'research_case_options'
OPTIONS = {post.LOCATOR_FIELD: post.LOCATOR_VERSION, post.OPTION: post.POLICY,
           field_observation.OPTION: field_observation.VERSION}
FIELDS = {'mode', FIELD, 'units', investigation.FIELD, public_feedback.FIELD, 'resource_wait_policy',
          'calls_per_arm', 'delivery_policy', rerun_standard.FIELD}
UNIT_FIELDS = {'planning_unit', 'planning_seed_only', 'case_order', 'arm_order'}


def _unique(pairs):
    table = dict(pairs)
    if len(table) != len(pairs):
        raise ValueError('Duplicate research selection key')
    return table


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=_unique)


def validate(data):
    units, policies = data.get('units'), data.get(FIELD)
    if (data.get('mode') != ordinary_batch.RESEARCH_MODE or set(data) - FIELDS
            or type(units) is not list or not units or type(policies) is not dict
            or data.get(investigation.FIELD) not in investigation.VERSIONS
            or data.get(public_feedback.FIELD) not in public_feedback.VERSIONS
            or post.selection_call_limit(data) != post.DEFAULT_CALLS):
        raise ValueError('Expected an ordered research-only selection with explicit methods')
    rerun_standard.selection_enabled(data)
    cases = set()
    for number, item in enumerate(units, 1):
        if (type(item) is not dict or set(item) != UNIT_FIELDS
                or type(item['planning_unit']) is not int or item['planning_unit'] != number
                or type(item['planning_seed_only']) is not int):
            raise ValueError('Invalid research unit or seed')
        ids = item['case_order']
        if (type(ids) is not list or not 1 <= len(ids) <= 2
                or any(type(cid) is not str or not cid for cid in ids)
                or len(set(ids)) != len(ids) or cases.intersection(ids)
                or item['arm_order'] != [{'case': cid, 'arm': 'RESEARCH'} for cid in ids]):
            raise ValueError('Research units require distinct cases in the selected order')
        cases.update(ids)
    if cases != set(policies):
        raise ValueError('Provide one explicit option record per research case')
    eligible = set(post.CASE_ORDER) | set(public_feedback.rules(data[public_feedback.FIELD]))
    for cid, row in policies.items():
        if type(row) is dict and field_observation.OPTION in row:
            if (set(row) != {field_observation.OPTION}
                    or field_observation.registered(cid, row[field_observation.OPTION]) is None
                    or data[investigation.FIELD] not in investigation.ADAPTIVE_VERSIONS
                    or data[public_feedback.FIELD] != public_feedback.FOCUSED):
                raise ValueError('Field observations require a dedicated registered research build')
            continue
        if type(row) is dict and row.get(post.OPTION) in post.MATRIX_POLICIES:
            if (set(row) - {post.OPTION, post.LOCATOR_FIELD}
                    or (post.LOCATOR_FIELD in row and row[post.LOCATOR_FIELD] != post.LOCATOR_VERSION)
                    or data[investigation.FIELD] not in investigation.ADAPTIVE_VERSIONS
                    or data[public_feedback.FIELD] != public_feedback.FOCUSED
                    or cid not in public_feedback.rules(public_feedback.FOCUSED)):
                raise ValueError('Automatic matrix feedback needs a registered public research scenario')
            continue
        if type(row) is dict and row.get(post.OPTION) in post.HELM_POLICIES:
            from benchmark_index import R1_HELM_ROUTES, case_index
            item = case_index().get(cid, {})
            if (set(row) != {post.OPTION} or data[investigation.FIELD] not in investigation.ADAPTIVE_VERSIONS
                    or data[public_feedback.FIELD] != public_feedback.FOCUSED
                    or item.get('track') != 'R1' or item.get('route') not in R1_HELM_ROUTES):
                raise ValueError('Automatic Helm inspection needs an explicit registered R1 research slot')
            continue
        if (type(row) is not dict or any(k not in OPTIONS or v != OPTIONS[k] for k, v in row.items())
                or (post.OPTION in row and cid not in eligible)):
            raise ValueError('Invalid or unregistered research option')
    return policies


def unit_options(data, number, cases, seed):
    policies = validate(data)
    if type(number) is not int or not 1 <= number <= len(data['units']):
        raise ValueError('Unknown research unit')
    expected = data['units'][number - 1]
    if (expected['case_order'] != cases or type(seed) is not int
            or expected['planning_seed_only'] != seed):
        raise ValueError('Research cases or seed differ from selection')
    return {cid: policies[cid] for cid in cases}


def verify(plan):
    """Recheck the selected options on the frozen profiles at every entry."""
    marker = plan['round_unit']
    path = Path(marker['root'])/'SELECTION.json'
    if plan['files'].get(str(path)) != file_sha(path):
        raise ValueError('Unbound research selection')
    selection = read(path)
    standard = rerun_standard.selection_enabled(selection)
    if plan.get(rerun_standard.FIELD) != selection.get(rerun_standard.FIELD):
        raise ValueError('Research standard differs from selection')
    manifest = Path(plan['resources'])
    resources = read(manifest)
    ordered = [plan['slots'][tag]['slot'] for tag in plan['order']]
    ids = [row['id'] for row in ordered]
    policies = unit_options(selection, marker['number'], ids, plan['seed'])
    if (plan.get('qualification_only') or plan['order'] != [f'{cid}.RESEARCH' for cid in ids]
            or set(plan['order']) != set(plan['slots'])
            or plan['files'].get(str(manifest)) != file_sha(manifest)
            or resources['schema'] != ordinary_batch.RESEARCH_SERIAL_SCHEMA or resources['cases'] != ordered):
        raise ValueError('Research unit differs from the bound manifest')
    for row in ordered:
        profile_path = Path(row['profile'])
        profile = read(profile_path)
        options = policies[row['id']]
        expected = post.RESEARCH_OPT_IN if post.OPTION in options else None
        if (row['arm'] != 'RESEARCH' or profile['fusion_pair']['arm'] != 'RESEARCH'
                or profile['fusion_pair']['sha256'] != file_sha(manifest)
                or plan['files'].get(str(profile_path)) != file_sha(profile_path)
                or profile['case'] != row['case_binding'] or profile['case']['id'] != row['id']
                or profile.get('shared_public') != row.get('shared_public')
                or profile.get('round_unit') != marker or not profile.get('research_fusion')
                or {k: profile[k] for k in OPTIONS if k in profile} != options
                or profile.get(post.MARKER) != expected or row.get(post.MARKER) != expected
                or any(profile.get(key) != selection[key] for key in (investigation.FIELD, public_feedback.FIELD))):
            raise ValueError('Frozen research slot or method differs from selection')
        if profile.get(rerun_standard.FIELD) != selection.get(rerun_standard.FIELD):
            raise ValueError('Research profile standard differs from selection')
        if standard:
            rerun_standard.validate(profile)
        investigation.validate(profile)
        public_feedback.validate(profile)
        if expected:
            post.verify_profile(profile, 'RESEARCH', marker=expected)
            if options[post.OPTION] in post.HELM_POLICIES:
                from benchmark_index import case_index
                entry = case_index()[row['id']]
                if (profile['case']['dataset_release'] != entry['release']
                        or any(profile['case'][field] != entry[field]
                               for field in ('source_sha256', 'task_manifest_sha256'))):
                    raise ValueError('Helm slot differs from the registered public release')
