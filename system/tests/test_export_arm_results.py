"""Exercise evidence-based result export for ordinary arm states."""
from hashlib import sha256
import json
from pathlib import Path
import sys

import jsonschema
import pytest

RELEASE = Path(__file__).resolve().parents[1] / 'release'
sys.path.insert(0, str(RELEASE))
from export_arm_results import collect_arm, statistics_for  # noqa: E402

SCHEMA = json.loads((RELEASE/'result_contract_v2.json').read_bytes())
TAG = 'fixture.BASELINE'
DIGEST = 'a' * 64
IDENTITY = {'case_id':'fixture','arm':'BASELINE','system_commit':'b'*40,
            'implementation_sha256':DIGEST,'dataset_commit':'c'*40,
            'case_version':'fixture-v1','freeze_sha256':DIGEST,'pair_key_sha256':DIGEST}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value)+'\n')


@pytest.fixture
def evidence(tmp_path):
    batch = tmp_path/'batch'
    batch.mkdir()
    live, score = batch/'live-example', batch/'score-example'
    profile = str(batch/'profile.json')
    slot = {'live_out':str(live),'score_out':str(score),'profile':profile,
            'score_assets':{'adapter_sha256':DIGEST},'case_binding':{'source_sha256':DIGEST}}
    plan = {'slots':{TAG:{'slot':slot}},'files':{profile:DIGEST}}
    def export(*, reference=None, qualification=True):
        row = collect_arm(plan=plan,tag=TAG,batch=batch,identity=IDENTITY,reference=reference,
                         qualification=qualification)
        jsonschema.validate(row,SCHEMA)
        for section in ('identity','state','accounting','resources','time','patch','gt'):
            assert all(f'{section}.{field}' in row['null_reasons']
                       for field, value in row[section].items() if value is None)
        return row
    return batch, live, score, export


def test_unstarted_arm_retains_plan(evidence):
    _, _, _, export = evidence
    row = export(qualification=False)
    assert row['state']['execution'] == 'UNSTARTED'
    assert row['accounting']['model_requests_dispatched'] == 0
    assert row['state']['score_calls_confirmed'] == 0
    assert row['null_reasons']['identity.candidate_tree'] == 'NOT_STARTED'
    scores = statistics_for([row], 150)
    assert scores['planned'] == 150
    assert scores['independent_pass'] == 0
    assert scores['rates_over_planned']['independent_pass'] == 0
    assert scores['empty_patch'] == {
        'count': 0, 'observed_sealed_patches': 0, 'missing_from_plan': 150, 'rate_over_observed': None,
    }
    assert scores['observations']['f1']['missing_from_plan'] == 150


@pytest.mark.parametrize('outcome', ['PASS','SEMANTIC_FAIL','BUILD_FAIL'])
def test_verified_delivery_and_score_preserve_raw_outcome(evidence, outcome):
    batch, live, score, export = evidence
    patch = sha256(b'').hexdigest()
    live.mkdir()
    (live/'candidate.patch').write_bytes(b'')
    write(live/'writer_closure.json', {'dispatch_closed':True,'remaining':[]})
    write(live/'delivery.json',{'status':'EMPTY_PATCH','candidate_tree':'b'*40,
                               'replay_tree':'b'*40,'patch_sha256':patch,'paths':[]})
    write(live/'generation_closed.json', {'closed':True,'model_calls':1,
                                          'transport_entries':1,'run_status':'Submitted'})
    write(live/'result.json', {'run_status':'Submitted','elapsed_seconds':19})
    write(live/'provider-attempts/01/transport_entry.json',{})
    write(live/'money.json', {'calls':[{'status':'SETTLED','reserved_micro_cny':300000,
          'charged_micro_cny':1000,'usage':{'prompt_tokens':30,'completion_tokens':4,
                    'prompt_cache_hit_tokens':20,'prompt_cache_miss_tokens':10}}],
          'limit_micro_cny':7200000})
    tools=live/'tools.jsonl'
    tools.write_text(json.dumps({'command':'ce-public','sequence':1,
                                 'start_monotonic':10,'end_monotonic':14})+'\n')
    write(live/'public-checks/1/launcher/process-started.json',{})
    raw = score/'independent-score/score.json'
    write(raw, {'status':outcome})
    write(score/'RESULT.json', {'status':outcome,'reason':'fixture','patch_sha256':patch,
                                'scorer_invocations':1,'score_sha256':sha256(raw.read_bytes()).hexdigest()})
    logs = batch.parent/'logs'
    write(logs/f'{TAG}.preflight.started.json',{'utc':'2026-01-01T00:00:00+00:00'})
    write(logs/f'{TAG}.score.exit.json',{'elapsed_seconds':11})
    write(logs/f'{TAG}.completion.json',{'utc':'2026-01-01T00:00:33+00:00','status':'COMPLETED'})
    gt = {'candidate_sha256':patch,'broken_sha256':DIGEST,'metric':'patch_line_prf_v1',
          'status':'COMPUTED','reference_sha256':DIGEST,'precision':0,'recall':0,'f1':0}
    row = export(reference=gt)
    assert row['state']['score_status_raw'] == outcome
    assert row['state']['behavior'] == ('UNKNOWN' if outcome == 'BUILD_FAIL' else outcome)
    assert row['state']['legal_delivery']
    assert row['state']['score_receipt_verified'] is True
    assert statistics_for([export(qualification=False)], 1)['score_result_coverage'] == 1
    assert row['time']['controller_seconds'] == 19
    assert row['time']['public_execution_seconds'] == 4
    assert row['time']['score_seconds'] == 11
    assert row['time']['start_to_receipt_seconds'] == 33
    assert row['accounting']['provider_input_tokens'] == 30
    assert row['accounting']['provider_cache_hit_tokens'] == 20
    assert row['accounting']['provider_cache_miss_tokens'] == 10
    assert row['patch']['empty_patch'] and row['patch']['changed_files'] == 0
    assert row['gt']['status'] == 'COMPUTED'
    assert statistics_for([row], 1)['official_rows'] == 0
    assert export(reference={**gt,'broken_sha256':'x'})['gt']['reason']=='GT_IDENTITY_MISMATCH'
    write(raw,{'status':'mutated'})
    assert export()['state']['behavior']=='UNKNOWN'


