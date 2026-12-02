"""No-charge qualification of the official Live adapter and its one-shot binding."""
from contextlib import contextmanager
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import time
from types import SimpleNamespace

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_model, common_paid

SYSTEM = Path(__file__).resolve().parents[1]
PROFILE = SYSTEM/'configs/common-live-paid-research-5940.json'
MESSAGES = [
    {'role':'system','content':'Native Bash tool action'},
    {'role':'user','content':'Public task'},
    {'role':'assistant','content':'```bash\nprintf tool-output\n```'},
    {'role':'user','content':'tool-output\n<public_candidate_check>{"status":"OBSERVED_ASSERTION_FAIL"}</public_candidate_check>'},
]


@contextmanager
def fixture(content, *, include_usage=True, extra_bytes=None):
    arrived = []
    errors = []
    recorded = {'model':'deepseek-flash','id':'fixture','choices':[
        {'message':{'content':content},'finish_reason':'stop'}]}
    if include_usage:
        recorded['usage'] = {'prompt_tokens':35,'completion_tokens':6,'total_tokens':41}
    raw = extra_bytes if extra_bytes is not None else json.dumps(recorded).encode()

    class Receiver(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_POST(self):
            try:
                before = common_paid.read(self.server.run/'requests.json')[-1]
                calls = common_paid.read(self.server.run/'money.json')['calls']
                money = calls[-1]
                assert len(calls) == len(arrived) + 1
                assert before['dispatch_state']=='response_unknown' and money['status']=='RESERVED'
                assert self.headers['Authorization']=='Bearer fixture-without-provider-credentials'
                assert self.path=='/chat/completions'
                body = self.rfile.read(int(self.headers['Content-Length']))
                arrived.append(json.loads(body))
                assert (self.server.run/f'provider-attempts/{len(calls):02d}/request.body').read_bytes()==body
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Transfer-Encoding','chunked')
                self.send_header('Connection','close')
                self.end_headers()
                for part in (raw[:11],raw[11:76],raw[76:]):
                    if part:
                        self.wfile.write(f'{len(part):x}\r\n'.encode()+part+b'\r\n')
                self.wfile.write(b'0\r\n\r\n')
            except Exception as exc:
                errors.append(str(exc))
                raise

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1',0),Receiver) as server:
        worker = Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            yield server, f'http://127.0.0.1:{server.server_port}', raw, arrived
            assert not errors,errors
        finally:
            server.shutdown()
            worker.join()


def make_synthetic(tmp, endpoint, *, edit=None):
    profile = common_paid.read(PROFILE)
    profile['pricing']['usage_kind']='SYNTHETIC_LOCAL'
    if edit:
        edit(profile)
    return common_model.LiveModel(profile,endpoint,tmp,time.monotonic()+30,transport_fixture=True)


def test_chunked_live_text_keeps_exact_messages_and_usage(tmp_path):
    content = '```bash\nprintf "fixture"\n```'
    with fixture(content) as (server,url,raw,arrived):
        server.run=tmp_path
        model=make_synthetic(tmp_path,url)
        assert model.query(MESSAGES)=={'content':content}
        request,=arrived
        assert request=={'model':'deepseek-flash','messages':MESSAGES,'max_tokens':8192,
                         'temperature':0,'thinking':{'type':'disabled'}}
        assert request['messages'][-1]['content'].count('<public_candidate_check>')==1
        slot=tmp_path/'provider-attempts/01'
        assert (slot/'response.body').read_bytes()==raw
        transport=common_paid.read(slot/'transport_result.json')
        assert transport['headers']['Transfer-Encoding']=='chunked'
        assert transport['final_url']==url+'/chat/completions'
        call,=common_paid.read(tmp_path/'money.json')['calls']
        assert call['status']=='SETTLED' and call['charged_micro_cny']==35*2+6*8
        journal,=common_paid.read(tmp_path/'requests.json')
        assert journal['response_metadata']['finish_reason']=='stop'


@pytest.mark.parametrize('completion', [5, 8193])
def test_live_settles_verified_overage_and_preserves_usage_stop(tmp_path, completion):
    baseline = sum(len(message['content'].encode('utf-8')) for message in MESSAGES)
    usage = {'prompt_tokens': baseline + 1, 'completion_tokens': completion,
             'total_tokens': baseline + 1 + completion}
    raw = json.dumps({'model': 'deepseek-flash', 'choices': [
        {'message': {'content': 'fixture'}, 'finish_reason': 'stop'}], 'usage': usage}).encode()
    with fixture('fixture', extra_bytes=raw) as (server, url, _, arrived):
        server.run = tmp_path
        model = make_synthetic(tmp_path, url)
        if completion > model.profile['model']['max_output_tokens']:
            with pytest.raises(common_model.ProviderStop, match='usage exceeded'):
                model.query(MESSAGES)
            stop = common_paid.read(tmp_path/'provider_stop.json')
            assert stop['reason'] == 'PROVIDER_USAGE_EXCEEDS_RESERVATION'
        else:
            assert model.query(MESSAGES) == {'content': 'fixture'}
        assert len(arrived) == 1
        journal, = common_paid.read(tmp_path/'requests.json')
        assert journal['prompt_tokens_reserved'] == baseline
        assert journal['prompt_tokens_accounted'] == baseline + 1
        assert journal['output_tokens_accounted'] == completion
        assert model.budget.summary()['reserved_tokens'] == usage['total_tokens']
        call, = common_paid.read(tmp_path/'money.json')['calls']
        assert call['status'] == 'SETTLED'
        assert call['charged_micro_cny'] == (baseline + 1) * 2 + completion * 8


@pytest.mark.parametrize('missing',[True,False])
def test_unknown_usage_or_malformed_outer_json_retains_one_reservation(tmp_path,missing):
    # JSON string with a literal control character cannot be reclassified as model text.
    invalid = b'{"choices":[{"message":{"content":"x\r\ny"}}]}' if not missing else None
    with fixture('no action may run',include_usage=False,extra_bytes=invalid) as (server,url,raw,arrived):
        server.run=tmp_path
        model=make_synthetic(tmp_path,url)
        with pytest.raises(common_model.ProviderStop):
            model.query(MESSAGES)
        assert len(arrived)==1
        call,=common_paid.read(tmp_path/'money.json')['calls']
        assert call['status']==('USAGE_UNKNOWN' if missing else 'RESERVED')
        assert model.money.summary()['committed_micro_cny']==call['reserved_micro_cny']
        slot=tmp_path/'provider-attempts/01'
        assert (slot/'response.body').read_bytes()==raw
        journal,=common_paid.read(tmp_path/'requests.json')
        assert journal['dispatch_state']==('response_known' if missing else 'response_unknown')
        assert model.budget.summary()['reserved_tokens'] == (
            journal['prompt_tokens_reserved'] + journal['output_tokens_reserved'])


@pytest.mark.parametrize('limit,key',[
    ('wire_limit_bytes','WIRE_BYTE_LIMIT'),
    ('context_limit','CONTEXT_LIMIT'),
    ('fee_limit_micro_cny','RUN_FEE_LIMIT'),
    ('cumulative','REMAINING_AUTHORIZATION'),
])
def test_paid_adapter_boundary_refuses_overlimits_before_socket(tmp_path,limit,key):
    with fixture('must not be sent') as (_,url,_,arrived):
        def edit(profile):
            if limit=='cumulative':
                profile['pricing']['limit_cny']='0.01'
            else:
                profile['request_capacity'][limit]=1
        model=make_synthetic(tmp_path,url,edit=edit)
        with pytest.raises(common_model.BudgetStop,match=key):
            model.query(MESSAGES)
        assert arrived==[] and model.money.summary()['calls']==0


def test_official_endpoint_and_mode_cannot_be_substituted(tmp_path):
    real=common_paid.read(PROFILE)
    fake=copy.deepcopy(real)
    fake['pricing']['usage_kind']='SYNTHETIC_LOCAL'
    with pytest.raises(ValueError,match='accounting identity'):
        common_model.LiveModel(real,'http://127.0.0.1:9999',tmp_path,time.monotonic()+5,
                               transport_fixture=True)
    with pytest.raises(ValueError,match='registered official'):
        common_paid.bind(SimpleNamespace(endpoint='https://other.invalid'),real,tmp_path,{})
    with pytest.raises(ValueError,match='127.0.0.1'):
        common_model.LiveModel(fake,common_paid.OFFICIAL_ENDPOINT,tmp_path,time.monotonic()+5)


def test_authorization_checks_ledger_and_only_reads_private_key_at_boundary(tmp_path):
    from contractedge.graph_repair.state import write_json
    profile=common_paid.read(PROFILE)
    history=tmp_path/'prior.json'
    write_json(history,{'calls':[{'status':'SETTLED','charged_micro_cny':1_382_542},
                                 {'status':'RESERVED','reserved_micro_cny':153_116}]})
    key=tmp_path/'fixture-key'
    key.touch(mode=0o600)
    provider=tmp_path/'registration.json'
    write_json(provider,{'base_url':common_paid.OFFICIAL_ENDPOINT,'model':'deepseek-flash',
        'benchmark_dispatch_paused':False,'automatic_retry':False,'api_key_file':str(key)})
    auth=tmp_path/'authorization.json'
    out=tmp_path/'paid'
    payload={'schema':'contractedge.common_live_paid.v1','status':'AUTHORIZED','out':str(out),
       'endpoint':common_paid.OFFICIAL_ENDPOINT,'provider_config_sha256':file_sha(provider),
       'profile_sha256':file_sha(PROFILE),'case_id':'R3-KUSTOMIZE-5940',
       'max_calls':8,'cap_micro_cny':1_000_000,'run_id':'fixture','source':'fixture',
       'assets':{},'files':{str(PROFILE):file_sha(PROFILE)},'prior_ledgers':{str(history):file_sha(history)},
       'ledger_root':str(tmp_path),'ledger_patterns':['*/money.json'],
       'independent_cap_micro_cny':3_000_000,'historical_totals':{'known':1_382_542,'unknown':153_116}}
    write_json(auth,payload)
    args=SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT,authorization=auth,provider_config=provider,profile=PROFILE)
    bound=common_paid.bind(args,profile,out,{})
    assert bound.previous_available_micro_cny==1_464_342 and 'key_file' not in bound.receipt()
    with pytest.raises(ValueError,match='credential is invalid'):
        bound.credential()
    key.write_text('local-only-test-key')
    assert bound.credential()=='local-only-test-key'
    key.chmod(0o644)
    with pytest.raises(ValueError,match='private'):
        bound.credential()
    with pytest.raises(ValueError,match='single-run authorization'):
        common_paid.bind(args,profile,out.with_name('alternative'),{})

    common_paid.claim_run(out,bound)
    claim=out/'paid_claim.json'
    before=file_sha(claim)
    with pytest.raises(FileExistsError):
        common_paid.claim_run(out,bound)
    assert file_sha(claim)==before and not (out/'provider-attempts').exists()


    expanded_path=tmp_path/'expanded.json'
    expanded=common_paid.read(SYSTEM/'configs/common-live-paid-research-5940-call24.json')
    write_json(expanded_path,expanded)
    common_paid.validate_profile(expanded)
    args.profile=expanded_path
    payload.update(profile_sha256=file_sha(expanded_path),max_calls=24,cap_micro_cny=2_000_000)
    write_json(auth,payload)
    with pytest.raises(ValueError,match='legacy cumulative'):
        common_paid.bind(args,expanded,out,{})
    payload['schema']='contractedge.common_live_paid.independent.v1'
    write_json(auth,payload)
    with pytest.raises(ValueError,match='separate funding authorization'):
        common_paid.bind(args,expanded,out,{})
    payload['funding_cap_micro_cny']=2_000_000
    write_json(auth,payload)
    separately_funded=common_paid.bind(args,expanded,out,{})
    assert separately_funded.cap_micro_cny==2_000_000
    assert separately_funded.funding_mode=='INDEPENDENT_RUN'
    assert separately_funded.previous_unknown_micro_cny==153_116
    assert separately_funded.previous_available_micro_cny==1_464_342
    unsupported=copy.deepcopy(expanded)
    unsupported['budget']['calls']=25
    with pytest.raises(ValueError,match='paid profile'):
        common_paid.validate_profile(unsupported)
    unsupported=copy.deepcopy(expanded)
    unsupported['pricing']['limit_cny']='5.01'
    with pytest.raises(ValueError,match='paid run ceiling'):
        common_paid.validate_profile(unsupported)


