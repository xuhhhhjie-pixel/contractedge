import json
from pathlib import Path

import pytest

from contractedge.graph_repair.harness import ordinary_batch


def amount(bytes, inodes):
    return {'bytes': bytes, 'inodes': inodes}


def phases(live, sealed, score, final, device='1'):
    return {'live_required_free':{device:live}, 'sealed_retained':{device:sealed},
            'score_required_free':{device:score}, 'score_start_margin':{},
            'post_score_retained':{device:final}}


def test_serial_phases_count_predecessors_against_start_and_suffix_against_current():
    case = phases(amount(400,10), amount(60,3), amount(500,20), amount(80,4))
    second = phases(amount(550,25), amount(50,3), amount(610,30), amount(100,5))
    full = ordinary_batch.serial_plan([case, second])
    assert full[0]['case_minimum']['1']==amount(560,23)
    assert full[1]['minimum_against_current_batch_start']['1']==amount(740,37)
    remaining = ordinary_batch.serial_plan([second])
    assert remaining[0]['minimum_against_current_batch_start']['1']==amount(660,33)


def test_devices_and_retention_are_never_interchanged():
    a = phases(amount(100,20), amount(60,4), amount(40,20), amount(70,5),device='1')
    b = phases(amount(200,5), amount(50,2), amount(80,10), amount(60,2),device='2')
    rows=ordinary_batch.serial_plan([a,b])
    assert ordinary_batch.peak(rows)=={'1':amount(100,24),'2':amount(200,12)}
    with pytest.raises(ValueError,match='retention'):
        ordinary_batch.serial_plan([{**a,'post_score_retained':{'1':amount(59,9)}}])


@pytest.mark.parametrize('available,reason',[(amount(999,1000),'bytes'),(amount(1000,99),'inodes')])
def test_gate_checks_both_dimensions(available, reason):
    assert ordinary_batch.shortfalls({'1':amount(1000,100)}, {'1':available})[0]['unit']==reason


def test_measure_aliases_one_device(tmp_path, monkeypatch):
    from types import SimpleNamespace

    other=tmp_path/'other'
    other.mkdir()
    samples = {tmp_path: SimpleNamespace(f_frsize=4096, f_bavail=17, f_favail=80),
               other: SimpleNamespace(f_frsize=4096, f_bavail=19, f_favail=70)}
    monkeypatch.setattr(ordinary_batch.os, 'statvfs', samples.__getitem__)
    available, topology=ordinary_batch.measure({'root':str(tmp_path),'other':str(other)})
    assert len(available)==1 and topology['root']['device']==topology['other']['device']
    assert next(iter(available.values())) == amount(4096 * 17, 70)


