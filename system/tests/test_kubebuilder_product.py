import base64
import time
from types import SimpleNamespace

import pytest

from contractedge.execution import kubebuilder_product as product
from contractedge.graph_repair.harness import common_checks, post_edit_public_pair as pair

DEPLOYMENT = f'apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: {product.DEPLOYMENT}\n'
POLICY = 'apiVersion: networking.k8s.io/v1\nkind: NetworkPolicy\nmetadata:\n  name: public-policy\n'
REQUIREMENT = 'With networkPolicy.enable=false omit the policy. With networkPolicy.enable=true include it.'


def packet(deliver=True):
    source = {'document': 'task', 'start_line': 1 if deliver else 2,
              'end_line': 1 if deliver else 2, 'quote': REQUIREMENT}
    return {'clear_requirements': [{'type': 'change', 'sources': [source]}]}


def frame(name, exit_code=0, out='', err=''):
    return '\t'.join([name, str(exit_code), *(
        base64.b64encode(value.encode()).decode() for value in (out, err))])


def test_selection_requires_both_verified_conditions():
    assert product.select(packet(), REQUIREMENT)
    assert not product.select(packet(False), REQUIREMENT)
    short = packet()
    short['clear_requirements'][0]['sources'][0]['quote'] = 'networkPolicy.enable=false'
    assert not product.select(short, REQUIREMENT)


@pytest.mark.parametrize(('text','enabled','state'), [
    ('', False, 'INVALID_RENDER_OUTPUT'),
    ('invalid: [', False, 'INVALID_RENDER_OUTPUT'),
    ('---\n', False, 'INVALID_RENDER_OUTPUT'),
    (DEPLOYMENT + '---\n' + POLICY, False, 'PUBLIC_CONTENT_MISMATCH'),
    (DEPLOYMENT, False, 'PUBLIC_CONDITIONS_MET'),
    (DEPLOYMENT, True, 'PUBLIC_CONTENT_MISMATCH'),
    (POLICY, True, 'PUBLIC_CONTENT_MISMATCH'),
    (DEPLOYMENT + '---\n' + POLICY, True, 'PUBLIC_CONDITIONS_MET'),
])
def test_public_content_is_not_inferred_from_render_exit(text, enabled, state):
    assert product.check_render(text, enabled)['status'] == state


def test_matrix_render_errors_and_unrun_stages(tmp_path):
    compile_failed = product.evaluate(frame('compile', 1, err='type mismatch'), tmp_path)
    assert compile_failed['stages']['compile']['status'] == 'CANDIDATE_COMPILE_FAILED'
    assert compile_failed['stages']['false']['status'] == 'NOT_RUN'
    stages = [frame('compile'), frame('driver'), frame('scaffold'),
              frame('false', 1, err='template/example.yaml: invalid syntax'),
              frame('true', 1, err='template/example.yaml: invalid syntax')]
    receipt = product.evaluate('\n'.join(stages), tmp_path)
    assert receipt['status'] == 'EXECUTION_FAILED'
    assert receipt['stages']['true']['status'] == 'RENDER_FAILED'
    assert receipt['stages']['false']['diagnostic_source'] == 'product/false.error'
    assert receipt['independent_semantic_evaluation'] == 'NOT_RUN'
    with pytest.raises(ValueError, match='Incomplete'):
        product.evaluate('\n'.join(stages[:-1]), tmp_path)


def test_infrastructure_and_missing_closure(tmp_path):
    receipt = product.evaluate(frame('compile', 127), tmp_path)
    assert receipt['status'] == 'INFRA_ERROR'
    with pytest.raises(ValueError, match='terminal receipt'):
        product.project(tmp_path, {'runtime_cleanup':{'status':'UNCONFIRMED'}})


def test_profile_rejects_wrong_arm_and_options():
    p = {pair.MARKER: pair.PRODUCT_PAIR, product.OPTION: product.VERSION,
         'case': {'id': product.CASE}, 'fusion_pair': {'arm': 'TREATMENT'},
         'public_execution_feedback': 'public-execution-receipt-v1',
         'research_fusion': {}, 'research': {'m4': {'kind': 'unregistered'}},
         'shared_public': {'kind':'published-build', 'scenario': product.SCENARIO}}
    pair.verify_profile(p, 'TREATMENT')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, pair.OPTION: pair.POLICY}, 'TREATMENT')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, 'fusion_pair': {'arm': 'CONTROL'}}, 'CONTROL')
    with pytest.raises(ValueError):
        pair.verify_profile({**p, 'case': {'id': 'different'}}, 'TREATMENT')


def test_model_description_retains_baseline_before_opt_in():
    shell = SimpleNamespace(scenario=product.SCENARIO)
    policy = {'allowed_paths':['pkg/*.go'],'forbidden_paths':['**/*_test.go']}
    old = common_checks.PublishedBuildChecks.task(shell,'PUBLIC TASK', policy)
    shell.runner = SimpleNamespace(kubebuilder_product=True)
    new = common_checks.PublishedBuildChecks.task(shell,'PUBLIC TASK', policy)
    assert 'A successful build confirms compilation only.' in old
    assert 'generate one Helm chart' in new
    assert 'Allowed implementation paths: `pkg/*.go`.' in old and 'Allowed implementation paths: `pkg/*.go`.' in new


def test_stale_published_observation_refused(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    environment = tmp_path / 'environment.json'
    environment.write_text('{}')
    runner = SimpleNamespace(kubebuilder_product=True,
        observe=lambda *args: {'snapshot_id':'prior-snapshot',
                               'runtime_cleanup':{'status':'OWNED_CONTAINERS_CLOSED'}})
    check = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path, out=tmp_path, runner=runner,
        environment=environment, environment_sha256=product.file_sha(environment),
        scenario=product.SCENARIO)
    (source / 'note.go').write_text('package fixture\n')
    with pytest.raises(ValueError, match='does not bind'):
        check.observe(1, time.monotonic()+60)


def test_changed_public_asset_is_refused(tmp_path):
    for relative in product.ASSETS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('replacement')
    with pytest.raises(ValueError, match='public asset differs'):
        product.verify_assets(product.CASE, product.SOURCE, tmp_path)