def test_tool_stop_admission_and_unknown_settlement(evidence):
    batch, live, score, export = evidence
    write(live/'provider-attempts/01/transport_entry.json',{})
    write(live/'admission_stop.json',{'reason':'CONTEXT_LIMIT'})
    write(live/'result.json',{'run_status':'ToolStop','detail':'write refused'})
    write(live/'money.json',{'calls':[{'status':'RESERVED','reserved_micro_cny':300000}]})
    write(score/'INVOCATION.json',{'start_intent':True})
    write(batch.parent/'logs/BATCH_TERMINAL.json',{'slots':{TAG:{'status':'EXCEPTION_STOP'}}})
    row=export(qualification=False)
    assert row['state']['execution']=='TECHNICAL_STOP'
    assert row['state']['score_calls_confirmed'] is None
    assert row['accounting']['confirmed_transport_entries']==1
    assert row['accounting']['model_requests_dispatched'] is None
    assert row['accounting']['admission_reason']=='CONTEXT_LIMIT'
    assert row['accounting']['requests_refused_before_dispatch']==1
    assert row['accounting']['unknown_reserved_micro_cny']==300000
    assert row['null_reasons']['accounting.provider_input_tokens']=='NOT_REPORTED'


def test_reported_usage_is_independent_of_settlement(evidence):
    _, live, _, export = evidence
    attempt = live/'provider-attempts/01'
    write(attempt/'transport_entry.json',{})
    write(attempt/'http.json',{'status':200})
    response = attempt/'response.body'
    write(response,{'usage':{'prompt_tokens':40,'completion_tokens':8,
                             'prompt_cache_hit_tokens':28,'prompt_cache_miss_tokens':12}})
    write(attempt/'transport_result.json',{'response_sha256':sha256(response.read_bytes()).hexdigest()})
    write(live/'money.json',{'calls':[{'status':'RESERVED','reserved_micro_cny':300000}]})
    write(live/'generation_closed.json',{'closed':True,'transport_entries':1})
    row = export()['accounting']
    assert row['provider_input_tokens']==40 and row['settled_requests']==0
    assert row['unknown_reserved_micro_cny']==300000
    assert row['provider_usage_by_transport'][0]['prompt_cache_hit_tokens']==28
    write(response,{'usage':{'prompt_tokens':600}})
    assert export()['accounting']['provider_input_tokens'] is None



def test_corrupt_receipt_keeps_planned_arm_unknown(evidence):
    _, live, _, export = evidence
    live.mkdir()
    (live/'money.json').write_text('{')
    row=export()
    assert row['state']['execution']=='UNKNOWN'
    assert row['null_reasons']['accounting.model_requests_dispatched']=='EVIDENCE_READ_FAILED'


