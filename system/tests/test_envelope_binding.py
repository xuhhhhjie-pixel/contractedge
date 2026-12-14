"""The extended independent scoring budget must see the frozen file registry."""
from pathlib import Path
import json
import sys

import pytest

SYSTEM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYSTEM/'release'))

import recovery_score as recovery
import score_admin
import technical_stop_continuation as tc
from score_time_envelope import CASE
from supplemental_score_launch import score_timeout
from tests.test_score_time_envelope import route, checksum, ASSETS


@pytest.fixture
def launch_input(route, tmp_path):
    target = tmp_path / 'routes'
    target.mkdir()
    adapter = target / 'adapter.json'
    adapter.write_text(json.dumps(route))
    helper = SYSTEM / 'release' / 'score_time_envelope.py'
    files = {str(tmp_path / route[k]['path']): route[k]['sha256'] for k in ASSETS}
    files.update({str(adapter):checksum(adapter), str(helper):checksum(helper)})
    images = dict.fromkeys(route['score_time_envelope']['runtime_images'].values(), 'sha256:'+'c'*64)
    plan = dict(case_id=CASE, score_timeout_seconds=5550, adapter_path=str(adapter),
                adapter_sha256=checksum(adapter), images=images)
    return plan, files


def test_binding_order_keeps_files_and_envelope_before_writing(tmp_path, launch_input, monkeypatch):
    plan, files = launch_input
    stage = tmp_path / 'prepared'
    delivery = {'replay_tree':'a'*40}
    # Reproduce the historical call with no actual Docker, score or claim.
    with pytest.raises(KeyError, match='files'):
        score_timeout(plan)
    seen = []
    def require_resources(candidate):
        assert not stage.exists()
        seen.append(score_timeout(candidate))
    monkeypatch.setattr(score_admin, 'verify_resources', require_resources)
    score_admin.write_binding(stage, plan, files, delivery, 'b'*64)
    assert seen == [5550]
    receipt = stage / 'DELIVERY_RECEIPT.json'
    saved = json.loads((stage / 'FREEZE.json').read_text())
    assert saved['files'] == {**files, str(receipt):checksum(receipt)}
    assert score_timeout(saved) == 5550
    assert str(receipt) not in files
    with pytest.raises(FileExistsError):
        monkeypatch.setattr(score_admin, 'verify_resources', score_timeout)
        score_admin.write_binding(stage, plan, files, delivery, 'b'*64)


@pytest.mark.parametrize('invalid', ['adapter', 'shim', 'helper', 'timeout', 'images', 'case', 'digest'])
def test_rejected_route_leaves_no_binding(tmp_path, launch_input, monkeypatch, invalid):
    plan, files = launch_input
    stage = tmp_path / 'prepared'
    if invalid == 'adapter':
        files.pop(plan['adapter_path'])
    elif invalid == 'shim':
        files.pop(str(tmp_path/'transport_shim'))
    elif invalid == 'helper':
        files.pop(str(SYSTEM/'release'/'score_time_envelope.py'))
    elif invalid == 'timeout':
        plan['score_timeout_seconds'] += 1
    elif invalid == 'images':
        plan['images'].popitem()
    elif invalid == 'case':
        plan['case_id'] = 'another-case'
    elif invalid == 'digest':
        Path(plan['adapter_path']).write_bytes(b'{}')
    monkeypatch.setattr(score_admin, 'verify_resources', score_timeout)
    with pytest.raises(ValueError):
        score_admin.write_binding(stage, plan, files, {'replay_tree':'a'*40}, 'b'*64)
    assert not stage.exists()


def test_default_timeout_unchanged(tmp_path, monkeypatch):
    stage = tmp_path / 'prepared'
    seen = []
    monkeypatch.setattr(score_admin, 'verify_resources', lambda p:seen.append(score_timeout(p)))
    score_admin.write_binding(stage, {}, {}, {'replay_tree':'a'*40}, 'b'*64)
    assert seen == [900]
    assert list(json.loads((stage/'FREEZE.json').read_text())['files']) == [str(stage/'DELIVERY_RECEIPT.json')]


def stopped():
    return dict(slot=CASE+'.BASELINE',
                terminal={'state':'STOPPED', 'slots':{CASE+'.BASELINE':{
                    'status':'EXCEPTION_STOP', 'detail':CASE+'.BASELINE score-bind exited 1'}}},
                generation={'closed':True, 'run_status':'BudgetStop', 'model_calls':24, 'transport_entries':24},
                result={'run_status':'BudgetStop', 'detail':'Global model calls budget exhausted: required=25, allowed=24, gap=1'},
                admission={'state':'not_sent', 'reason':'Global model calls budget exhausted: required=25, allowed=24, gap=1'},
                profile={'budget':{'calls':24}}, steps=24)


def test_only_unscored_envelope_rejection_for_original_budget():
    recovery.require_envelope_stop(**stopped())
    assert tc.ENVELOPE_POLICY not in {tc.RESOURCE_POLICY, tc.TIMEOUT_POLICY, tc.BUILD_POLICY, tc.NULL_POLICY}
    assert recovery.ENVELOPE_STOP not in {recovery.TOOL_STOP, recovery.RESOURCE_STOP}


