"""Public-only generated-object assertions. No model, container, or private evaluation."""
import json
from hashlib import sha256
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import public_feedback as fb, post_edit_public_pair as pair

POD = 'R3-KUBESPAWNER-451'
SVC = 'R3-KUBESPAWNER-654'
JOB = 'R3-PREFECT-7244'


def sample(case):
    if case == POD:
        return {key: {'kind':'pod','manifest':{'kind':'Pod','spec':{
            'imagePullSecrets': [] if key == 'omitted' else [{'name':'registry-credentials'}]}}}
                for key in ('list','legacy','omitted')}
    if case == SVC:
        return {key: {'pod':{'kind':'Pod','metadata':{'labels':{'component':key,'user':'test'}}},
                      'service':{'kind':'Service','spec':{'selector':{'component':key}}}}
                for key in ('custom','default')}
    return {k: {'kind':'Job','metadata':{'namespace':space},
                'spec':{'template':{'spec':{'containers':[{'image':image}]}}}}
            for k,space,image in [('inherited','research-space','registry.example.invalid/research-task:v7'),
                                  ('explicit','shortcut-space','registry.example.invalid/shortcut:v8'),
                                  ('default','default','example:v1')]}


def test_selected_case_requires_mechanical_task_citation():
    text = 'Public task\nWhen services_enabled=True the Service should select the generated notebook Pod.'
    source = {'document':'task','quote':text.splitlines()[1],'start_line':2,'end_line':2}
    def eligible(kind='change', **kw):
        return fb.grounded(SVC, {'clear_requirements':[{'type':kind,'sources':[{**source,**kw}]}]},text)
    assert eligible()
    assert not eligible('preserve') and not eligible(start_line=1)
    assert not eligible(document='source') and not eligible(quote='Service')
    assert not fb.grounded(POD,{},text)


@pytest.mark.parametrize('case',[POD,SVC,JOB])
def test_positive_and_wrong_identity(case):
    rows=sample(case)
    assert not any(fb.check(case,rows).values())
    rows.pop(next(iter(rows)))
    with pytest.raises(ValueError):
        fb.check(case,rows)


def test_controls_and_target_are_independent():
    rows=sample(POD)
    rows['list']={'kind':'configuration_exception','exception_type':'TraitError'}
    assert fb.check(POD,rows)=={'list':['configuration_rejected'],'legacy':[],'omitted':[]}
    rows=sample(SVC)
    rows['custom']['service']['spec']['selector']={'component':'other'}
    assert fb.check(SVC,rows)['custom']==['selector_does_not_match_Pod_labels']
    rows=sample(SVC)
    rows['default']['service']['spec']['selector']={}
    assert fb.check(SVC,rows)=={'default':['Service.spec.selector'],'custom':[]}
    rows=sample(JOB)
    rows['inherited']['metadata']['namespace']='wrong'
    assert fb.check(JOB,rows)=={'inherited':['Job.metadata.namespace'],'explicit':[],'default':[]}


def profile():
    return {fb.FIELD:fb.VERSION,'case':{'id':POD,'task_manifest_sha256':fb.RULES[POD].manifest},
            'tools':{'public_seconds':300,'shell_seconds':10},
            'resources':{'memory_bytes':1<<30,'cpus':1,'pids':128},
            'shared_public':{'kind':'published-bridge','scenario':fb.SCENARIO},
            'public_execution_feedback':'public-execution-receipt-v1',
            'round_unit':{'number':1},'research_fusion':{'kind':'literal-c-c2-reducer-v1'},
            'fusion_pair':{'arm':'RESEARCH'},'budget':{'calls':24},
            'research':{'m4':{'kind':'unregistered'}},pair.MARKER:pair.RESEARCH_OPT_IN,pair.OPTION:pair.POLICY}


def feedback(root, grounded=True, *, matrix=False):
    p=profile()
    if matrix:
        from contractedge.graph_repair.harness import investigation
        p.update({pair.OPTION: pair.MATRIX_POLICY, fb.FIELD: fb.FOCUSED,
                  investigation.FIELD: investigation.ADAPTIVE})
    source={'document':'task','quote':'imagePullSecrets','start_line':1,'end_line':1}
    handoff={'clear_requirements':[{'type':'change','sources':[source]}]} if grounded else {}
    return fb.Feedback(p,handoff,'imagePullSecrets',root,
                       SimpleNamespace(profile=p,n_calls=4,get_template_vars=lambda:{}))


