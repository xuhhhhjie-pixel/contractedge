"""Exercises the public-build check gate with the real snapshot identities."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_checks, common_entry, common_paid
from contractedge.source.snapshot import compute_snapshot


def test_published_build_runs_once_on_changed_source_and_keeps_build_scope(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'example.go').write_text('package example\n')
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    observed = []
    bad_receipt = False

    def observe(workspace, output):
        snapshot = compute_snapshot(source).snapshot_id
        observed.append((workspace, snapshot))
        output.mkdir(parents=True)
        (output / 'raw').mkdir()
        (output / 'raw/public_execution.json').write_text(json.dumps({
            'status': 'EXECUTION_PASS', 'private_materials_loaded': False,
            'scenarios': [{'scenario': 'compile', 'exit_code': 0,
                           'timed_out': False, 'output_limited': False}],
        }))
        return {'status':'EXECUTION_PASS', 'snapshot_id':('wrong' if bad_receipt else snapshot),
                'launcher':{'returncode':0, 'timed_out':False},
                'runtime_cleanup':{'status':'OWNED_CONTAINERS_CLOSED'}}

    checker = common_checks.PublishedBuildChecks(source=source, workspace=tmp_path/'candidate',
        out=tmp_path, runner=SimpleNamespace(observe=observe), environment=env,
        environment_sha256=file_sha(env), scenario='compile')
    assert (tmp_path / 'candidate-checks/actions.jsonl').read_bytes() == b''
    assert checker.observe(1, float('inf')) == (None, True)
    assert observed == []
    (source/'example.go').write_text('package example\n// neutral\n')
    note, closed = checker.observe(2, float('inf'))
    assert closed and len(observed) == 1
    note = json.loads(note)
    assert note['source_sha256'] == common_checks.source_tree_sha(source)
    assert note['public_snapshot_id'] == observed[0][1]
    assert note['status'] == 'EXECUTION_PASS'
    assert note['scope'] == 'PUBLISHED_BUILD_ONLY'
    assert note['scenarios'][0]['scenario'] == 'compile'
    assert checker.observe(3, float('inf')) == (None, True)
    assert len(observed) == 1
    env.write_text('changed')
    (source/'example.go').write_text('package example\n// another change\n')
    with pytest.raises(ValueError, match='environment identity'):
        checker.observe(4, float('inf'))
    env.write_text('{}')
    bad_receipt = True
    with pytest.raises(ValueError, match='current candidate'):
        checker.observe(5, float('inf'))


def test_control_published_build_prompt_does_not_create_action_log(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'example.go').write_text('package example\n')
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    checker = common_checks.PublishedBuildChecks(
        source=source, workspace=tmp_path/'candidate', out=tmp_path,
        runner=SimpleNamespace(), environment=env,
        environment_sha256=file_sha(env), scenario='compile', record_actions=False)
    assert (tmp_path / 'candidate-checks' / 'registration.json').is_file()
    assert not (tmp_path / 'candidate-checks' / 'actions.jsonl').exists()
    with pytest.raises(ValueError, match='disabled'):
        checker.observe(1, float('inf'))


def test_published_build_keeps_local_mode_and_binds_paid_identity(tmp_path):
    prepared = Path(__file__).resolve().parents[1] / 'configs/common-live-m2-off-loopback.json'
    profile = json.loads(prepared.read_bytes())
    profile.update(research={'editing':'native-shell',
        'm4':{'kind':'published-build','environment_sha256':'0'*64,'scenario':'compile'}})
    path = tmp_path / 'profile.json'
    path.write_text(json.dumps(profile))
    assert common_entry.load_profile(path)['research'] == profile['research']
    path.write_text(json.dumps({**profile, 'm2_prefer': True}))
    with pytest.raises(ValueError, match='Published build qualification'):
        common_entry.load_profile(path)
    profile['pricing']['usage_kind'] = 'PROVIDER_REPORTED'
    path.write_text(json.dumps(profile))
    with pytest.raises(ValueError, match='frozen release and implementation'):
        common_entry.load_profile(path)
    profile['case'].update(dataset_main='a'*40, dataset_release='fixture-v1', public_manifest_sha256='c'*64)
    profile['implementation_sha256'] = 'b'*64
    path.write_text(json.dumps(profile))
    assert common_entry.load_profile(path) == profile


def test_paid_published_build_cannot_use_an_existing_funding_schema(tmp_path):
    prepared = Path(__file__).resolve().parents[1] / 'configs/common-live-m2-off-loopback.json'
    profile = json.loads(prepared.read_bytes())
    profile['pricing']['usage_kind'] = 'PROVIDER_REPORTED'
    profile['research'] = {'editing':'native-shell',
        'm4':{'kind':'published-build','environment_sha256':'0'*64,'scenario':'compile'}}
    registration, authorization = (tmp_path/name for name in ('registration.json','authorization.json'))
    registration.write_text(json.dumps({'base_url':common_paid.OFFICIAL_ENDPOINT,'model':'deepseek-flash',
                                        'benchmark_dispatch_paused':False,'automatic_retry':False}))
    authorization.write_text(json.dumps({'schema':'contractedge.common_live_paid.independent.v1'}))
    args = SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT,authorization=authorization,provider_config=registration)
    with pytest.raises(ValueError, match='dedicated independent authorization'):
        common_paid.bind(args,profile,tmp_path/'unused',{})


@pytest.fixture
def bound_build(tmp_path):
    from copy import deepcopy

    prepared = Path(__file__).resolve().parents[1] / 'configs/common-live-m2-off-loopback.json'
    profile = json.loads(prepared.read_bytes())
    profile['pricing'].update(usage_kind='PROVIDER_REPORTED',limit_cny='0.30')
    profile['research'] = {'editing':'native-shell',
        'm4':{'kind':'published-build','environment_sha256':'0'*64,'scenario':'compile'}}
    profile['case'].update(id='fixture-go',dataset_main='a'*40,dataset_release='fixture-v1',
                           public_manifest_sha256='c'*64)
    profile['implementation_sha256']='b'*64
    path,registration,authorization,key,history,initial = (tmp_path/name for name in (
        'profile.json','provider.json','authorization.fixture','empty','history.json','initial.body'))
    path.write_text(json.dumps(profile))
    key.touch(mode=0o600)
    registration.write_text(json.dumps({'base_url':common_paid.OFFICIAL_ENDPOINT,'model':'deepseek-flash',
            'benchmark_dispatch_paused':False,'automatic_retry':False,'api_key_file':str(key)}))
    history.write_text('{"calls":[]}')
    messages=[{'role':'system','content':'One fenced action'},{'role':'user','content':'Fixture task'}]
    initial.write_text(json.dumps({'model':'deepseek-flash','messages':messages,'max_tokens':8192,
                                   'temperature':0,'thinking':{'type':'disabled'}},ensure_ascii=False))
    out=tmp_path/'use-once'
    payload={'schema':common_paid.PUBLISHED_BUILD_SCHEMA,'status':'AUTHORIZED','source':'temporary unit fixture',
        'out':str(out),'endpoint':common_paid.OFFICIAL_ENDPOINT,'provider_config_sha256':file_sha(registration),
        'profile_sha256':file_sha(path),'case_id':'fixture-go','dataset_main':'a'*40,'dataset_release':'fixture-v1',
        'max_calls':profile['budget']['calls'],'cap_micro_cny':300000,'funding_cap_micro_cny':300000,
        'run_id':out.name,'assets':{},'initial_request_sha256':file_sha(initial),
        'initial_request':{'path':str(initial),'sha256':file_sha(initial)},'files':{str(initial):file_sha(initial)},
        'prior_ledgers':{str(history):file_sha(history)},'ledger_root':str(tmp_path),
        'ledger_patterns':['*/money.json'],'independent_cap_micro_cny':3000000,
        'historical_totals':{'known':0,'unknown':0}}
    def save_auth(edits=None):
        current=deepcopy(payload)
        if edits:
            current.update(edits)
        authorization.write_text(json.dumps(current))
    def bind(**overrides):
        args={'endpoint':common_paid.OFFICIAL_ENDPOINT,'authorization':authorization,
              'provider_config':registration,'profile':path}
        args.update(overrides.pop('arg_changes',{}))
        return common_paid.bind(SimpleNamespace(**args),overrides.pop('profile',profile),
                                overrides.pop('out',out),overrides.pop('assets',{}))
    save_auth()
    return SimpleNamespace(profile=profile,out=out,path=path,initial=initial,bind=bind,
                           save_auth=save_auth,messages=messages)


def test_published_build_authorization_and_exact_once(bound_build):
    fixture=bound_build
    binding=fixture.bind()
    assert binding.funding_mode=='INDEPENDENT_PUBLISHED_BUILD'
    assert binding.initial_request_sha256==file_sha(fixture.initial)
    with pytest.raises(ValueError,match='explicit authorization'):
        fixture.bind(arg_changes={'authorization':None})
    with pytest.raises(ValueError,match='actual dispatch'):
        fixture.bind(out=fixture.out.with_name('different'))
    with pytest.raises(ValueError,match='authorized input paths'):
        fixture.bind(assets={'private':'invalid'})
    for edits, pattern in [
        ({'status':'PENDING'},'actual dispatch'),
        ({'funding_cap_micro_cny':299999},'separate funding'),
        ({'case_id':'different'},'actual dispatch'),
        ({'dataset_main':'d'*40},'loaded profile, release and run ID'),
        ({'dataset_release':'different'},'loaded profile, release and run ID'),
        ({'run_id':'different'},'loaded profile, release and run ID'),
        ({'initial_request':{}},'frozen first request'),
    ]:
        fixture.save_auth(edits)
        with pytest.raises(ValueError,match=pattern):
            fixture.bind()
    fixture.save_auth()
    fixture.initial.write_text('tampered')
    with pytest.raises(ValueError,match='frozen file changed'):
        fixture.bind()
    common_paid.claim_run(fixture.out,binding)
    common_paid.durable_json(fixture.out/'generation_closed.json',{'closed':True})
    with pytest.raises(FileExistsError):
        common_paid.claim_run(fixture.out,binding)
    assert not (fixture.out/'provider-attempts').exists()


class InMemoryReply:
    status = 200
    headers = {}

    def __init__(self, content):
        import io

        self.body = io.BytesIO(content)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.body.close()

    def read(self, size=None):
        return self.body.read(size)

    def geturl(self):
        return common_paid.OFFICIAL_ENDPOINT+'/chat/completions'


@pytest.mark.parametrize('mode', ['settled','no-usage','uncertain','changed-first','per-request',
                                 'cumulative-fee','cumulative-token','calls','time'])
def test_paid_build_uses_shared_admission_and_settlement(bound_build, monkeypatch, mode):
    import time
    from urllib.error import URLError
    from contractedge.experiments import m1
    from contractedge.graph_repair.harness import common_model

    f = bound_build
    answered = []
    profile = f.profile
    if mode == 'per-request':
        profile['request_capacity']['fee_limit_micro_cny'] = 1
    if mode == 'cumulative-token':
        profile['budget']['tokens'] = 8250
    if mode == 'calls':
        profile['budget']['calls'] = 1
    f.path.write_text(json.dumps(profile))
    f.save_auth({'profile_sha256':file_sha(f.path),'max_calls':profile['budget']['calls']})
    binding = f.bind()
    common_paid.claim_run(f.out,binding)
    response = {'model':'deepseek-flash','choices':[{'message':{'content':'fixture'},'finish_reason':'stop'}]}
    if mode != 'no-usage':
        response['usage'] = {'prompt_tokens':25,'completion_tokens':6,'total_tokens':31}
    raw=json.dumps(response).encode()

    def open_memory(request, *, timeout):
        assert timeout > 0
        answered.append(request.data)
        assert request.full_url==common_paid.OFFICIAL_ENDPOINT+'/chat/completions'
        if mode == 'uncertain':
            raise URLError('fixture interruption')
        return InMemoryReply(raw)

    monkeypatch.setattr(m1,'build_opener',lambda *_:SimpleNamespace(open=open_memory))
    monkeypatch.setattr(common_paid.PaidBinding,'credential',lambda _: 'in-memory-placeholder')
    deadline = time.monotonic()+10
    model = common_model.LiveModel(profile,common_paid.OFFICIAL_ENDPOINT,f.out,deadline,binding=binding)
    if mode == 'changed-first':
        changed = f.messages + [{'role':'user','content':'different identity'}]
        with pytest.raises(common_model.ProviderStop,match='first Live request'):
            model.query(changed)
        assert not answered and model.money.summary()['calls']==0
        return
    if mode in {'per-request','time'}:
        if mode=='time':
            model.deadline=time.monotonic()-1
        with pytest.raises(common_model.BudgetStop,match='RUN_FEE_LIMIT|time budget'):
            model.query(f.messages)
        assert not answered and model.money.summary()['calls']==0
        return
    if mode in {'no-usage','uncertain'}:
        with pytest.raises(common_model.ProviderStop):
            model.query(f.messages)
        call,=common_paid.read(f.out/'money.json')['calls']
        assert len(answered)==1 and call['status']==('USAGE_UNKNOWN' if mode=='no-usage' else 'RESERVED')
        assert model.money.summary()['committed_micro_cny']==call['reserved_micro_cny']
        return
    assert model.query(f.messages)=={'content':'fixture'}
    assert answered==[f.initial.read_bytes()]
    call,=common_paid.read(f.out/'money.json')['calls']
    assert call['status']=='SETTLED' and call['charged_micro_cny']==98
    if mode in {'cumulative-token','calls','cumulative-fee'}:
        history=f.messages+[{'role':'assistant','content':'fixture'},
                            {'role':'user','content':'More evidence '+'F'*900}]
        if mode=='cumulative-fee':
            from contractedge.model.provider import ModelRequest

            # Escapes count twice in the wire body but once in the context
            # estimate. Fill to just under the unchanged per-request fee cap.
            request = ModelRequest('deepseek-flash','common-live-v1',tuple(history),8192,0,thinking='disabled')
            base = len(model.provider.prepare_request(request).body)
            max_wire = (300000 - 8192*8)//2 - 1024
            history[-1]['content'] += chr(92)*((max_wire-base)//2)
        with pytest.raises(common_model.BudgetStop,match='tokens budget|calls budget|REMAINING_AUTHORIZATION'):
            model.query(history)
        assert len(answered)==1 and model.money.summary()['calls']==1


def test_paid_build_revalidates_public_assets_and_scope(tmp_path, monkeypatch):
    public = tmp_path/'public'
    public.mkdir()
    (public/'manifest.jsonl').write_text('fixture membership')
    work = public/'task'
    work.mkdir()
    dependency = work/'setup.tar.gz'
    dependency.write_bytes(b'fixture')
    sha = file_sha(dependency)
    manifest = {'files':['setup.tar.gz'],'file_sha256':{'setup.tar.gz':sha}}
    profile = {'case':{'public_manifest_sha256':file_sha(public/'manifest.jsonl')},
               'implementation_sha256':'fixture-system','tools':{'public_seconds':50}}
    mount = {'archive':'setup.tar.gz','sha256':sha,'target':'/work/.contractedge-deps/setup'}
    environment = {'platform':'linux/amd64','runtime_image':'image@sha256:'+'a'*64,
                   'timeout_seconds':60,'public_mounts':[mount]}
    monkeypatch.setattr(common_entry,'tool_identity',lambda _: 'fixture-system')
    common_entry.verify_paid_build_inputs(profile,public,work,manifest,environment)
    for edit in ({'writable':True},{'target':'/work/.contractedge-deps/../system'},
                 {'target':'/work/private'},{'sha256':'c'*64}):
        with pytest.raises(ValueError,match='read-only public dependencies'):
            common_entry.verify_paid_build_inputs(profile,public,work,manifest,
                                                 {**environment,'public_mounts':[{**mount,**edit}]})
    with pytest.raises(ValueError,match='pinned image, platform and time limit'):
        common_entry.verify_paid_build_inputs(profile,public,work,manifest,{**environment,'timeout_seconds':49})
    dependency.write_bytes(b'changed')
    with pytest.raises(ValueError,match='Public task file identity|changed|checksum|mismatch'):
        common_entry.verify_paid_build_inputs(profile,public,work,manifest,environment)
    with pytest.raises(ValueError,match='implementation'):
        common_entry.verify_paid_build_inputs({**profile,'implementation_sha256':'other'},public,work,manifest,environment)


def test_build_only_prompt_uses_case_paths_and_keeps_other_workflows(tmp_path):
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.prompts.build import agent_config, published_build_config

    fixture = Path(__file__).parent / 'graph_repair/livesweagent.fixture.yaml'
    original = fixture.read_text()
    ordinary = agent_config(original, variant('live-equivalent'), formal_live=True)['agent']
    before = ordinary.copy()
    scope = {'allowed_paths': ['src/*.go'], 'forbidden_paths': ['**/*_test.go', 'private/**']}
    source = tmp_path / 'source'
    source.mkdir()
    environment = tmp_path / 'environment.json'
    environment.write_text('{}')
    checks = common_checks.PublishedBuildChecks(source=source, workspace=tmp_path,
        out=tmp_path, runner=None, environment=environment, environment_sha256=file_sha(environment),
        scenario='compile-only')
    task = checks.task('Keep the exact public requirement.', scope)
    assert task.startswith('Keep the exact public requirement.\n\n')
    assert 'Allowed implementation paths: ' + chr(96) + 'src/*.go' + chr(96) in task
    assert all(pattern in task for pattern in scope['forbidden_paths'])
    assert 'A successful build confirms compilation only.' in task
    assert 'No self-authored Go test execution entry is registered' in task

    scoped = published_build_config(ordinary)
    instance = scoped['instance_template']
    assert 'source-level review' in instance
    assert 'Inspect its result and match the automatic receipt' in instance
    assert 'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in instance
    assert 'Every response must contain exactly one action' in instance
    assert not any(text in instance for text in (
        'Create a script to reproduce the issue', 'running your script again',
        'Test edge cases', 'Create a new file', 'Creating your own tools',
    ))
    assert 'tools you can create' not in scoped['action_observation_template']
    assert 'create a tool to view' not in scoped['action_observation_template']
    assert scoped['system_template'] == ordinary['system_template']
    assert scoped['format_error_template'] == ordinary['format_error_template']
    assert ordinary == before == agent_config(original, variant('live-equivalent'), formal_live=True)['agent']
    assert 'Create a script to reproduce the issue' in ordinary['instance_template']
    trailing = '\n## Unrelated heading\nKeep this content.'
    extended = {**ordinary, 'instance_template': ordinary['instance_template'] + trailing}
    assert published_build_config(extended)['instance_template'].endswith(trailing)


def test_build_only_m2_pilot_keeps_budgets_and_declares_only_retrieval(tmp_path):
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.prompts.build import agent_config
    from contractedge.retrieval.live_source import LIMITS
    from dataclasses import replace

    config = Path(__file__).resolve().parents[1] / 'configs/common-live-m2-off-loopback.json'
    profile = json.loads(config.read_bytes())
    profile['research'] = {'editing': 'native-shell', 'm4': {
        'kind': 'published-build', 'environment_sha256': 'a' * 64, 'scenario': 'compile',
    }}
    profile['m2'] = {'m2_retrieval': True, 'm2_dedupe': True, 'm2_summarizer': 'off',
                     'm2_checks': False, 'limits': LIMITS}
    path = tmp_path / 'profile.json'
    path.write_text(json.dumps(profile))
    with pytest.raises(ValueError, match='pair'):
        common_entry.load_profile(path)
    profile['action_budget_diagnostic'] = 'published-build-m2-pair-24-v1'
    path.write_text(json.dumps(profile))
    assert common_entry.load_profile(path) == profile

    template = (Path(__file__).parent / 'graph_repair/livesweagent.fixture.yaml').read_text()
    base = variant('live-equivalent')
    on = replace(base, m2_retrieval=True, m2_dedupe=True)
    baseline, research = [agent_config(template, arm, formal_live=True, published_build_only=True)['agent']
                          for arm in (base, on)]
    from contractedge.graph_repair.m2 import live_prompt_section
    assert 'ce-m2' not in baseline['instance_template']
    assert 'ce-m2' in research['instance_template']
    assert research['instance_template'].replace('{% raw %}' + live_prompt_section(on) + '{% endraw %}', '') == baseline['instance_template']
    assert research['action_observation_template'] == baseline['action_observation_template']