def test_published_action_budget_diagnostic_has_narrow_independent_funding(tmp_path):
    from contractedge.graph_repair.state import write_json
    profile=common_paid.read(PROFILE)
    profile['case']={'id':'fixture','dataset_main':'a'*40,'dataset_release':'fixture-v1'}
    profile['research']={'editing':'native-shell','m4':{'kind':'published-build'}}
    profile['ordinary_batch']={'manifest':'manifest.json','sha256':'c'*64}
    profile['request_capacity']=dict(common_paid.RESEARCH_CAPACITY)
    profile['budget']={'calls':24,'tokens':1_600_000,'wall_seconds':3600,'finalization_seconds':180}
    profile['pricing']['limit_cny']='7.20'
    with pytest.raises(ValueError,match='paid run ceiling'):
        common_paid.validate_profile(profile)
    profile['action_budget_diagnostic']='published-build-24-v1'
    common_paid.validate_profile(profile)
    for field,value in (('ordinary_batch',None),('action_budget_diagnostic','other'),('m2',{})):
        modified=copy.deepcopy(profile)
        modified[field]=value
        with pytest.raises(ValueError,match='action budget diagnostic'):
            common_paid.validate_profile(modified)
    enlarged=copy.deepcopy(profile)
    enlarged['budget']['calls']=25
    with pytest.raises(ValueError,match='action budget diagnostic'):
        common_paid.validate_profile(enlarged)
    changed_fee=copy.deepcopy(profile)
    changed_fee['request_capacity']['fee_limit_micro_cny']=310_000
    with pytest.raises(ValueError,match='action budget diagnostic'):
        common_paid.validate_profile(changed_fee)

    path=tmp_path/'profile.json'
    first=tmp_path/'request.body'
    prior=tmp_path/'historical.json'
    key=tmp_path/'fixture-key'
    registration=tmp_path/'registration.json'
    authorization=tmp_path/'scope.json'
    out=tmp_path/'paid-fixture'
    write_json(path,profile)
    first.write_bytes(b'{"fixture":"first request"}')
    write_json(prior,{'calls':[]})
    key.touch(mode=0o600)
    write_json(registration,{'base_url':common_paid.OFFICIAL_ENDPOINT,'model':'deepseek-flash',
           'benchmark_dispatch_paused':False,'automatic_retry':False,'api_key_file':str(key)})
    record={'schema':common_paid.PUBLISHED_BUILD_SCHEMA,'status':'AUTHORIZED','out':str(out),
       'endpoint':common_paid.OFFICIAL_ENDPOINT,'provider_config_sha256':file_sha(registration),
       'profile_sha256':file_sha(path),'case_id':'fixture','dataset_main':'a'*40,'dataset_release':'fixture-v1',
       'max_calls':24,'cap_micro_cny':7_200_000,'funding_cap_micro_cny':7_200_000,'run_id':out.name,'source':'fixture',
       'assets':{},'files':{str(path):file_sha(path),str(first):file_sha(first)},
       'initial_request_sha256':file_sha(first),'initial_request':{'path':str(first),'sha256':file_sha(first)},
       'prior_ledgers':{str(prior):file_sha(prior)},'ledger_root':str(tmp_path),'ledger_patterns':['*/money.json'],
       'independent_cap_micro_cny':3_000_000,'historical_totals':{'known':0,'unknown':0}}
    args=SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT,authorization=authorization,
                         provider_config=registration,profile=path)
    write_json(authorization,record)
    with pytest.raises(ValueError,match='action budget diagnostic'):
        common_paid.bind(args,profile,out,{})
    record['action_budget_diagnostic']=profile['action_budget_diagnostic']
    write_json(authorization,record)
    bound=common_paid.bind(args,profile,out,{})
    assert bound.cap_micro_cny==7_200_000
    assert bound.funding_mode=='INDEPENDENT_PUBLISHED_BUILD'
    record['funding_cap_micro_cny']=7_199_999
    write_json(authorization,record)
    with pytest.raises(ValueError,match='separate funding authorization'):
        common_paid.bind(args,profile,out,{})