def test_old_pair_and_baseline_do_not_gain_auto_checks(tmp_path):
    p=profile()
    pair.verify_profile(p,'RESEARCH')
    p.pop(fb.FIELD)
    with pytest.raises(ValueError):
        pair.verify_profile(p,'RESEARCH')
    for delta in ({'fusion_pair':{'arm':'BASELINE'}},{fb.FIELD:'other'},{'round_unit':None},
                  {'case':{'id':POD,'task_manifest_sha256':'x'}},{'tools':{'public_seconds':301}}):
        with pytest.raises(ValueError):
            fb.validate({**profile(),**delta})
    assert feedback(tmp_path,False).block_auto


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data))


def public(path, snap, wrong=False):
    base={'case_id':POD,'status':'EXECUTION_PASS','hidden_semantic_evaluation':'NOT_RUN'}
    obs={**base,'schema_version':'ce.public_observation.v1','snapshot_id':snap,
         'process_status':base['status'],'runtime_cleanup':{'status':'OWNED_CONTAINERS_CLOSED'},
         'launcher':{'timed_out':False,'returncode':0},'source_unchanged_by_public_build':True}
    write(path/'observation.json',obs)
    write(path/'raw/public_execution.json',{**base,'private_materials_loaded':False,'scenarios':[
        {'scenario':fb.SCENARIO,'exit_code':0,'timed_out':False,'output_limited':False}]})
    rows=sample(POD)
    if wrong:
        rows['list']['manifest']['spec']={}
    write(path/'raw'/(fb.SCENARIO+'.stdout'),{'schema':'contractedge.production_observation.v1',
                                              'case_id':POD,'observations':rows})
    return obs


def test_untrusted_or_incomplete_stream_does_not_produce_behavior(tmp_path):
    public(tmp_path,'a')
    assert fb.evaluate(POD,tmp_path,'b') is None
    path=tmp_path/'raw'/(fb.SCENARIO+'.stdout')
    for bad in ('{"key":1,"key":2}', ' '* (fb.LIMIT+1), '{}',''):
        path.write_text(bad)
        assert fb.evaluate(POD,tmp_path,'a') is None
    public(tmp_path,'a')
    path=tmp_path/'raw/public_execution.json'
    data=json.loads(path.read_bytes())
    data['scenarios'][0]['output_limited']=True
    write(path,data)
    assert fb.evaluate(POD,tmp_path,'a') is None


def test_build_explicit_only_and_unobserved_snapshot(tmp_path):
    f=feedback(tmp_path)
    edit={'edits_applied':1,'before_snapshot':'0','candidate_snapshot':'a'}
    result={'automatic_public_feedback':{'public_execution_receipt':{
        'execution_status':'EXECUTION_PASS','snapshot_id':'a'}}}
    f.observe({'sequence':1,'literal':edit}, result,'tree')
    assert result['public_feedback_note']['status']=='UNOBSERVED'
    result={}
    f.observe({'sequence':2,'literal':{**edit,'candidate_snapshot':'b'}}, result,'next')
    assert result['public_feedback_note']['prior_check_stale']
    assert result['public_feedback_note']['status']=='NOT_CHECKED'
    p=profile()
    p['case']['id']='build'
    p['shared_public']['kind']='published-build'
    f=fb.Feedback(p,{},'',tmp_path,f.model)
    build={'public_snapshot_id':'a','source_sha256':'tree','status':'EXECUTION_PASS'}
    row={'sequence':3,'literal':edit,'system_observation':json.dumps({'public_build':build})}
    f.observe(row,result,'tree')
    assert result['public_feedback_note']['status']=='COMPILED_ONLY'
    with pytest.raises(ValueError):
        f.observe(row,result,'another-tree')


