"""Export private freeze comparison metadata without dispatching, claiming or scoring."""
import argparse
from hashlib import sha256
import json
import sys
from pathlib import Path

from assets import HERE, read
from benchmark_index import INDEX, SCORE_LOCK
from contractedge.dataset.benchmark import file_sha
from patch_line_prf import METRIC

sys.path.insert(0, str(HERE.parent / 'scripts'))
from supplemental_score_launch import DEFAULT_SCORE_TIMEOUT_SECONDS


def pair_key(contract):
    encoding = json.dumps(contract, sort_keys=True, separators=(',', ':')).encode()
    return sha256(encoding).hexdigest()


def export(plan, slot_name, score, membership, template_sha256, implementation):
    row = plan['slots'][slot_name]
    slot = row['slot']
    role = slot['arm']
    if role not in ('BASELINE', 'RESEARCH'):
        raise ValueError('A development CONTROL/TREATMENT role is not an ordinary comparison role')
    profile = read(Path(slot['profile']))
    assets = slot['score_assets']
    lock = score['score_admin_lock']
    if (assets['adapter_sha256'] != score['score_identity']['adapter_sha256']
            or assets.get('score_timeout_seconds') != lock.get('scorer_timeout_seconds')
            or assets['images'] != score['score_images']
            or sorted(assets['files'].values()) != sorted(
                [*lock['evaluation'].values(), *lock['tools'].values()])
            or assets.get('result_contract') != lock.get('result_contract')):
        raise ValueError('Current score registration differs from the frozen contract')
    common = {
        'dataset_commit': plan['dataset'],
        'case': profile['case'],
        'member_release': membership['release'],
        'public_route': slot['shared_public'],
        'model': profile['model'],
        'method_image': profile['method_image'],
        'base_tools_sha256': profile['tools_sha256'],
        'ordinary_tool_limits': profile['tools'],
        'live_template_sha256': template_sha256,
        'request_capacity': profile['request_capacity'],
        'pricing': profile['pricing'],
        'budget': profile['budget'],
        'public_execution_feedback': profile.get('public_execution_feedback'),
        'system_implementation_sha256': implementation,
        'gt_metric': {'id': METRIC, 'stage': 'after-seal-in-independent-evaluation',
                      'binding': 'case/version/Broken reference required'},
        'result_schema': 'contractedge.ordinary_arm_result.v1',
        'score': {
            'case_version': score.get("case_version", profile["case"]["case_version"]),
            'release': score['score_published_release'],
            'adapter_sha256': assets['adapter_sha256'],
            'result_contract': assets.get('result_contract', "legacy-status-reason-adapter"),
            'images': assets['images'],
            'evaluation': lock['evaluation'],
            'tools': lock['tools'],
            'entry': lock['entry'],
            'source_mount_mode': lock['source_mount_mode'],
            'runtime_resources': lock['runtime_resources'],
            'outer_timeout_seconds': assets.get('score_timeout_seconds', DEFAULT_SCORE_TIMEOUT_SECONDS),
            'max_invocations': 1,
        },
        'accounting': {
            'request_source': 'money.json calls, including M1 for RESEARCH',
            'usage_source': 'provider-reported prompt_tokens and completion_tokens',
            'currency': 'integer micro-CNY, settled charges and unknown reservations separate',
            'time': 'controller wall time includes elapsed local checks',
        },
        'results': {
            'behavior_determined': ['PASS', 'SEMANTIC_FAIL'],
            'preserve_separately': ['BUILD_FAIL', 'NOT_SCORED', 'UNKNOWN',
                                    'TECHNICAL_STOP', 'UNSTARTED', 'DELIVERY_REFUSED'],
        },
    }
    choices = ('initial_retrieval', 'm2', 'm2_prefer', 'research', 'public_dependency_locator',
               'post_edit_public_validation', 'post_edit_public_pair', 'public_product_check',
               'm2_read_presentation', 'research_investigation', 'research_public_feedback',
               'public_request_observation')
    return {'role': role, 'case_id': slot['id'], 'common': common,
            'pair_key_sha256': pair_key(common),
            'method': {key: profile[key] for key in choices if key in profile}}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--batch', type=Path, required=True)
    cli.add_argument('--freeze', required=True)
    args = cli.parse_args()
    path = args.batch / 'freeze.json'
    if file_sha(path) != args.freeze:
        raise ValueError('Freeze digest does not match')
    plan = read(path)
    members = read(INDEX)
    if plan['dataset'] != members['dataset_commit'] or plan['mode'] not in ('baseline', 'pairs', 'research'):
        raise ValueError('A frozen ordinary round for the current roster is required')
    scores = {**read(SCORE_LOCK), **read(HERE / 'cases.json')}
    rows = []
    for label in plan['order']:
        row = plan['slots'][label]
        profile = Path(row['slot']['profile'])
        registration = Path(row['slot']['score_binding'])
        for asset in (profile, registration):
            if plan['files'].get(str(asset)) != file_sha(asset):
                raise ValueError(f'The frozen {asset.name} changed')
        case = row['slot']['id']
        metadata = read(profile)
        rows.append(export(plan, label, scores[case], members['cases'][case],
                           metadata['live_yaml_sha256'], plan['implementation_sha256']))
    print(json.dumps({'schema': 'contractedge.ordinary_comparability.v1',
                      'freeze_sha256': args.freeze, 'rows': rows}, indent=2))


if __name__ == '__main__':
    main()