def test_process_uses_dispatched_wire_and_final_seal_identity(evidence, tmp_path):
    from export_arm_results import export_files

    batch, live, _, export = evidence
    observation = json.dumps({'source_sha256': DIGEST})
    action = {'sequence': 1, 'system_observation': observation, 'start_monotonic': 2, 'end_monotonic': 3}
    write(live/'tools.jsonl', action)
    write(live/'candidate-checks/actions.jsonl', {
        'action': 1, 'status': 'EXECUTED', 'source_sha256': DIGEST, 'closure_confirmed': True,
        'observation': {'source_sha256': DIGEST},
    })
    write(live/'writer_closure.json', {'dispatch_closed': True, 'remaining': []})
    live.joinpath('candidate.patch').write_bytes(b'')
    delivery = {'status': 'EMPTY_PATCH', 'candidate_tree': 'd'*40, 'replay_tree': 'd'*40,
                'patch_sha256': sha256(b'').hexdigest(), 'paths': [], 'final_source_sha256': DIGEST}
    write(live/'delivery.json', delivery)
    for index, instant, messages in [
            (1, 1, [{'role': 'user', 'content': 'initial task'}]),
            (2, 4, [{'role': 'user', 'content': f'<public_candidate_check>\n{observation}\n</public_candidate_check>'}])]:
        attempt = live/'provider-attempts'/f'{index:02}'
        body = attempt/'request.body'
        write(body, {'messages': messages})
        write(attempt/'transport_entry.json', {'body_sha256': sha256(body.read_bytes()).hexdigest(),
                                                'start_monotonic': instant})
    write(live/'generation_closed.json', {'closed': True, 'transport_entries': 2})
    row = export(qualification=False)
    assert row['process']['first_edit_after_request'] == 1
    assert row['process']['substantive_change_count'] == 1
    assert row['process']['public_feedback_dispatched'] is True
    assert row['process']['final_candidate_publicly_checked'] is True
    write(live/'delivery.json', {**delivery, 'final_source_sha256': 'e'*64})
    assert export()['process']['final_candidate_publicly_checked'] is False
    write(live/'provider-attempts/02/request.body', {'messages': []})
    assert export()['process']['public_feedback_dispatched'] is None
    report = {'arms': [row], 'statistics': statistics_for([row], 150)}
    out = tmp_path/'output'
    export_files(out, report, batch)
    assert 'process.first_edit_after_request' in (out/'arms.csv').read_text()
    assert json.loads((out/'statistics.json').read_text())['planned'] == 150
    with pytest.raises(ValueError, match='outside'):
        export_files(batch/'output', report, batch)


@pytest.mark.parametrize(('reason', 'expected'), [
    ('CONTEXT_LIMIT', True),
    ('Live request capacity refusal: CONTEXT_LIMIT', True),
    ('Live request capacity refusal: WIRE_BYTE_LIMIT, CONTEXT_LIMIT, RUN_FEE_LIMIT', True),
    ('Live request capacity refusal: CONTEXT_LIMIT, REMAINING_AUTHORIZATION', True),
    ('Live request capacity refusal: WIRE_BYTE_LIMIT, RUN_FEE_LIMIT', False),
    ('Live request capacity refusal: NOT_CONTEXT_LIMIT', False),
    ('Live request capacity refusal: CONTEXT_LIMIT_UNRELATED', False),
    ('Other failure: CONTEXT_LIMIT', False),
    ('CONTEXT_LIMIT, RUN_FEE_LIMIT', False),
    ('Global model calls budget exhausted: required=25, allowed=24, gap=1', False),
])
def test_export_context_receipt_matches_only_explicit_capacity_codes(evidence, reason, expected):
    _, live, _, export = evidence
    write(live/'admission_stop.json', {'reason': reason, 'state': 'not_sent'})
    write(live/'result.json', {'run_status': 'BudgetStop', 'detail': reason})
    row = export(qualification=False)
    assert row['process']['context_limit'] is expected
    assert row['accounting']['admission_reason'] == reason
    assert row['accounting']['requests_refused_before_dispatch'] == 1
    assert row['process']['request_budget_exhausted'] is reason.startswith('Global model calls budget exhausted:')
    assert row['state']['behavior'] == 'UNKNOWN'
    assert row['state']['pass'] is None


def test_unstarted_case_with_no_receipts_does_not_claim_evidence(evidence):
    _, _, _, export = evidence
    assert export()['process']['context_limit'] is None