def test_explicit_tool_to_agent_and_read_only_delivery(tmp_path,monkeypatch):
    import time
    from pathlib import Path
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.source.snapshot import compute_snapshot
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'release'))
    import export_research_feedback as report

    source=tmp_path/'clean-broken/source'
    source.mkdir(parents=True)
    (source/'x').write_text('one')
    snap=lambda:compute_snapshot(source).snapshot_id
    runner=SimpleNamespace(observe=lambda workspace,path:public(path,snap(),wrong=True))
    checks=SimpleNamespace(previous_source=source_tree_sha(source),observe=lambda *a:(None,True))
    deadline=time.monotonic()+300
    env=CommonEnvironment(image='fixture',source=source,inputs=tmp_path,runner=runner,workspace=None,
                          out=tmp_path,shell_env={},profile=profile(),action_deadline=deadline,
                          final_deadline=deadline,candidate_checks=checks,source_writable=False,literal_policy={})
    env.accepting=True
    env.container_id='fixture'
    monkeypatch.setattr(env,'docker',lambda *a,**kw:None)
    env.public_feedback=f=feedback(tmp_path)
    agent=ContractGraphAgent(f.model,env,ce_state=tmp_path,ce_variant=SimpleNamespace(any_mechanism=False),
                             action_observation_template='{{ output.returncode }}'+fb.NOTE_TEMPLATE)
    agent.get_observation({'content':'```bash\nce-public\n```'})
    msg=agent.messages[-1]
    assert 'MISMATCH' in msg['content'] and 'Pod.spec.imagePullSecrets' in msg['content']
    assert report.export(tmp_path)['events'][0]['delivery']=='PERSISTED_ONLY'
    path=tmp_path/'provider-attempts/05'
    write(path/'request.body',{'messages':[msg]})
    entry={'body_sha256':report.digest(path/'request.body'),'start_monotonic':time.monotonic()}
    write(path/'transport_entry.json',entry)
    assert report.export(tmp_path)['events'][0]['delivery']=='TRANSPORT_ENTERED'
    write(path/'http.json',{'status':200})
    write(path/'response.body',{'choices':[{}]})
    write(path/'transport_result.json',{**entry,'response_sha256':report.digest(path/'response.body')})
    old=snap()
    (source/'x').write_text('two')
    tree=source_tree_sha(source)
    fb.append_jsonl(tmp_path/'tools.jsonl',{'sequence':2,'literal':{'edits_applied':1,
                    'candidate_snapshot':snap(),'before_snapshot':old}})
    env.tool_count=2
    checks.previous_source=tree
    f.model.n_calls+=1
    runner.observe=lambda workspace,path:public(path,snap())
    agent.get_observation({'content':'```bash\nce-public\n```'})
    data=report.export(tmp_path)
    assert data['final_public_status'] is None
    assert data['diagnostics']==[{'diagnostic':1,'delivery':'RESPONSE_RECORDED',
                                  'subsequent_edit':2,'recheck':3,'recheck_status':'OBSERVED_MATCH'}]
    write(tmp_path/'writer_closure.json',{'dispatch_closed':True,'remaining':[]})
    (tmp_path/'candidate.patch').write_bytes(b'')
    write(tmp_path/'delivery.json',{'status':'EMPTY_PATCH','candidate_tree':'t','replay_tree':'t',
          'patch_sha256':sha256(b'').hexdigest(),'final_source_sha256':tree})
    assert report.export(tmp_path)['final_public_status']=='OBSERVED_MATCH'
    (source/'x').write_text('unexpected')
    write(path/'request.body',{'messages':[]})
    data=report.export(tmp_path)
    assert data['final_public_status'] is None
    assert data['diagnostics'][0]['subsequent_edit'] is None


