import json
from pathlib import Path

import pytest

CHECK = json.loads((Path(__file__).parents[1] / 'configs/live-research-6237/secret-merge-v1.json').read_text())
HEADER = 'apiVersion: v1\nkind: Secret\nmetadata: {name: credentials}\n'
VALID = HEADER + 'stringData: {existing: retained, generated: live, shared: new}\n'


def evaluate(text, *, override=VALID, error=''):
    from contractedge.graph_repair.harness.bridge_checks import evaluate_matrix
    return evaluate_matrix(CHECK, json.dumps({
        'schema': 'contractedge.production_generation_observation.v1',
        'case_id': CHECK['binding']['case_id'],
        'observations': {'control': {'manifest': VALID, 'error': ''},
                         'control_configmap': {'manifest': VALID, 'error': ''},
                         'trigger': {'manifest': text, 'error': error},
                         'override': {'manifest': override, 'error': ''}},
    }).encode())


@pytest.mark.parametrize('text,expected,code', [
    (VALID, 'PASS', 'VALUE_MATCH'),
    (HEADER + 'data: {existing: cmV0YWluZWQ=, generated: bGl2ZQ==}', 'PASS', 'VALUE_MATCH'),
    (HEADER + 'data: {existing: b2xk}\nstringData: {existing: retained, generated: live}', 'PASS', 'VALUE_MATCH'),
    (HEADER + 'stringData: {generated: live}', 'FAIL', 'FIELD_MISSING'),
    (HEADER + 'data: {existing: b2xk, generated: bGl2ZQ==}', 'FAIL', 'VALUE_MISMATCH'),
    (HEADER + 'data: {existing: "%%%", generated: bGl2ZQ==}', 'UNOBSERVED', 'SECRET_INVALID_BASE64'),
    (HEADER + 'data: {existing: 1}', 'UNOBSERVED', 'SECRET_TYPE_MISMATCH'),
    (VALID + '---\napiVersion: v1\nkind: ConfigMap\nmetadata: {name: credentials}', 'PASS', 'VALUE_MATCH'),
    (VALID + '---\n' + VALID, 'UNOBSERVED', 'OBJECT_AMBIGUOUS'),
    ('', 'UNOBSERVED', 'ARTIFACT_NOT_GENERATED'),
    ('foo: [', 'UNOBSERVED', 'YAML_PARSE_ERROR'),
    (HEADER + 'stringData: {existing: lost, existing: retained, generated: live}',
     'UNOBSERVED', 'YAML_PARSE_ERROR'),
])
def test_matrix_checks_effective_secret_bytes(text, expected, code):
    result = evaluate(text)
    row = result['assertion_observations'][0]
    assert (row['state'], row['code']) == (expected, code)
    assert row['expected'] == 'retained'
    if expected == 'PASS':
        assert row['actual'] == 'retained'


def test_generator_overlap_compares_effective_value():
    result = evaluate(VALID, override=HEADER + 'data: {shared: bmV3}\nstringData: {shared: old, existing: retained}')
    assert result['status'] == 'OBSERVED_ASSERTION_FAIL'
    losing = result['assertion_observations'][2]
    assert (losing['state'], losing['actual'], losing['expected']) == ('FAIL', 'old', 'new')


def test_render_error_does_not_mean_assertion_failure():
    result = evaluate('', error='render failed')
    assert result['status'] == 'CHECK_RUNTIME_ERROR'
    assert [r['state'] for r in result['assertion_observations']] == ['UNOBSERVED', 'UNOBSERVED', 'PASS', 'PASS']


def test_missing_and_malformed_producer_not_pass():
    from contractedge.graph_repair.harness.bridge_checks import evaluate_matrix
    assert evaluate_matrix(CHECK, None)['status'] == 'UNOBSERVED'
    assert evaluate_matrix(CHECK, b'{"case_id":"other"}')['status'] == 'CHECK_ARTIFACT_INVALID'
    assert evaluate_matrix(CHECK, b'{"case_id":"one","case_id":"two"}')['status'] == 'CHECK_ARTIFACT_INVALID'