@pytest.mark.parametrize('known_usage', [True, False])
def test_m1_stage_shares_live_call_cap_and_stops_before_second_dispatch(tmp_path, known_usage):
    from contractedge.experiments import m1

    request = m1.request_for({'documents': []}, {'m1': 'evidence-roles', **m1.MODEL_PROFILE})
    with fixture('{"requirements":[],"unresolved_questions":[]}', include_usage=known_usage) as (
            server, url, _, arrived):
        server.run = tmp_path
        model = make_synthetic(tmp_path, url, edit=lambda profile: profile['budget'].update(calls=1))
        if known_usage:
            model.query_stage(request, 65536)
            with pytest.raises(common_model.BudgetStop):
                model.query(MESSAGES)
            assert model.money.summary()['pending_calls'] == 0
        else:
            with pytest.raises(common_model.ProviderStop, match='reservation retained'):
                model.query_stage(request, 65536)
            assert model.money.summary()['pending_calls'] == 1
        assert model.n_calls == model.money.summary()['calls'] == 1
        assert len(arrived) == 1 and arrived[0]['response_format'] == {'type': 'json_object'}
        assert not (tmp_path / 'provider-attempts/02').exists()


def test_fusion_cannot_dispatch_using_previous_research_schema(tmp_path):
    from contractedge.graph_repair.state import write_json
    provider = tmp_path / 'provider.json'
    write_json(provider, {'base_url': common_paid.OFFICIAL_ENDPOINT, 'model': 'deepseek-flash',
                          'benchmark_dispatch_paused': False, 'automatic_retry': False})
    auth = tmp_path / 'authorization.json'
    write_json(auth, {'schema': common_paid.INITIAL_RETRIEVAL_SCHEMA})
    args = SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT, authorization=auth, provider_config=provider)
    with pytest.raises(ValueError, match='own independent authorization'):
        common_paid.bind(args, {'research_fusion': {}}, tmp_path / 'not-created', {})
    assert not (tmp_path / 'not-created').exists()


