"""Exercise research-only decisions and public render checks without a provider."""
import base64
import json
from pathlib import Path

import pytest

from contractedge.graph_repair.harness import investigation as inv, public_feedback as fb
from contractedge.graph_repair.harness import rendered_checks as rc

BOM = 'R3-YTT-1000'
MERGE = 'R3-YTT-550'
CDK = 'R3-CDK8S-327'
TRAIT = 'R3-KUBEVELA-7041'


def test_repeated_shell_is_replaced_only_after_same_snapshot_and_success(tmp_path):
    window = inv.Window(tmp_path/'journal', efficient=True)
    output = 'result\n' * 850
    row = dict(sequence=1, output=output, command='cat source', returncode=0)
    first = window.shell(row, 'snap', 50000)
    (tmp_path/'journal').write_text(json.dumps(row)+'\n')
    again = {**row, 'sequence':2}
    assert 'Already shown' in window.shell(again, 'snap', 50000)
    assert again['same_output_as'] == 1
    assert window.read('ce-page '+row['shell_page']['key']+' 0', 'snap')['returncode'] == 0
    assert 'Already shown' not in window.shell({**row, 'returncode':1}, 'snap', 50000)
    assert 'Already shown' not in window.shell({**row, 'output':output+'new'}, 'snap', 50000)
    assert 'Already shown' not in window.shell(row, 'next', 50000)
    assert len(first.encode()) <= inv.PAGE


def test_decision_progress_is_not_a_forced_edit(tmp_path):
    w = inv.Window(tmp_path/'log', efficient=True)
    row = {'sequence':1,'returncode':0,'output':'result'}
    assert 'ce-edit' not in w.note(row, 22, 80000)
    assert 'ce-edit' in w.note(row, 12, 50000)
    assert 'ce-edit' not in w.note(row, 11, 49000)
    w.edited()
    assert 'ce-edit' not in w.note(row, 8, 43000)
    assert 'submit' in w.note(row, 2, 4000)
    assert inv.Window(tmp_path/'old').note(row, 8, 12345)==inv.budget_note(8, 12345)


def test_typed_bom_and_malformed_yaml():
    text = """apiVersion: v1
kind: ConfigMap
metadata: {name: ce-ytt-utf8-bom, namespace: benchmark}
data: {rendered: declarative}
"""
    assert not rc.yaml_issues('bom','control',text)
    assert rc.yaml_issues('bom','trigger',text.replace('declarative','true'))
    for bad in ('a: 1\na: 2', 'a: &x [*x]', 'a: !!python/object:X {}', '['*80+']'*80):
        with pytest.raises(ValueError):
            rc.yaml_issues('bom','trigger',bad)


def test_process_failure_distinct_from_success():
    row = {'stdout':'','stderr':'','exit_code':1}
    assert fb.check(BOM,{'control':row,'trigger':row})['trigger']==['render_failed']
    with pytest.raises(ValueError):
        fb.check(BOM,{'control':row,'trigger':{**row,'exit_code':False}})
    assert rc.yaml_issues('release','trigger','apiVersion: v1\nkind: Namespace\nmetadata: {name: ns}')


def test_annotation_type_and_affinity_parent():
    def annotation(v):
        doc = 'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: contractedge-cdk8s-trigger\n  annotations:\n    contractedge.example/feature-enabled: '+v+'\n'
        return {'name':'trigger','exit_code':0,'files':[{'yaml_b64':base64.b64encode(doc.encode()).decode()}]}
    assert rc.issues('annotation','trigger',annotation('on'))
    assert not rc.issues('annotation','trigger',annotation('"on"'))
    patch = {'metadata':{'labels':{'contractedge':'affinity'}}}
    obj = {'error':'','patch':patch}
    assert not rc.issues('affinity','omitted-terms',obj)
    patch['spec']={'template':{'spec':{'affinity':{'nodeAffinity':{rc.PARENT:{}}}}}}
    assert rc.issues('affinity','omitted-terms',obj)
    assert rc.issues('affinity','declared-terms',obj)
    patch['spec']['template']['spec']['affinity']['nodeAffinity'][rc.PARENT]['nodeSelectorTerms']=[
        {'matchExpressions':[{'key':'kubernetes.io/arch','operator':'Exists'}]}]
    assert not rc.issues('affinity','declared-terms',obj)