def test_real_entry_refuses_before_authorization_claim_or_transport(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    from contractedge.graph_repair.harness import common_entry
    from contractedge.dataset.benchmark import file_sha

    public, tools=(tmp_path/p for p in ('public','tools'))
    public.mkdir()
    tools.mkdir()
    env=public/'environment.json'
    env.write_text(json.dumps({'schema_version':'contractedge.public_execution.v1',
                               'network':'none','scenarios':[{'name':'build'}]}))
    yaml=tmp_path/'agent.yaml'
    yaml.write_text('fixture')
    task_file=public/'task.yaml'
    task_file.write_text('requirement: fixture task\nexecution_config: environment.json\n')
    config=tmp_path/'profile.json'
    resource=tmp_path/'batch.json'
    case_id='fixture'
    out=tmp_path/'future-paid-1'
    topology={k:{'path':str(tmp_path),'device':'1'} for k in ('output','scratch','docker')}
    case={'id':case_id,'live_out':str(out),'score_out':str(tmp_path/'future-score-1'),
          'phases':phases(amount(50,10),amount(15,2),amount(55,11),amount(20,3))}
    resource.write_text(json.dumps({'schema':ordinary_batch.SCHEMA,'dataset_main':'a'*40,
                                     'cases':[case],'topology':topology}))
    profile={'case':{'id':case_id,'dataset_main':'a'*40,'task_manifest_sha256':'test','source_sha256':'test'},
             'ordinary_batch':{'manifest':resource.name,'sha256':file_sha(resource)},
             'live_yaml_sha256':file_sha(yaml),'tools_sha256':common_entry.tool_identity(tools),
             'pricing':{'usage_kind':'PROVIDER_REPORTED'},'research':{'editing':'native-shell',
                 'm4':{'kind':'published-build','environment_sha256':file_sha(env),'scenario':'build'}}}
    config.touch()
    monkeypatch.setattr(common_entry,'load_profile',lambda _:profile)
    task={'execution_config':'environment.json','requirement':'fixture task'}
    monkeypatch.setattr(common_entry,'public_task',lambda *_:(profile['case'],public,task,{}))
    monkeypatch.setattr(common_entry,'checked_public_file',lambda directory,manifest,name:directory/name)
    monkeypatch.setattr(common_entry,'editable_policy',lambda *_:{'allowed_paths':['example.go']})
    monkeypatch.setattr(common_entry,'verify_paid_build_inputs',lambda *_:None)
    monkeypatch.setattr(ordinary_batch,'system_locations',lambda _:{k:v['path'] for k,v in topology.items()})
    monkeypatch.setattr(ordinary_batch,'verify_scoring_assets',lambda _:None)
    available={'1':amount(69,500)}
    monkeypatch.setattr(ordinary_batch,'measure',lambda _:(available,topology))
    def forbidden(*a,**kw):
        pytest.fail('The real entry reached authorization, claim, or model dispatch')
    monkeypatch.setattr(common_entry.common_paid,'bind',forbidden)
    monkeypatch.setattr(common_entry.common_paid,'claim_run',forbidden)
    monkeypatch.setattr(common_entry.common_model,'LiveModel',forbidden)
    args=SimpleNamespace(profile=config,out=out,public=public,tools=tools,live_yaml=yaml,
                         endpoint=common_entry.common_paid.OFFICIAL_ENDPOINT,authorization=None,provider_config=None)
    assert common_entry.run(args)==2
    proof=json.loads(capsys.readouterr().out)
    assert proof['shortfalls'][0]['shortfall']==1
    assert not out.exists()
    available['1']=amount(70,500)
    args.batch_preflight_only=True
    assert common_entry.run(args)==0
    assert json.loads(capsys.readouterr().out)['status']=='PASS' and not out.exists()


def test_prior_score_must_be_settled_and_not_infrastructure(tmp_path):
    from contractedge.dataset.benchmark import file_sha

    live, score=(tmp_path/name for name in ('live','score'))
    live.mkdir()
    score.mkdir()
    (score/'independent-score').mkdir()
    bundle={'id':'fixture','live_out':str(live),'score_out':str(score),
            'score_assets':{'adapter_sha256':'current-adapter'}}
    def write(root,name,value):
        (root/name).write_text(json.dumps(value))
    (live/'candidate.patch').touch()
    sha=file_sha(live/'candidate.patch')
    write(live,'batch_preflight.json',{'batch_manifest_sha256':'batch','case_id':'fixture'})
    write(live,'generation_closed.json',{'closed':True,'model_calls':1,'run_status':'BudgetStop'})
    write(live,'writer_closure.json',{'dispatch_closed':True,'remaining':[]})
    write(live,'money.json',{'calls':[{'status':'SETTLED'}]})
    patch={'patch_sha256':sha,'status':'EMPTY_PATCH'}
    write(live,'delivery.json',patch)
    write(live,'result.json',{'delivery':patch})
    (live/'candidate-checks').mkdir()
    (live/'candidate-checks/actions.jsonl').write_text('{"status":"UNCHANGED"}\n')
    (score/'preflight.stdout').touch()
    write(score,'CLAIM.json',{'max_score_invocations':1})
    write(score,'INVOCATION.json',{'max_calls':1,'umask':'022','patch_sha256':sha,
                                     'preflight_sha256':file_sha(score/'preflight.stdout')})
    with pytest.raises(ValueError,match='did not close'):
        ordinary_batch.require_predecessor(bundle,'batch')
    def outcome(status,reason):
        raw={'case_id':'fixture','patch_sha256':sha,'status':status,'reason_code':reason,
             'adapter_sha256':'current-adapter'}
        write(score,'independent-score/score.json',raw)
        write(score,'RESULT.json',{'status':status,'reason':reason,'scorer_invocations':1,'patch_sha256':sha,
                                  'score_sha256':file_sha(score/'independent-score/score.json')})
    outcome('SEMANTIC_FAIL','REQUIRED_BEHAVIOR_FAILED')
    ordinary_batch.require_predecessor(bundle,'batch')
    write(live,'batch_preflight.json',{'batch_manifest_sha256':'batch','case_id':'fixture','run_id':live.name})
    write(live,'paid_claim.json',{'run_id':live.name})
    for previous_patch,valid in ((tmp_path/'other-live'/'candidate.patch',False),(live/'candidate.patch',True)):
        write(score,'INVOCATION.json',{'max_calls':1,'umask':'022','patch_sha256':sha,
              'preflight_sha256':file_sha(score/'preflight.stdout'),
              'argv':['--patch',str(previous_patch),'--output',str(score/'independent-score')]})
        if valid:
            ordinary_batch.require_predecessor(bundle,'batch',bind_run=True)
        else:
            with pytest.raises(ValueError,match='belongs to a different run'):
                ordinary_batch.require_predecessor(bundle,'batch',bind_run=True)
    arm = {**bundle, 'arm':'RESEARCH','shared_public':{'kind':'published-bridge'}}
    # Local registered scenarios can have no shared launcher. The explicit null in the
    # serial freeze must still enforce the registered observation and all closing receipts.
    local = {**arm, 'shared_public': None}
    journal = live/'candidate-checks/actions.jsonl'
    journal.write_text(json.dumps({'status':'EXECUTED','observation':{'status':'OBSERVED_ASSERTION_FAIL'}})+'\n')
    ordinary_batch.require_predecessor(local,'batch',bind_run=True,fusion=True)
    journal.write_text(json.dumps({'status':'EXECUTED','observation':{'status':'INFRA_ERROR'}})+'\n')
    with pytest.raises(ValueError,match='public infrastructure failure'):
        ordinary_batch.require_predecessor(local,'batch',bind_run=True,fusion=True)
    with pytest.raises(ValueError,match='public route'):
        ordinary_batch.require_predecessor({**arm, 'shared_public':[]},'batch',bind_run=True,fusion=True)
    journal.unlink()
    write(live,'fusion_m5_abstention.json',{'status':'ABSTAINED','execution':'NOT_RUN'})
    observation = live/'public-checks/1'
    observation.mkdir(parents=True)
    write(observation,'observation.json',{'status':'EXECUTION_PASS'})
    ordinary_batch.require_predecessor(arm,'batch',bind_run=True,fusion=True)
    write(observation,'observation.json',{'status':'INFRA_ERROR'})
    with pytest.raises(ValueError,match='explicit public check infrastructure failure'):
        ordinary_batch.require_predecessor(arm,'batch',bind_run=True,fusion=True)
    outcome('INFRA_ERROR','CANDIDATE_CONTAINER_LAUNCH_FAILED')
    with pytest.raises(ValueError,match='did not close'):
        ordinary_batch.require_predecessor(bundle,'batch')


def test_same_case_ab_binds_slot_to_output_and_requires_real_predecessor(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha

    live_a, live_b, score_a, score_b = (tmp_path / n for n in ('live-a', 'live-b', 'score-a', 'score-b'))
    plan = phases(amount(50,10), amount(15,2), amount(55,11), amount(20,3))
    cases = [{'id':'fixture','live_out':str(live),'score_out':str(score),'phases':plan}
             for live,score in ((live_a,score_a),(live_b,score_b))]
    topology = {'output':{'path':str(tmp_path),'device':'1'}}
    manifest = tmp_path / 'pair.json'
    profile_path = tmp_path / 'profile.json'
    profile_path.touch()
    gate = {'manifest':manifest.name}
    profile = {'case':{'id':'fixture','dataset_main':'a'*40},'ordinary_batch':gate}

    def bind(schema):
        manifest.write_text(json.dumps({'schema':schema,'dataset_main':'a'*40,'cases':cases,'topology':topology}))
        gate['sha256']=file_sha(manifest)

    monkeypatch.setattr(ordinary_batch,'system_locations',lambda out:{'output':str(out.parent)})
    monkeypatch.setattr(ordinary_batch,'measure',lambda paths:({'1':amount(90,100)},topology))
    monkeypatch.setattr(ordinary_batch,'verify_scoring_assets',lambda cases:None)
    bind(ordinary_batch.SCHEMA)
    with pytest.raises(ValueError,match='unique ordered case list'):
        ordinary_batch.check(profile,profile_path,live_a)

    bind('contractedge.ordinary_same_case_live_score_pair.v1')
    receipt = ordinary_batch.check(profile,profile_path,live_a)
    assert receipt['sequence']==1 and receipt['run_id']=='live-a'
    assert receipt['required_for_suffix']=={'1':amount(90,16)}
    with pytest.raises(ValueError,match='different case or output'):
        ordinary_batch.check(profile,profile_path,tmp_path/'old-ordinary-6509')
    with pytest.raises(ValueError,match='did not close'):
        ordinary_batch.check(profile,profile_path,live_b)
    live_a.mkdir()
    with pytest.raises(ValueError,match='already been claimed'):
        ordinary_batch.check(profile,profile_path,live_a)
    def settled(row, digest, *, bind_run, fusion):
        assert not fusion
        assert bind_run and row==cases[0] and digest==gate['sha256']
    monkeypatch.setattr(ordinary_batch,'require_predecessor',settled)
    assert ordinary_batch.check(profile,profile_path,live_b)['run_id']=='live-b'


def test_fusion_comparison_budget_is_explicit_and_does_not_enlarge_previous_schema():
    from contractedge.graph_repair.harness import common_paid

    profile = json.loads((Path(__file__).parents[1] / 'configs/common-live-paid-research-5940.json').read_bytes())
    profile['budget'] = {'calls':24, 'tokens':1_600_000, 'wall_seconds':3600, 'finalization_seconds':180}
    profile['pricing']['limit_cny'] = '7.20'
    profile['request_capacity'] = common_paid.RESEARCH_CAPACITY
    with pytest.raises(ValueError, match='at most CNY 5.00'):
        common_paid.validate_profile(profile)
    profile['fusion_pair'] = {'arm':'BASELINE', 'manifest':'pair.json', 'sha256':'0'*64,
                              'implementation_sha256':'1'*64}
    common_paid.validate_profile(profile)
    profile['budget']['calls'] = 25
    with pytest.raises(ValueError, match='24-call'):
        common_paid.validate_profile(profile)

def test_integrated_pair_has_bound_order_and_combines_retention(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha

    live_a, live_b, score_a, score_b = (tmp_path / n for n in ('live-a','live-b','score-a','score-b'))
    phases_by_arm = phases(amount(50,10),amount(15,2),amount(55,11),amount(20,3))
    cases = [{'id':'fixture','live_out':str(live),'score_out':str(score),'phases':phases_by_arm,'arm':arm}
             for live,score,arm in ((live_a,score_a,'BASELINE'),(live_b,score_b,'RESEARCH'))]
    topology = {'output':{'path':str(tmp_path),'device':'1'}}
    manifest = tmp_path / 'pair.json'
    manifest.write_text(json.dumps({'schema':ordinary_batch.FUSION_PAIR_SCHEMA,'dataset_main':'a'*40,
                                    'cases':cases,'topology':topology}))
    profile_path = tmp_path / 'profile.json'
    profile_path.touch()
    marker = {'arm':'RESEARCH','manifest':manifest.name,'sha256':file_sha(manifest)}
    profile = {'case':{'id':'fixture','dataset_main':'a'*40},'fusion_pair':marker}
    monkeypatch.setattr(ordinary_batch,'system_locations',lambda out:{'output':str(out.parent)})
    monkeypatch.setattr(ordinary_batch,'measure',lambda paths:({'1':amount(89,100)},topology))
    monkeypatch.setattr(ordinary_batch,'verify_scoring_assets',lambda cases:None)
    with pytest.raises(ValueError,match='slot arm'):
        ordinary_batch.check(profile,profile_path,live_a)
    with pytest.raises(ValueError,match='did not close'):
        ordinary_batch.check(profile,profile_path,live_b)
    marker['arm']='BASELINE'
    receipt=ordinary_batch.check(profile,profile_path,live_a)
    assert receipt['status']=='RESOURCE_REFUSED'
    assert receipt['required_for_suffix']=={'1':amount(90,16)}
    assert not any(path.exists() for path in (live_a,live_b,score_a,score_b))


def test_fusion_cross_case_gate_counts_previous_pair_and_freezes_shared_contract(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha
    schema = 'contractedge.fusion_serial_live_score_batch.v1'
    shared = {'kind':'published-build','scenario':'build', 'environment_sha256':'a'*64}
    topology = {'output':{'path':str(tmp_path),'device':'1'}}
    ids = ('case-one','case-two')
    entries = [{'id':cid,'arm':arm,'live_out':str(tmp_path/f'live-{cid}-{arm}'),
                'score_out':str(tmp_path/f'score-{cid}-{arm}'),'shared_public':shared,
                'case_binding':{'source_sha256':cid},
                'phases':phases(amount(40,5),amount(10,2),amount(50,7),amount(18,3))}
               for cid in ids for arm in ('BASELINE','RESEARCH')]
    manifest = tmp_path/'batch.json'
    profile_path = tmp_path/'profile.json'
    profile_path.touch()
    manifest.write_text(json.dumps({'schema':schema,'dataset_main':'a'*40,'cases':entries,'topology':topology}))
    batch_digest = file_sha(manifest)
    profile = {'case':{'id':ids[1], 'dataset_main':'a'*40,'source_sha256':ids[1]},
               'shared_public':shared,
               'fusion_pair':{'arm':'BASELINE','manifest':manifest.name,'sha256':batch_digest}}
    monkeypatch.setattr(ordinary_batch,'system_locations',lambda out:{'output':str(out.parent)})
    monkeypatch.setattr(ordinary_batch,'measure',lambda paths:({'1':amount(79,100)},topology))
    monkeypatch.setattr(ordinary_batch,'verify_scoring_assets',lambda cases:None)
    processed=[]
    monkeypatch.setattr(ordinary_batch,'require_predecessor',
                        lambda row,digest,**options: processed.append((row['id'],row['arm'],digest)))
    current=Path(entries[2]['live_out'])
    receipt=ordinary_batch.check(profile,profile_path,current)
    assert processed==[(ids[0],arm,batch_digest) for arm in ('BASELINE','RESEARCH')]
    assert receipt['required_for_suffix']=={'1':amount(78,12)}
    assert receipt['required_for_entire_batch_on_day_one']=={'1':amount(114,18)}
    with pytest.raises(ValueError,match='shared contract'):
        ordinary_batch.check({**profile,'shared_public':{**shared,'scenario':'other'}},profile_path,current)
    with pytest.raises(ValueError,match='different case'):
        ordinary_batch.check(profile,profile_path,Path(entries[0]['live_out']))


def test_baseline_serial_requires_real_predecessor_and_ordinary_roles(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha

    manifest = tmp_path / 'batch.json'
    profile_path = tmp_path / 'profile.json'
    profile_path.touch()
    topology = {'output': {'path': str(tmp_path), 'device': '1'}}
    rows = [{'id': name, 'arm': 'BASELINE', 'live_out': str(tmp_path / f'live-{name}'),
             'score_out': str(tmp_path / f'score-{name}'),
             'phases': phases(amount(40, 5), amount(10, 2), amount(50, 7), amount(18, 3))}
            for name in ('first', 'second')]
    profile = {'case': {'id': 'first', 'dataset_main': 'a'*40},
               'round_unit': {'root': str(tmp_path), 'number': 1}}

    def update_manifest():
        manifest.write_text(json.dumps({'schema': ordinary_batch.BASELINE_SERIAL_SCHEMA,
                                        'dataset_main': 'a'*40, 'topology': topology, 'cases': rows}))
        profile['fusion_pair'] = {'arm': 'BASELINE', 'manifest': manifest.name, 'sha256': file_sha(manifest)}

    update_manifest()
    monkeypatch.setattr(ordinary_batch, 'system_locations', lambda *args, **kwargs: {})
    monkeypatch.setattr(ordinary_batch, 'measure', lambda paths: ({'1': amount(100, 100)}, topology))
    monkeypatch.setattr(ordinary_batch, 'verify_scoring_assets', lambda cases: None)
    assert ordinary_batch.check(profile, profile_path, Path(rows[0]['live_out']))['status'] == 'PASS'
    with pytest.raises(ValueError, match='did not close'):
        ordinary_batch.check({**profile, 'case': {**profile['case'], 'id': 'second'}},
                             profile_path, Path(rows[1]['live_out']))
    rows[1]['arm'] = 'RESEARCH'
    update_manifest()
    with pytest.raises(ValueError, match='slot arm'):
        ordinary_batch.check(profile, profile_path, Path(rows[0]['live_out']))


@pytest.mark.parametrize('problem', [
    None, 'early', 'earlier_timeout', 'bad_sequence', 'non_shell', 'empty_command',
    'unsettled_transport', 'not_closed', 'misbound', 'writer_order', 'unsealed',
    'infra', 'not_full_timeout', 'unresolved_public', 'live_writer', 'error',
])
def test_sealed_shell_timeout_has_narrow_first_score_gate(tmp_path, problem):
    from contractedge.dataset.benchmark import file_sha
    profile = tmp_path/'profile.json'
    profile.write_text(json.dumps({'tools': {'shell_seconds': 120}}))
    slot = {'profile': str(profile)}
    closed = dict(closed=True, run_status='ToolStop', model_calls=2, transport_entries=2, closed_at_monotonic=154)
    writer = dict(dispatch_closed=True, remaining=[], confirmed_at_monotonic=155)
    identity = {'profile_sha256': file_sha(profile)}
    first = dict(sequence=1, command='pwd', start_monotonic=1, end_monotonic=4)
    last = dict(sequence=2, command='make', start_monotonic=30, end_monotonic=151,
                deadline_monotonic=150, status='TOOL_TIMEOUT')
    result = dict(run_status='ToolStop', detail='Tool timed out and further dispatch was closed')
    delivery = dict(selection='CURRENT_AFTER_WRITER_CLOSURE', sealed_at_monotonic=156,
                    status='SEALED', candidate_tree='a'*40, replay_tree='a'*40)
    if problem == 'early':
        last['end_monotonic'] = 149
    elif problem == 'earlier_timeout':
        first['status'] = 'TOOL_TIMEOUT'
    elif problem == 'bad_sequence':
        last['sequence'] = 3
    elif problem == 'non_shell':
        last['command'] = 'ce-public'
    elif problem == 'empty_command':
        last['command'] = ' '
    elif problem == 'unsettled_transport':
        closed['transport_entries'] = 3
    elif problem == 'not_closed':
        closed['closed'] = False
    elif problem == 'misbound':
        identity['profile_sha256'] = '0'*64
    elif problem == 'writer_order':
        writer['confirmed_at_monotonic'] = 153
    elif problem == 'unsealed':
        delivery['status'] = 'UNCONFIRMED'
    elif problem == 'infra':
        result['detail'] = 'Tool infrastructure or deadline failure'
    elif problem == 'not_full_timeout':
        last['deadline_monotonic'] = 149
    elif problem == 'live_writer':
        writer['remaining'] = ['unknown']
    elif problem == 'unresolved_public':
        p = tmp_path/'public-checks/1'
        p.mkdir(parents=True)
        (p/'observation.json').write_text('{"status":"INFRA_ERROR"}')
    elif problem == 'error':
        last['error'] = 'infrastructure error'
    (tmp_path/'tools.jsonl').write_text(json.dumps(first)+'\n'+json.dumps(last)+'\n')
    for name, data in [('identity', identity), ('result', result), ('delivery', delivery)]:
        (tmp_path/(name+'.json')).write_text(json.dumps(data))
    assert ordinary_batch.scoreable_stop(tmp_path, slot, closed, writer) is (problem is None)