@pytest.mark.parametrize('section,key,value', [
    ('terminal','state','COMPLETED'), ('terminal','slots',{}),
    ('generation','run_status','ToolStop'), ('generation','model_calls',25),
    ('generation','transport_entries',23), ('generation','closed',1),
    ('generation','model_calls',24.0), ('generation','transport_entries',24.0),
    ('result','run_status','Submitted'), ('result','detail','Memory error'),
    ('admission','state','sent'), ('admission','reason','CONTEXT_LIMIT'),
    ('profile','budget',{'calls':26}), ('profile','budget',{'calls':24.0}),
])
def test_different_terminal_or_budget_is_not_recoverable(section,key,value):
    fields = stopped()
    fields[section][key] = value
    with pytest.raises(ValueError):
        recovery.require_envelope_stop(**fields)


def test_scope_and_action_count_do_not_expand():
    for kwargs in ({'slot':'OTHER.BASELINE'}, {'steps':23}, {'steps':True}):
        with pytest.raises(ValueError):
            recovery.require_envelope_stop(**{**stopped(), **kwargs})


def historical_failure(admin, launcher):
    return f"""Traceback (most recent call last):
  File "{admin}", line 176, in <module>
    main()
  File "{admin}", line 163, in main
    verify_resources(plan)
  File "{launcher}", line 130, in verify_resources
    score_timeout(freeze)
  File "{launcher}", line 125, in score_timeout
    freeze['files'], freeze['images'])
KeyError: 'files'
"""


def test_archived_error_requires_the_entire_bound_trace(tmp_path):
    admin = tmp_path/'release'/'score_admin.py'
    launcher = tmp_path/'scripts'/'supplemental_score_launch.py'
    trace = historical_failure(admin, launcher)
    expected = {str(admin):recovery.PRIOR_SCORE_ADMIN_SHA,
                str(launcher):recovery.PRIOR_SCORE_LAUNCH_SHA}
    recovery.require_envelope_trace(trace, admin, expected)
    for variant in (trace[:25], trace.replace('files','images'), trace.splitlines()[-1],
                    trace+'other', trace.replace('line 163','line 172'),
                    trace.replace('scripts/', 'unbound/'), trace.replace('verify_resources(plan)','pass')):
        with pytest.raises(ValueError):
            recovery.require_envelope_trace(variant, admin, expected)
    for bad in [dict(), {**expected, str(admin):'a'*64}, {**expected, str(launcher):'b'*64}]:
        with pytest.raises(ValueError):
            recovery.require_envelope_trace(trace, admin, bad)


def test_next_unit_starts_with_the_unstarted_partner():
    units = [{'number':n,'slots':[{'arm':'BASELINE', 'case':c, 'slot':c+'.BASELINE'}
                                 for c in group]} for n, group in enumerate([(CASE,'Y'),('Z','W')],1)]
    selection = {'units':[{'planning_unit':u['number'],'case_order':[s['case'] for s in u['slots']],
                   'arm_order':[{k:s[k] for k in ('case','arm')} for s in u['slots']],
                   'planning_seed_only':100+u['number']} for u in units]}
    tail = tc.suffix(selection, {'units':units}, {'original_unit':1,'stopped_slot':CASE+'.BASELINE'})
    assert [x['case_order'] for x in tail] == [['Y'],['Z','W']]
    assert [x['planning_seed_only'] for x in tail] == [101,102]


@pytest.mark.parametrize('mutation', ['case','timeout','wrong-type','assets','adapter','image','metadata','file'])
def test_bound_route_must_match_original_contract(launch_input, mutation):
    plan, files = launch_input
    source = {**plan, 'files':files}
    asset = {k:source[k] for k in ('score_timeout_seconds','files','images','adapter_sha256')}
    row = dict(id=CASE, score_assets=asset)
    recovery.require_envelope_registration(row, source)
    if mutation == 'case':
        row['id'] = 'Other'
    elif mutation == 'timeout':
        source['score_timeout_seconds'] = 900
    elif mutation == 'wrong-type':
        asset['score_timeout_seconds'] = float(plan['score_timeout_seconds'])
    elif mutation == 'assets':
        asset['files'] = {}
    elif mutation == 'adapter':
        asset['adapter_sha256'] = 'b'*64
    elif mutation == 'image':
        asset['images'] = {}
    elif mutation == 'metadata':
        source['result_contract'] = {}
    elif mutation == 'file':
        Path(plan['adapter_path']).write_text('{}')
    with pytest.raises(ValueError):
        recovery.require_envelope_registration(row, source)


def test_additional_invocation_artifact_blocks_first_score(tmp_path):
    slot = CASE+'.BASELINE'
    logs = tmp_path/'logs'
    batch = tmp_path/'batch'
    logs.mkdir()
    batch.mkdir()
    target = batch/'score-example'
    for ext in ('exit.json','started.json','process.json','stdout','stderr'):
        (logs/(slot+'.score-bind.'+ext)).write_text('binding')
    records = recovery.timeout_bind_files(logs, slot)
    recovery.gate.no_original_score(batch, slot, target, records)
    later = logs/(slot+'.score.started.json')
    later.touch()
    with pytest.raises(ValueError):
        recovery.gate.no_original_score(batch, slot, target, records)
    later.unlink()
    target.mkdir()
    with pytest.raises(ValueError):
        recovery.gate.no_original_score(batch, slot, target, records)