@pytest.mark.parametrize("paired", [False, True])
def test_fusion_binding_authorizes_only_the_frozen_stage_and_paths(tmp_path, paired):
    profile = common_paid.read(PROFILE)
    profile['case']['dataset_main'] = 'a' * 40
    profile['initial_retrieval'] = True
    profile['budget']['calls'] = 12
    profile['pricing']['limit_cny'] = '3.60'
    profile['request_capacity'] = common_paid.RESEARCH_CAPACITY
    files = {name: tmp_path / name for name in ('first', 'packet', 'resources', 'parser')}
    for name, path in files.items():
        path.write_text(name)
    profile['research_fusion'] = {'resources': {'sha256': file_sha(files['resources'])}}
    profile['research']['m1']['sha256'] = file_sha(files['packet'])
    if paired:
        files['pair'] = tmp_path / 'pair.json'
        files['pair'].write_text('{}')
        profile['budget'] = {'calls':24,'tokens':1_600_000,'wall_seconds':3600,'finalization_seconds':180}
        profile['pricing']['limit_cny'] = '7.20'
        profile['fusion_pair'] = {'arm':'RESEARCH','manifest':files['pair'].name,'sha256':file_sha(files['pair']),
                                  'implementation_sha256':'1'*64}
    profile_path = tmp_path / 'profile.json'
    profile_path.write_text(json.dumps(profile))
    registry = tmp_path / 'provider.json'
    key = tmp_path / 'empty-key'
    key.touch(mode=0o600)
    registry.write_text(json.dumps({
        'base_url': common_paid.OFFICIAL_ENDPOINT, 'model': 'deepseek-flash',
        'benchmark_dispatch_paused': False, 'automatic_retry': False, 'api_key_file': str(key),
    }))
    history = tmp_path / 'history.json'
    history.write_text('{"calls":[]}')
    output = tmp_path / 'registered'
    assets = {'m1_packet': str(files['packet']), 'research_resources': str(files['resources']),
              'm2_go_parser': str(files['parser'])}
    approval = tmp_path / 'approval.json'
    auth = {
        'schema': common_paid.FUSION_SCHEMA, 'status': 'AUTHORIZED', 'out': str(output),
        'endpoint': common_paid.OFFICIAL_ENDPOINT, 'provider_config_sha256': file_sha(registry),
        'profile_sha256': file_sha(profile_path), 'case_id': profile['case']['id'],
        'run_id': output.name, 'source': 'synthetic validation only', 'max_calls': 12,
        'cap_micro_cny': 3_600_000, 'funding_cap_micro_cny': 3_600_000, 'assets': assets,
        'files': {str(f): file_sha(f) for f in files.values()},
        'initial_request': {'sha256': file_sha(files['first']), 'path': str(files['first'])},
        'initial_request_sha256': file_sha(files['first']), 'dataset_main': profile['case']['dataset_main'],
        'prior_ledgers': {str(history): file_sha(history)}, 'ledger_root': str(tmp_path),
        'ledger_patterns': [], 'independent_cap_micro_cny': 3_000_000,
        'historical_totals': {'known': 0, 'unknown': 0},
    }
    args = SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT, authorization=approval,
                           provider_config=registry, profile=profile_path)
    if paired:
        approval.write_text(json.dumps(auth))
        with pytest.raises(ValueError, match='own independent authorization'):
            common_paid.bind(args, profile, output, assets)
        assets['fusion_pair'] = str(files['pair'])
        auth.update(schema=common_paid.FUSION_PAIR_SCHEMA,max_calls=24,cap_micro_cny=7_200_000,
                    funding_cap_micro_cny=7_200_000,arm='BASELINE')
        auth['files'][str(profile_path)] = file_sha(profile_path)
        approval.write_text(json.dumps(auth))
        with pytest.raises(ValueError, match='frozen arm'):
            common_paid.bind(args, profile, output, assets)
        auth['arm'] = 'RESEARCH'
    approval.write_text(json.dumps(auth))
    binding = common_paid.bind(args, profile, output, assets)
    expected_mode = 'INDEPENDENT_RESEARCH_FUSION_PAIR' if paired else 'INDEPENDENT_RESEARCH_FUSION'
    assert binding.funding_mode == expected_mode
    assert binding.initial_request_sha256 == file_sha(files['first'])
    del auth['files'][str(files['packet'])]
    approval.write_text(json.dumps(auth))
    with pytest.raises(ValueError, match='exact stage'):
        common_paid.bind(args, profile, output, assets)
    assert not output.exists()

def test_m1_leaves_twenty_three_live_calls_on_same_adapter_and_deadline(tmp_path):
    from contractedge.experiments import m1

    request = m1.request_for({'documents': []}, {'m1': 'evidence-roles', **m1.MODEL_PROFILE})
    response = '{"requirements":[],"unresolved_questions":[]}'
    with fixture(response) as (server, url, _, arrived):
        server.run = tmp_path
        def budget(profile):
            profile['budget']['calls'] = 24
            profile['pricing']['limit_cny'] = '7.20'
        model = make_synthetic(tmp_path, url, edit=budget)
        deadline = model.deadline
        model.query_stage(request, 65536)
        for _ in range(23):
            model.query(MESSAGES)
        with pytest.raises(common_model.BudgetStop):
            model.query(MESSAGES)
        assert model.deadline == deadline
        assert model.n_calls == len(arrived) == model.money.summary()['calls'] == 24
        assert not (tmp_path / 'provider-attempts/25').exists()
        assert 'response_format' in arrived[0]
        assert all('response_format' not in wire for wire in arrived[1:])