def test_reducer_does_not_carry_candidate_failure_forward(tmp_path):
    from contractedge.graph_repair.harness.research_fusion import Feedback
    feedback = Feedback(tmp_path, CHECK['id'], 'broken', CHECK)
    bad = {'source_sha256': 'broken', **evaluate(HEADER + 'stringData: {generated: live}')}
    live = {'source_sha256': 'candidate', **evaluate(VALID)}
    assert feedback.observe('broken', bad)['changes'][0]['to'] == 'FAIL_AT_SNAPSHOT'
    assert feedback.observe('candidate', bad)['status'] == 'STALE_EVIDENCE'
    assert feedback.observe('candidate', live)['changes'][0]['to'] == 'PASS_AT_SNAPSHOT'


@pytest.mark.parametrize('exit_code,launcher_error,timed_out,limited,status', [
    (83, 1, False, False, 'CHECK_BUILD_FAILED'),
    (22, 1, False, False, 'CHECK_EXECUTION_FAILED'),
    (0, 1, False, False, 'INFRA_BRIDGE_RECEIPT'),
    (0, 0, True, False, 'CHECK_TIMEOUT'),
    (0, 0, False, True, 'CHECK_OUTPUT_LIMIT'),
    (0, 0, False, False, 'UNOBSERVED'),
])
def test_execution_status_never_implies_behavior(exit_code, launcher_error, timed_out, limited, status):
    from contractedge.graph_repair.harness.bridge_checks import interpret_execution
    receipt = {'case_id': CHECK['binding']['case_id'], 'status': 'EXECUTION_PASS',
               'private_materials_loaded': False, 'hidden_semantic_evaluation': 'NOT_RUN',
               'scenarios': [{'scenario': CHECK['binding']['scenario'], 'exit_code': exit_code,
                              'timed_out': timed_out, 'output_limited': limited}]}
    result = interpret_execution(CHECK, receipt, None, {'returncode': launcher_error, 'timed_out': False})
    assert result['status'] == status
    assert 'assertion_observations' not in result


def test_registered_binding_rejects_wrong_manifest_or_fixtures():
    from contractedge.graph_repair.harness.bridge_checks import validate_check
    spec = {'id': CHECK['id']}
    validate_check(CHECK, spec, CHECK['binding'], CHECK['members'])
    with pytest.raises(ValueError, match='identity differs'):
        validate_check(CHECK, spec, {**CHECK['binding'], 'case_id': 'other'}, CHECK['members'])
    with pytest.raises(ValueError, match='identity differs'):
        validate_check(CHECK, spec, CHECK['binding'], {})


@pytest.mark.parametrize('status', ['UNOBSERVED', 'INFRA_BRIDGE_RECEIPT', 'CHECK_ARTIFACT_INVALID'])
def test_unknown_and_infrastructure_feedback_through_live_renderer_and_serializer(tmp_path, status):
    from types import SimpleNamespace

    from minisweagent.agents.default import DefaultAgent
    from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
    from contractedge.graph_repair.harness.common_model import LocalChatProvider
    from contractedge.graph_repair.harness.research_fusion import Feedback
    from contractedge.model.provider import ModelRequest

    prior = 'broken'
    candidate = 'candidate'
    reducer = Feedback(tmp_path, CHECK['id'], prior, CHECK)
    reducer.observe(prior, {'source_sha256': prior, **evaluate(HEADER + 'stringData: {generated: live}')})
    result = {'source_sha256': candidate, 'status': status}
    note = {'result': result, 'reducer': reducer.observe(candidate, result)}
    stub = SimpleNamespace(get_template_vars=lambda: {})
    template = DefaultAgent(stub, stub).render_template(
        OBSERVATION_TEMPLATE, output={'system_observation': json.dumps(note)})
    provider = LocalChatProvider('http://127.0.0.1:1/v1', tmp_path/'never-called', 0)
    req = ModelRequest(model='deepseek-flash', prompt_version='fixture-live',
                       messages=({'role': 'user', 'content': template},), max_output_tokens=10)
    prepared = provider.prepare_request(req)
    text = json.loads(prepared.body)['messages'][0]['content']
    parsed = json.loads(text.split('<public_candidate_check>', 1)[1].split('</public_candidate_check>', 1)[0])
    assert parsed['result']['status'] == status
    assert parsed['reducer']['stale_from_previous']
    assert len(parsed['reducer']['coverage']['unknown']) == 4
    assert parsed['reducer']['coverage']['failed'] == parsed['reducer']['coverage']['observed_pass'] == []
    assert not (tmp_path/'never-called').exists()