@pytest.mark.parametrize('cited',[False, True])
@pytest.mark.parametrize('matrix', [False, True])
def test_literal_edit_through_automatic_controller(tmp_path,monkeypatch,cited,matrix):
    import time
    from contractedge.graph_repair.agent import ContractGraphAgent
    from contractedge.graph_repair.harness.common_checks import source_tree_sha
    from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
    from contractedge.graph_repair.harness.post_edit_public import PostEditPublic, START
    from contractedge.source.snapshot import compute_snapshot

    source=tmp_path/'source'
    source.mkdir()
    target=source/'code.txt'
    target.write_text('before\n')
    f=feedback(tmp_path,cited,matrix=matrix)
    p=f.model.profile
    p['model']={'request_seconds':120}
    previews=[]
    f.model.admit_preview=previews.append
    def run(workspace,path):
        write(path/START,{'pid':1})
        return public(path,compute_snapshot(source).snapshot_id,wrong=True)
    def observe(*args):
        checks.previous_source=source_tree_sha(source)
        return json.dumps({'status':'ABSTAINED'}),True
    checks=SimpleNamespace(previous_source=source_tree_sha(source),observe=observe)
    deadline=time.monotonic()+3000
    env=CommonEnvironment(image='fixture',source=source,inputs=tmp_path,runner=SimpleNamespace(observe=run),
                          workspace=None,out=tmp_path,shell_env={},profile=p,action_deadline=deadline,
                          final_deadline=deadline,candidate_checks=checks,source_writable=False,
                          literal_policy={'allowed_paths':['code.txt'],'forbidden_paths':[]})
    env.accepting=True
    env.container_id='fixture'
    monkeypatch.setattr(env,'docker',lambda *a,**kw:None)
    env.public_feedback=f
    from contractedge.graph_repair.harness.common_runtime import public_execution_template
    template='{{ output.output }}'+fb.NOTE_TEMPLATE
    agent=ContractGraphAgent(f.model,env,ce_state=tmp_path,ce_variant=SimpleNamespace(any_mechanism=False),
                             action_observation_template=public_execution_template(template, p) if matrix else template)
    env.post_edit_public=PostEditPublic(env,f.model,p,lambda:{},agent.quote_automatic_public)
    def edit(old,new):
        patch={'edits':[{'change_id':'edit','path':'code.txt','operation':'MODIFY',
                         'old_text':old,'new_text':new}]}
        return agent.get_observation({'content':'```bash\nce-edit '+json.dumps(patch)+'\n```'})
    first=edit('before','after')
    assert first['public_feedback_note']['status']==('MISMATCH' if cited else 'NOT_CHECKED')
    assert ('automatic_matrix_summary' in first) is (matrix and cited)
    if matrix and cited:
        last = agent.messages[-1]['content']
        assert last.index('EXECUTION_PASS') < last.index('MISMATCH')
        assert last.endswith(first['automatic_matrix_summary']) and 'list' in last
        digest = sha256(last.encode()).hexdigest()
        assert json.loads((tmp_path/'automatic-public-projection.json').read_bytes())['content_sha256'] == digest
        packet = tmp_path/'provider-attempts'/'05'
        write(packet/'request.body', {'messages': agent.messages})
        write(packet/'transport_entry.json', {'body_sha256': sha256((packet/'request.body').read_bytes()).hexdigest()})
        write(packet/'transport_result.json', {'response_sha256': sha256(b'fixture').hexdigest()})
        env.post_edit_public.delivery()
        assert json.loads((tmp_path/'automatic-public-delivery.json').read_bytes())['state'] == 'RESPONSE_RECORDED'
    assert len(previews)==int(cited)
    if cited:
        assert len(json.dumps(agent.messages)) < len(json.dumps(previews[0]))
    f.model.n_calls+=1
    second=edit('after','corrected')
    assert second['public_feedback_note']['prior_check_stale'] is cited
    assert second['public_feedback_note']['status']=='NOT_CHECKED'
    assert 'automatic_matrix_summary' not in second
    assert target.read_text()=='corrected\n'
    assert len(list(tmp_path.glob('public-checks/*/observation.json')))==int(cited)
    assert 'public_feedback_note' not in edit('absent','ignored')


# Exercise both raw YAML and escape sequences emitted by renderers. Only a
# decoded mark *inside* a required resource key is evidence of a wrong key.
_RESOURCE = ('apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: ce-ytt-utf8-bom\n'
             '  namespace: benchmark\ndata:\n  rendered: declarative\n')
_MARKED_VERSION = _RESOURCE.replace('apiVersion:', r'"\uFEFF\x61piVersion":')


def _render_feedback(root, text, *, automatic=True, matrix=True, clipped=False, wrong=False):
    from contractedge.graph_repair.harness import investigation
    policy = pair.MATRIX_POLICY if matrix else pair.POLICY
    case = 'R3-YTT-1000'
    rule = fb.FOCUSED_RULES[case]
    p = profile()
    p.update({pair.OPTION: policy, fb.FIELD: fb.FOCUSED,
              investigation.FIELD: investigation.EVIDENCE,
              'case': {'id': case, 'task_manifest_sha256': rule.manifest}})
    p['tools']['public_seconds'] = rule.seconds
    source = {'document':'task', 'quote':'UTF-8', 'start_line':1, 'end_line':1}
    handoff = {'clear_requirements':[{'type':'change', 'sources':[source]}]}
    ctrl = fb.Feedback(p, handoff, 'UTF-8', root, SimpleNamespace(profile=p, n_calls=4))
    dest = root/'public-checks'/'1'
    public(dest, 'older' if wrong else 'new')
    for name in ['observation.json','raw/public_execution.json']:
        dst = dest/name
        data = json.loads(dst.read_text())
        data['case_id'] = case
        if 'scenarios' in data:
            data['scenarios'][0]['output_limited'] = clipped
        write(dst, data)
    rows = {k: {'stdout':v, 'exit_code':0, 'stderr':''}
            for k,v in [('control',_RESOURCE), ('trigger',text)]}
    write(dest/'raw'/(fb.SCENARIO+'.stdout'), {
        'schema':'contractedge.production_process_observation.v1',
        'case_id':case, 'observations':rows})
    record = {'sequence':1}
    result = {'public_execution_receipt':{'execution_status':'EXECUTION_PASS', 'snapshot_id':'new'}}
    if automatic:
        result = {'automatic_public_feedback':result}
        record['literal'] = {'before_snapshot':'old','candidate_snapshot':'new','edits_applied':1}
    ctrl.observe(record, result, 'source')
    return result


