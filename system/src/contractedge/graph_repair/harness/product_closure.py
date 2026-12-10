"""Check completed published-build evidence for the Kubebuilder development pair."""
import json
import re

from contractedge.dataset.benchmark import confined, file_sha
from contractedge.execution import kubebuilder_product
from contractedge.graph_repair.harness import post_edit_public, post_edit_public_pair


def read(path):
    return json.loads(path.read_bytes())


def present(path):
    return path.exists() or path.is_symlink()


def closed_result(directory, case_id, product_selected):
    observation = confined(directory, 'observation.json')
    report = read(observation)
    started = read(confined(directory, 'launcher/process-started.json'))
    collected = read(confined(directory, 'launcher/process-collected.json'))
    raw_path = confined(directory, 'raw/public_execution.json')
    raw = read(raw_path)
    status, launcher = report['status'], report['launcher']
    if (report['schema_version'] != 'ce.public_observation.v1' or report['case_id'] != case_id
            or status not in post_edit_public.COMPLETE or report['process_status'] != status
            or report['source_unchanged_by_public_build'] is not True
            or report['hidden_semantic_evaluation'] != 'NOT_RUN'
            or report['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
            or not re.fullmatch('[0-9a-f]{64}', report['snapshot_id'])
            or launcher['timed_out'] is not False or type(launcher['returncode']) is not int
            or (status == 'EXECUTION_PASS' and launcher['returncode'] != 0)
            or {k: v for k, v in collected.items() if k != 'utc'} != {**launcher, 'signal': None}
            or started['argv'] != launcher['argv'] or not started['process']
            or any(file_sha(confined(directory, f'launcher/tool.{name}')) != launcher[f'{name}_sha256']
                   for name in ('stdout', 'stderr'))
            or raw['case_id'] != case_id or raw['status'] != status
            or raw['hidden_semantic_evaluation'] != 'NOT_RUN' or raw['private_materials_loaded'] is not False
            or [row['scenario'] for row in raw['scenarios']] != [kubebuilder_product.SCENARIO]
            or any(row['timed_out'] is not False or row['output_limited'] is not False for row in raw['scenarios'])
            or ('product_check' in raw) != product_selected):
        raise ValueError('Published build lacks a closed, bound observation')
    product = kubebuilder_product.project(directory, report) if product_selected else None
    return observation, report, raw_path, raw, product


def require_published_build_closure(live, case):
    profile = read(confined(live, 'identity.json'))['profile']
    post_edit_public_pair.verify_profile(profile, case['arm'], marker=post_edit_public_pair.policy_for(case))
    route = case['shared_public']
    if (profile['case']['id'] != case['id'] or profile['shared_public'] != route
            or any(present(live/name) for name in ('automatic-public-intent.json', 'automatic-public-complete.json'))):
        raise ValueError('Published build profile differs from the frozen product pair')
    journal = confined(live, 'candidate-checks', directory=True)
    registration = read(confined(journal, 'registration.json'))
    source = registration['initial_source_sha256']
    if (registration['kind'] != 'published-build' or registration['scenario'] != route['scenario']
            or registration['environment_sha256'] != route['environment_sha256']
            or not re.fullmatch('[0-9a-f]{64}', source)):
        raise ValueError('Published build registration differs from the frozen route')

    product_selected = False
    product_selection = live/'product_check_selection.json'
    if profile.get(kubebuilder_product.OPTION) == kubebuilder_product.VERSION:
        selection = read(confined(live, product_selection.name))
        product_selected = selection['status'] == 'SELECTED'
        expected = ('SELECTED', 'VERIFIED_PUBLIC_M1_CITATIONS') if product_selected else (
            'ABSTAINED', 'MISSING_VERIFIED_PUBLIC_M1_CITATIONS')
        if (selection['check_id'] != kubebuilder_product.VERSION
                or (selection['status'], selection['reason']) != expected):
            raise ValueError('Invalid published product selection')
    elif present(product_selection):
        raise ValueError('Unexpected product selection without a registered product check')
    if product_selected:
        m4 = {'status': 'REGISTERED_PUBLIC_CHECK', 'check_id': kubebuilder_product.VERSION,
              'source_sha256': source, 'reason': 'VERIFIED_PUBLIC_M1_CITATIONS'}
    else:
        m4 = {'status': 'ABSTAINED', 'source_sha256': source, 'reason': 'NO_REGISTERED_PUBLIC_SCENARIO'}
    selection_path = live/'fusion_m4_selection.json'
    if ((product_selected or present(selection_path)) and read(confined(live, selection_path.name)) != m4
            or read(confined(live, 'fusion_m5_abstention.json')) != {**m4, 'execution': 'NOT_RUN'}):
        raise ValueError('Published build M4/M5 evidence differs from its selection')

    actions = journal/'actions.jsonl'
    allowed = {'registration.json', 'actions.jsonl'}
    last = 0
    if present(actions):
        for line in confined(journal, actions.name).read_text().splitlines():
            row = json.loads(line)
            sequence = row['action']
            if type(sequence) is not int or sequence <= last or not re.fullmatch('[0-9a-f]{64}', row['source_sha256']):
                raise ValueError('Invalid published build action identity')
            last = sequence
            if row['status'] == 'UNCHANGED':
                if set(row) != {'action', 'source_sha256', 'status'} or row['source_sha256'] != source:
                    raise ValueError('Unchanged action does not bind its observed source')
                continue
            name = str(sequence)
            if row['status'] != 'EXECUTED' or row['receipt'] != name or row['closure_confirmed'] is not True:
                raise ValueError('Published build action did not close')
            allowed.add(name)
            observation, report, raw_path, raw, product = closed_result(
                confined(journal, name, directory=True), case['id'], product_selected)
            view = row['observation']
            if (row['source_sha256'] == source or view['source_sha256'] != row['source_sha256']
                    or view['status'] != report['status'] or view['public_snapshot_id'] != report['snapshot_id']
                    or view['environment_sha256'] != route['environment_sha256']
                    or view['registered_scenario'] != route['scenario']
                    or view['scenarios'] != raw['scenarios'] or view.get('product_check') != product
                    or view['raw_receipt_sha256'] != file_sha(raw_path)
                    or row['observation_sha256'] != file_sha(observation)):
                raise ValueError('Published build action differs from its observation')
            source = row['source_sha256']
    if {path.name for path in journal.iterdir()} - allowed:
        raise ValueError('Published build has an execution without a closed action')
    explicit = live/'public-checks'
    if present(explicit):
        root = confined(live, explicit.name, directory=True)
        for run in root.iterdir():
            closed_result(confined(root, run.name, directory=True), case['id'], product_selected)