def test_explicit_result_uses_declared_replay_project_and_requires_its_digest(tmp_path):
    from export_arm_results import process_view
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.source.snapshot import compute_snapshot
    import export_research_feedback as feedback

    base = tmp_path / 'clean-broken'
    source = base / 'source' / 'project'
    source.mkdir(parents=True)
    fixture = source / 'example.go'
    fixture.write_bytes(b'package example\n')
    final = source_tree_sha(source)
    digest = compute_snapshot(source).snapshot_id
    write(base / 'workspace.json', {'source_root': str(source)})
    (tmp_path / 'candidate.patch').write_bytes(b'')
    write(tmp_path / 'writer_closure.json', {'dispatch_closed': True, 'remaining': []})
    delivery = {'status': 'EMPTY_PATCH', 'candidate_tree': 'b' * 40, 'replay_tree': 'b' * 40,
                'patch_sha256': sha256(b'').hexdigest(), 'paths': [], 'final_source_sha256': final}
    write(tmp_path / 'delivery.json', delivery)
    write(tmp_path / 'tools.jsonl', {'sequence': 1, 'public_execution_receipt': {
        'execution_status': 'EXECUTION_PASS', 'snapshot_id': digest}})
    event = {'source_sha256': final, 'snapshot': digest, 'status': 'OBSERVED_MATCH'}

    def check():
        row = process_view(tmp_path, True, {'closed': True, 'transport_entries': 0}, {}, {}, delivery)
        return row['final_candidate_publicly_checked'], feedback.final_check(tmp_path, [event])

    assert check() == (True, 'OBSERVED_MATCH')
    assert feedback.final_check(tmp_path, [{**event, 'snapshot': 'c' * 64}]) == 'NOT_CHECKED'
    write(tmp_path / 'tools.jsonl', {'sequence': 1, 'public_execution_receipt': {
        'execution_status': 'EXECUTION_FAILED', 'snapshot_id': 'f' * 64}})
    assert check() == (False, 'OBSERVED_MATCH')  # Explicit receipt and feedback are independent.
    fixture.write_bytes(b'package changed\n')
    assert check() == (None, None)
    fixture.write_bytes(b'package example\n')
    write(base / 'workspace.json', {'source_root': str(base / 'source')})
    assert check() == (None, None)  # Do not try other children when the binding fails.


def test_replay_root_cannot_escape_or_fall_back_on_invalid_metadata(tmp_path):
    from export_arm_results import sealed_replay_snapshot
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.source.snapshot import compute_snapshot

    base = tmp_path / 'clean-broken'
    plain = base / 'source'
    other = tmp_path / 'elsewhere'
    for root in (plain, other):
        root.mkdir(parents=True)
        (root / 'x').write_bytes(b'one')
    source_hash = source_tree_sha(plain)
    assert source_hash == source_tree_sha(other)
    snapshot = compute_snapshot(plain).snapshot_id
    assert sealed_replay_snapshot(tmp_path, source_hash) == snapshot
    metadata = base / 'workspace.json'
    write(metadata, {'source_root': str(plain)})
    assert sealed_replay_snapshot(tmp_path, source_hash) == snapshot
    for path in [str(other), str(plain / '..' / 'source'), str(plain / 'missing'),
                 str(plain / 'x'), '', 'source', None, 123]:
        write(metadata, {'source_root': path})
        assert sealed_replay_snapshot(tmp_path, source_hash) is None
    for malformed in (b'{', b'{}', b'[]'):
        metadata.write_bytes(malformed)
        assert sealed_replay_snapshot(tmp_path, source_hash) is None
    metadata.unlink()
    write(other / 'meta.json', {'source_root': str(plain)})
    metadata.symlink_to(other / 'meta.json')
    assert sealed_replay_snapshot(tmp_path, source_hash) is None
    metadata.unlink()
    (other / 'meta.json').unlink()
    alias = plain / 'alias'
    alias.symlink_to(other, target_is_directory=True)
    write(metadata, {'source_root': str(alias)})
    assert sealed_replay_snapshot(tmp_path, source_hash) is None
    alias.unlink()
    (plain / 'sub').mkdir()
    child = plain / 'sub' / 'child'
    child.mkdir()
    (child / 'x').write_bytes(b'one')
    assert source_tree_sha(child) == source_hash
    alias.symlink_to(plain / 'sub', target_is_directory=True)
    write(metadata, {'source_root': str(alias / 'child')})
    assert sealed_replay_snapshot(tmp_path, source_hash) is None
    alias.unlink()
    plain.rename(base / 'backup')
    plain.symlink_to(other, target_is_directory=True)
    write(metadata, {'source_root': str(plain)})
    assert sealed_replay_snapshot(tmp_path, source_hash) is None
    metadata.unlink()
    assert sealed_replay_snapshot(tmp_path, source_hash) is None