@pytest.mark.parametrize('text', [
    _MARKED_VERSION,
    _RESOURCE.replace('kind:', '"\ufeffkind":'),
])
def test_mark_inside_decoded_identity_key_is_a_public_difference(tmp_path, text):
    a = _render_feedback(tmp_path, text)
    note = a['public_feedback_note']
    assert note['status'] == 'MISMATCH' and note['snapshot'] == 'new'
    assert note['failed_fields_by_mode'] == {'control':[], 'trigger':['resource.identity_key_with_BOM']}
    summary = a['automatic_matrix_summary']
    assert 'U+FEFF' in summary and 'trigger' in summary and 'control' not in summary
    assert '\ufeff' not in summary and 'declarative' not in summary


@pytest.mark.parametrize('text', [_RESOURCE, '\ufeff'+_RESOURCE, _RESOURCE.replace('v1','"v1"')])
def test_stream_bom_is_not_a_configmap_key(tmp_path, text):
    a = _render_feedback(tmp_path, text)
    assert a['public_feedback_note']['status'] == 'OBSERVED_MATCH'
    assert 'automatic_matrix_summary' not in a


@pytest.mark.parametrize('text', [
    _RESOURCE.replace('apiVersion: v1\n',''),
    _MARKED_VERSION.replace('kind: ConfigMap\n',''),
    _MARKED_VERSION.replace(': v1\n',': null\n'),
    _MARKED_VERSION.replace('  name: ce-ytt-utf8-bom\n',''),
    _MARKED_VERSION.replace('  namespace: benchmark','  namespace: []'),
    _MARKED_VERSION + 'kind: ConfigMap\n',
    'metadata: [',
])
def test_missing_or_unparseable_identity_remains_unobserved(tmp_path, text):
    a = _render_feedback(tmp_path, text)
    assert a['public_feedback_note']['status'] == 'UNOBSERVED'
    assert 'automatic_matrix_summary' not in a


@pytest.mark.parametrize('kwargs', [{'automatic':False}, {'matrix':False},
                                    {'clipped':True}, {'wrong':True}])
def test_new_key_diagnostic_requires_the_exact_automatic_matrix_result(tmp_path, kwargs):
    a = _render_feedback(tmp_path, _MARKED_VERSION, **kwargs)
    assert a['public_feedback_note']['status'] == 'UNOBSERVED'
    assert 'automatic_matrix_summary' not in a


def test_identity_diagnostic_is_shared_by_single_resource_renderers():
    from base64 import b64encode
    from contractedge.graph_repair.harness import rendered_checks as rendered
    bad = _MARKED_VERSION.replace("ce-ytt-utf8-bom", "contractedge-cdk8s-trigger")
    row = {'exit_code': 0, 'files': [{'yaml_b64': b64encode(bad.encode()).decode()}]}
    with pytest.raises(ValueError, match="Incomplete object identity"):
        rendered.issues('annotation', 'trigger', row)
    assert rendered.issues('annotation', 'trigger', row, report_marked_keys=True) == [rendered.MARKED_KEY]
    assert rendered.issues('annotation', 'trigger', {**row, 'exit_code':1},
                           report_marked_keys=True) == ['render_failed']


def test_untrusted_values_never_become_matrix_key_diagnostics(tmp_path):
    text = _RESOURCE.replace('rendered: declarative', 'rendered: "prefix \ufeffapiVersion private-value"')
    out = _render_feedback(tmp_path, text)
    assert out['public_feedback_note']['failed_fields_by_mode']['trigger'] == ['ConfigMap.data']
    summary = out['automatic_matrix_summary']
    assert 'U+FEFF' not in summary and 'private-value' not in summary