@pytest.mark.parametrize('case', [BOM, MERGE, CDK, TRAIT])
def test_new_observations_bound_to_exact_scenario_and_snapshot(tmp_path, case):
    rule = fb.EXTENDED_RULES[case]
    assert case not in fb.rules(fb.VERSION)
    base = dict(case_id=case, status='EXECUTION_PASS', hidden_semantic_evaluation='NOT_RUN')
    obs = dict(base, schema_version='ce.public_observation.v1', snapshot_id='s', process_status=base['status'],
               runtime_cleanup={'status':'OWNED_CONTAINERS_CLOSED'}, source_unchanged_by_public_build=True,
               launcher=dict(timed_out=False, returncode=0))
    (tmp_path/'observation.json').write_text(json.dumps(obs))
    raw = tmp_path/'raw'
    raw.mkdir()
    stage = dict(scenario=rule.scenario, exit_code=0, timed_out=False, output_limited=False)
    receipt = dict(base, private_materials_loaded=False, scenarios=[stage])
    (raw/'public_execution.json').write_text(json.dumps(receipt))
    rows = {m:dict(name=m, exit_code=1, error='untrusted value') for m in rule.modes}
    matrix = (dict(observations=list(rows.values())) if case in (CDK, TRAIT) else
              dict(case_id=case, schema='contractedge.production_process_observation.v1', observations=rows))
    stdout = raw/(rule.scenario+'.stdout')
    stdout.write_text(json.dumps(matrix))
    result = fb.evaluate(case, tmp_path, 's')
    assert set(result) == set(rule.modes) and all(result.values())
    assert 'untrusted' not in json.dumps(result)
    assert fb.evaluate(case, tmp_path, 'stale') is None
    if case in (CDK, TRAIT):
        matrix['observations'][1] = matrix['observations'][0]
    else:
        matrix['case_id'] = 'other'
    stdout.write_text(json.dumps(matrix))
    assert fb.evaluate(case, tmp_path, 's') is None


def test_comparison_requires_verified_matched_pairs(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'release'))
    from compare_research_outcomes import compare

    def arm(role, status, cost, f1):
        return dict(schema='contractedge.ordinary_arm_result.v2', qualification_only=False,
                    identity=dict(case_id=BOM, arm=role, run_id='run'+role, score_id='score'+role,
                                  pair_key_sha256='a'*64, score_adapter_sha256='b'*64, case_version='1',
                                  implementation_sha256='c'*64, dataset_commit='d'*40),
                    state=dict(execution='COMPLETED', behavior=status, score_calls_confirmed=1,
                               score_receipt_verified=True, legal_delivery=True, replayed=True, score_status_raw=status),
                    accounting=dict(settled_micro_cny=cost, usage_origin='PROVIDER_REPORTED',
                                    model_requests_dispatched=1, confirmed_transport_entries=1,
                                    settled_requests=1, unknown_reserved_micro_cny=0, unknown_reservations=0,
                                    provider_input_tokens=100, provider_output_tokens=10),
                    gt=dict(metric='patch_line_prf_v1', status='COMPUTED', f1=f1, precision=f1, recall=f1,
                            candidate_sha256='e'*64, base_sha256='f'*64, reference_sha256='1'*64),
                    patch=dict(sha256='e'*64), time=dict(controller_seconds=2))
    a = arm('BASELINE', 'SEMANTIC_FAIL', 10, .25)
    b = arm('RESEARCH', 'PASS', 7, .5)
    result = compare([BOM, TRAIT], [a, b])
    assert result['planned'] == 2 and result['paired']['pass']['higher'] == 1
    assert result['paired']['settled_micro_cny']['mean_delta'] == -3
    assert result['paired']['f1']['mean_delta'] == .25
    with pytest.raises(ValueError):
        compare([BOM], [a, a, b])
    b['accounting']['unknown_reservations'] = 1
    b['gt']['reference_sha256'] = '2'*64
    partial = compare([BOM], [a, b])['paired']
    assert partial['pass']['n'] == 1 and partial['f1']['n'] == 0
    assert partial['settled_micro_cny']['mean_delta'] is None
    b['state']['score_receipt_verified'] = False
    assert compare([BOM], [a, b])['paired']['pass']['n'] == 0
    b['state']['score_receipt_verified'] = True
    b['identity']['pair_key_sha256'] = '3'*64
    assert compare([BOM], [a, b])['paired']['pass']['n'] == 0
