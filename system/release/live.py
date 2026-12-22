"""Prepare, inspect or run an independently authorized ContractEdge release slot."""
import argparse
import copy
import dataclasses
from decimal import Decimal
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

from minisweagent.agents.default import AgentConfig, DefaultAgent
from contractedge.dataset.benchmark import checked_public_file, editable_policy, file_sha, public_task
from contractedge.experiments import conditional_capacity, m1
from contractedge.execution import field_observation, kubebuilder_product
from contractedge.execution import frozen_scratch, live_supervision
from contractedge.graph_repair.config import variant
from contractedge.graph_repair.harness import bridge_checks, common_entry, common_model, common_paid, common_runtime, investigation, public_feedback, ordinary_batch, post_edit_public_pair
from contractedge.graph_repair.harness import rerun_standard
from contractedge.graph_repair.harness.common_checks import PublishedBuildChecks
from contractedge.graph_repair.prompts.build import agent_config
from contractedge.model.admission import quote_request
from contractedge.model.provider import ModelRequest
from contractedge.tokenizers import utf8_byte_token_bound

import research_selection
from assets import HERE, TOOLS, prepare as install_asset, prepare_parser, read
from benchmark_index import INDEX, NATIVE_TOOLS, REBUILT, SCORE_LOCK, case_ids as registered_case_ids, case_index, supplementary_case

SYSTEM = HERE.parent
DATASET = 'c23f3baab3e1e59371912b6f783ddbbc37e969e4'
SOURCE = 'd72a0d63465558a94fb9a79a11b0d011e1938e16'
TEMPLATE = SYSTEM/'tests/graph_repair/livesweagent.fixture.yaml'
PUBLISHED_TOOLS = HERE/'public-tools'
ENDPOINT = common_paid.OFFICIAL_ENDPOINT
PHASES = ('live_required_free','sealed_retained','score_required_free','score_start_margin','post_score_retained')


def private(path):
    path = path.resolve()
    if path.is_relative_to(SYSTEM.parent):
        raise ValueError('Use a private work root outside the checkout')
    return path


def write(path, data):
    if not isinstance(data, bytes):
        data = (json.dumps(data,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()
    with path.open('xb') as stream:
        stream.write(data)


def source_id():
    actual = common_entry.tool_identity(SYSTEM/'src/contractedge')
    if actual != read(HERE/'VERSION.json')['implementation_sha256']:
        raise ValueError('Release system source differs from its frozen implementation')
    if m1.LIVE_CITATION_PROJECTION != 'verified-coordinates-v1':
        raise ValueError('The adopted M1 projection is required')
    return actual


def image(reference, expected=None):
    value = subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',reference],
                                    text=True,timeout=20).strip()
    if expected and value != expected:
        raise ValueError(f'Docker image identity differs for {reference}')
    return value


def local_topology(destination, scratch_root=None):
    if scratch_root is not None:
        frozen_scratch.bind(scratch_root)
        if frozen_scratch.validate(scratch_root).is_relative_to(SYSTEM.parent):
            raise ValueError("Frozen scratch must be outside the system checkout")
    available, topology = ordinary_batch.measure(ordinary_batch.system_locations(destination))
    if len(available) != 1 or (scratch_root is None and Path('/tmp').stat().st_dev != int(next(iter(available)))):
        raise ValueError('This release resource table requires one shared filesystem for output, Docker and tmp; '
                         'obtain a new per-device plan before deployment on a different topology')
    return next(iter(available)), topology


def case_assets(root, cid, arm):
    legacy = read(HERE/'cases.json')
    if cid in legacy:
        config = legacy[cid]
        data = install_asset(root,config['public_asset'],download=False)/'public'
    else:
        config, data = supplementary_case(root, cid)
    profile = copy.deepcopy(config['profiles'][arm])
    row, directory, task, manifest = public_task(data,cid)
    case = profile['case']
    if file_sha(data/'manifest.jsonl') != case['public_manifest_sha256']:
        raise ValueError('Wrong public manifest')
    for name in ('source_sha256','task_manifest_sha256'):
        if row[name]!=case[name]:
            raise ValueError(f'Wrong case identity: {name}')
    files = {str(checked_public_file(directory,manifest,name)):manifest['file_sha256'][name]
             for name in manifest['files']}
    files[str(directory/'manifest.json')] = row['task_manifest_sha256']
    files[str(data/'manifest.jsonl')] = case['public_manifest_sha256']
    text_path = task.get('requirement_file','task.yaml')
    task_text = (task['requirement'] if 'requirement_file' not in task
                 else checked_public_file(directory,manifest,text_path).read_text())
    name = 'execution_contract.json' if profile.get('shared_public', {}).get('kind')=='published-dedicated' else 'environment.json'
    environment = checked_public_file(directory,manifest,name)
    from contractedge.execution.published_build_compat import legacy_build
    if legacy_build(profile['case']['id'], read(environment), environment) != config['public_runtime']:
        raise ValueError('Public execution contract changed')
    return config,profile,data,task,task_text,text_path,files


def configure_ordinary_shell(profile, arm, *, single):
    if (not single and arm in ('BASELINE', 'RESEARCH')
            and profile.get('method_image') == common_runtime.GO_METHOD_IMAGE):
        common_runtime.shell_environment(profile['tools'], profile['method_image'])
        profile['tools'] = {**profile['tools'], 'shell_environment': common_runtime.GO_SHELL_ENVIRONMENT}


def render_configs(root, batch, cid, arm, tag, device, *, synthetic=False, single=False, run_label=None,
                   bridge_basis_policy=None, scratch_root=None, post_edit_public_pair_enabled=False,
                   public_dependency_locator=None, research_post_edit_public=False, public_product_check=None,
                   pair_calls=post_edit_public_pair.DEFAULT_CALLS, read_presentation=None, standard=None):
    run_label = run_label or tag
    if standard is not None and (standard != rerun_standard.VERSION or synthetic
                                 or arm not in rerun_standard.ARMS or post_edit_public_pair_enabled
                                 or (research_post_edit_public and arm != 'RESEARCH')
                                 or bridge_basis_policy is not None):
        raise ValueError('The rerun standard applies to funded ordinary and research slots only')
    bridge_pair = arm in bridge_checks.ARMS and not post_edit_public_pair_enabled
    underlying_arm = 'RESEARCH' if bridge_pair or post_edit_public_pair_enabled else arm
    config,profile,public,task,text,name,files = case_assets(root,cid,underlying_arm)
    configure_ordinary_shell(profile, arm, single=single)
    profile[common_runtime.PUBLIC_EXECUTION_FEEDBACK_FIELD] = common_runtime.PUBLIC_EXECUTION_FEEDBACK_VERSION
    if post_edit_public_pair_enabled:
        policy = post_edit_public_pair.selection_marker(public_dependency_locator, public_product_check, read_presentation)
        if (single or synthetic or bridge_basis_policy is not None or arm not in post_edit_public_pair.ARMS
                or cid not in post_edit_public_pair.registered_case_order(policy)
                or profile.get('shared_public', {}).get('kind') != (
                    'published-build' if policy in post_edit_public_pair.PRODUCT_POLICIES else 'published-bridge')
                or profile['research']['m4'] != {'kind': 'unregistered'}
                or {post_edit_public_pair.OPTION, post_edit_public_pair.MARKER,
                    post_edit_public_pair.LOCATOR_FIELD, kubebuilder_product.OPTION,
                    post_edit_public_pair.READ_PRESENTATION_FIELD} & profile.keys()):
            raise ValueError('Post-edit validation needs a registered research arm with M4 abstention')
        if policy in post_edit_public_pair.PRODUCT_POLICIES:
            _, directory, _, manifest = public_task(public, cid)
            kubebuilder_product.verify_assets(cid, profile['case']['source_sha256'], directory,
                                             manifest=profile['case']['task_manifest_sha256'])
            if policy == post_edit_public_pair.PRODUCT_READ_PAIR or arm == 'TREATMENT':
                profile[post_edit_public_pair.MARKER] = policy
                profile[kubebuilder_product.OPTION] = public_product_check
            if read_presentation is not None and arm == 'TREATMENT':
                profile[post_edit_public_pair.READ_PRESENTATION_FIELD] = read_presentation
        else:
            profile[post_edit_public_pair.MARKER] = policy
        if policy not in post_edit_public_pair.PRODUCT_POLICIES and (arm == 'TREATMENT' or
                                                              policy == post_edit_public_pair.LOCATOR_PAIR):
            profile[post_edit_public_pair.OPTION] = post_edit_public_pair.POLICY
    if research_post_edit_public:
        profile[post_edit_public_pair.MARKER] = post_edit_public_pair.RESEARCH_OPT_IN
        profile[post_edit_public_pair.OPTION] = post_edit_public_pair.POLICY
    if public_dependency_locator is not None and (not post_edit_public_pair_enabled or arm == 'TREATMENT'):
        profile[post_edit_public_pair.LOCATOR_FIELD] = public_dependency_locator
        common_entry.validate_public_dependency_locator(profile)
    if bridge_basis_policy is not None and not bridge_pair:
        raise ValueError('A public basis policy requires a bridge comparison arm')
    if bridge_pair:
        bridge_checks.pair_identity(bridge_basis_policy)
    ceiling, calls = ('3.60',12) if single or (synthetic and not bridge_pair) else ('7.20',24)
    if post_edit_public_pair_enabled:
        calls = pair_calls
    profile.update(tools_sha256=common_entry.tool_identity(PUBLISHED_TOOLS),
                   live_yaml_sha256=file_sha(TEMPLATE), model=common_paid.MODEL.copy(),
                   request_capacity=common_paid.RESEARCH_CAPACITY.copy(),
                   pricing={**common_paid.RATES,'limit_cny':ceiling,
                            'version':'deepseek-qualified-conservative-cny-2-8',
                            'usage_kind':'SYNTHETIC_LOCAL' if synthetic else 'PROVIDER_REPORTED'},
                   budget={'calls':calls,'tokens':1_600_000,'wall_seconds':3600,'finalization_seconds':180})
    if standard is not None:
        # Every limit is replaced; nothing falls back to the 24-call profile.
        rerun_standard.apply(profile, usage_kind='PROVIDER_REPORTED')
    floors = config.get('resource_floors', {}).get(underlying_arm)
    if not synthetic and floors is None:
        raise ValueError(f'{cid}: no pinned administrator scoring and phase-resource lock for {underlying_arm}')
    if bridge_pair and arm == 'TREATMENT':
        # At most 24 new launches (calibration plus edits). Full streams and
        # bounded derived records are kept. Only one isolated build is live.
        for phase, extra_bytes in (('live_required_free', 1024**3),
                                   ('sealed_retained', 512*1024**2), ('post_score_retained', 512*1024**2)):
            floors[phase] = ordinary_batch.add(floors[phase], {'bytes': extra_bytes, 'inodes': 8192})
    if post_edit_public_pair_enabled or research_post_edit_public:
        # Reserve registered capacity for the disposable public copy and retained evidence.
        floors = dict(floors)
        for phase, increment in post_edit_public_pair.EXTRA_FLOORS.items():
            floors[phase] = ordinary_batch.add(floors[phase], increment)
    if synthetic and not bridge_pair:
        # The fixed submission fixture performs no build or scoring. Keep
        # the controller's 2 GiB protection and bound disposable carry-over.
        # These limits never enter a funded profile or a pair manifest.
        floors = {
            'live_required_free':{'bytes':2*1024**3,'inodes':100_000},
            'sealed_retained':{'bytes':128*1024**2,'inodes':12_000},
            'score_required_free':{'bytes':0,'inodes':0},
            'score_start_margin':{'bytes':0,'inodes':0},
            'post_score_retained':{'bytes':128*1024**2,'inodes':12_000},
        }
    phases = {key:{device:floors[key]} for key in PHASES}
    argv = [sys.executable,'-m','contractedge.graph_repair.harness.common_entry',
            '--out',str(batch/f'live-{run_label}'),'--profile',str(batch/f'{tag}.profile.json'),
            '--public',str(public),'--tools',str(PUBLISHED_TOOLS),'--live-yaml',str(TEMPLATE)]
    inputs = {'public':str(public),'tools':str(PUBLISHED_TOOLS),'template':str(TEMPLATE),'helm':None,'modules':None}
    if scratch_root is not None:
        scratch = frozen_scratch.validate(scratch_root)
        if str(scratch.stat().st_dev) != device or scratch == batch or batch.is_relative_to(scratch):
            raise ValueError('Frozen scratch and output must be distinct on the same filesystem')
        profile['scratch_root'] = str(scratch)
    packet = None
    if underlying_arm == 'RESEARCH':
        parser = prepare_parser(root,download=False)
        argv += ['--m2-go-parser',str(parser),'--m2-go-parser-sha256',file_sha(parser)]
        files[str(parser)] = file_sha(parser)
        inputs['m2_go_parser'] = str(parser)
        packet_path = batch/f'{tag}.packet.json'
        if bridge_pair:
            write(packet_path, bridge_checks.PACKET.read_bytes())
            if arm == 'TREATMENT':
                check = batch / f'{tag}.check.json'
                write(check, bridge_checks.CHECK.read_bytes())
                profile['research']['m4'] = {'kind': bridge_checks.KIND, 'id': bridge_checks.CHECK_ID,
                                             'file': check.name, 'sha256': file_sha(check)}
                files[str(check)] = file_sha(check)
                if bridge_basis_policy is not None:
                    basis = batch / bridge_checks.BASIS.name
                    write(basis, bridge_checks.BASIS.read_bytes())
                    profile['research']['m4']['basis_binding'] = bridge_checks.basis_reference(basis.name)
                    files[str(basis)] = file_sha(basis)
        elif 'm1_packet' in config:
            write(packet_path,(HERE/config['m1_packet']).read_bytes())
            if file_sha(packet_path)!=profile['research']['m1']['sha256']:
                raise ValueError('Registered 5940 B-prime public inputs changed')
        else:
            write(packet_path,{'documents':[{'first_line':1,'id':'task','path':name,
                                             'source_kind':'public_requirement','text':text}]})
        packet = read(packet_path)
        resource_path = batch/f'{tag}.resources.json'
        write(resource_path,{k:phases[k] for k in PHASES if k!='post_score_retained'} | {
            'score_root':str(batch),'devices_by_role':dict.fromkeys(('run','score','tmp','docker'),device),
            'prior_group_retained':{}, **({'scratch_root':str(scratch_root)} if scratch_root is not None else {})})
        profile['research']['m1'].update(file=packet_path.name,sha256=file_sha(packet_path))
        profile['research_fusion'].update(implementation_sha256=source_id(),
                                          resources={'file':resource_path.name,'sha256':file_sha(resource_path)})
        inputs.update(m1_packet=str(packet_path),research_resources=str(resource_path))
        for file in (packet_path,resource_path):
            files[str(file)] = file_sha(file)
        if profile['research']['m4']['kind']=='offline-krusty':
            tools = install_asset(root,TOOLS,download=False)
            m4 = profile['research']['m4']
            fixture = SYSTEM/'configs/live-research-5940'
            target = batch/f'{tag}.registered'
            from shutil import copytree
            copytree(fixture,target,ignore=lambda _,files: {'m1-b-prime.json'} & set(files))
            m4.update(file=f'{target.name}/trigger.json',fixture_root=f'{target.name}/fixtures')
            helm, modules = tools/'bin/helm', tools/'5940-modules'
            inputs.update(helm=str(helm),modules=str(modules))
            argv += ['--check-modules',str(modules),'--check-helm',str(helm)]
            files[str(helm)] = file_sha(helm)
            files.update({str(p):file_sha(p) for p in target.rglob('*') if p.is_file()})
            image(m4['image'],m4['image'])
    route = profile.get('shared_public')
    if single:
        if arm!='BASELINE' or route is None or route['kind']!='published-build':
            raise ValueError('A standalone funded slot uses the adopted native public build route')
        profile.pop('shared_public')
        profile.update(research={'editing':'native-shell','m4':{**route,'kind':'published-build'}},
                       implementation_sha256=source_id())
    image(profile['method_image'],profile['method_image'])
    from contractedge.execution import published_helm
    if route and route['kind'] == published_helm.ROUTE:
        published_helm.image_reference(config['public_runtime']['runtime_image'])
    else:
        image(config['public_runtime']['runtime_image'])
    return profile,argv,inputs,files,phases,packet,task,text,route,config


def first_request(profile, task, text, route, packet, runtime):
    if packet is not None:
        return m1.request_for(packet,{'schema':m1.CONFIG_SCHEMA,'m1':'evidence-roles',**m1.MODEL_PROFILE})
    build = route is not None and route['kind']=='published-build'
    config = agent_config(TEMPLATE.read_text(),variant('live-equivalent'),formal_live=True,published_build_only=build,
                          keep_live_tools=build and rerun_standard.enabled(profile))
    fields = {field.name for field in dataclasses.fields(AgentConfig)}
    opts = {key:value for key,value in config['agent'].items() if key in fields}
    opts.update(step_limit=0,cost_limit=0)
    stub = SimpleNamespace(get_template_vars=lambda: {})
    renderer = DefaultAgent(stub,stub,**opts)
    local = subprocess.check_output(['docker','run','--rm','--pull=never','--network=none','--read-only',
        '--cap-drop=ALL','--security-opt=no-new-privileges','--memory=1g','--pids-limit=128','--cpus=1',
        '--entrypoint','python3',profile['method_image'],'-c',
        'import json,platform;print(json.dumps(platform.uname()._asdict()))'],text=True,timeout=60)
    if build:
        text = PublishedBuildChecks.task(SimpleNamespace(scenario=route['scenario']),text,editable_policy(task,runtime))
    elif route:
        label = 'runner' if route['kind']=='published-dedicated' else 'bridge'
        text += (f'\n\nFor the registered public {label}, issue standalone `ce-public`. '
                 'Its observations describe the published scenario only.')
        text += common_entry.public_dependency_note(profile, runtime)
    renderer.extra_template_vars = {'task':text,**json.loads(local)}
    messages = tuple({'role':role,'content':renderer.render_template(opts[key])}
                     for role,key in (('system','system_template'),('user','instance_template')))
    model = profile['model']
    return ModelRequest(model['id'],'common-live-v1',messages,model['max_output_tokens'],
                        model['temperature'],thinking=model['thinking'])


def capture(profile,request):
    adapter = common_model.OfficialLiveProvider(profile,'http://127.0.0.1:1',None,fixture=True)
    q = quote_request(adapter,request,utf8_byte_token_bound)
    check = conditional_capacity.preflight(q,**profile['request_capacity'],
        remaining_authorization_micro_cny=round(float(profile['pricing']['limit_cny'])*1_000_000),
        **common_paid.RATES)
    if check.rejections or adapter.entered:
        raise ValueError('First request refused before transport')
    return q.prepared.body,{'sha256':check.body_sha256,'bytes':check.wire_bytes,
        'input_bound':check.input_token_bound,'output_reserve':check.output_token_reserve,
        'reservation_micro_cny':check.fee_reserve_micro_cny}


def score_binding(admin, cid, config):
    """Check restricted admin registration metadata. This function never scores."""
    binding_path = (admin/f'{cid}.json').resolve(strict=True)
    binding = read(binding_path)
    if (binding['case_id']!=cid or binding['release']!=config['score_published_release']
            or any(binding[k]!=value for k,value in config['score_identity'].items())
            or binding['images']!=config['score_images']
            or binding.get('result_contract')!=config['score_admin_lock'].get('result_contract')
            or binding.get('score_timeout_seconds')!=config['score_admin_lock'].get('scorer_timeout_seconds')):
        raise ValueError('Admin binding does not match the release case')
    files = binding['files']
    for required in config['score_admin_lock']['evaluation'],config['score_admin_lock']['tools']:
        for name,digest in required.items():
            if not any(Path(path).parts[-len(Path(name).parts):]==Path(name).parts and verified==digest
                       for path,verified in files.items()):
                raise ValueError(f'Missing current release score asset: {name}')
    if any(not Path(p).is_absolute() or file_sha(Path(p)) != digest for p,digest in files.items()):
        raise ValueError('Restricted admin file hash differs')
    for name,digest in config['score_public_identity'].items():
        # The frozen evaluation may store the Broken archive under another file name; its digest is the identity.
        declared_broken = (name=='broken-source.tar.gz' and binding['broken']['sha256']==digest
                           and files.get(binding['broken']['path'])==digest)
        if not declared_broken and not any(Path(path).name==name and expected==digest for path,expected in files.items()):
            raise ValueError(f'Missing pinned admin file: {name}')
    argv = binding['argv_template']
    if (len(argv)!=10 or argv[2:7:2]!=['--evaluation-root','--case-id','--patch']
            or argv[5]!=cid or argv[-2]!='--output'
            or files.get(argv[1])!=config['score_admin_lock']['tools'][config['score_admin_lock']['entry']]
            or files.get(binding['adapter_path'])!=binding['adapter_sha256']
            or files.get(binding['broken']['path'])!=binding['broken']['sha256']):
        raise ValueError('Independent score argv, adapter or archive not bound')
    ordinary_batch.verify_scoring_assets([{'score_assets':{k:binding[k] for k in ('files','images')}}])
    return binding_path,binding


def selected_score_registrations(case_ids):
    registry = read(SCORE_LOCK)
    missing = set(case_ids) - registry.keys()
    if missing:
        raise ValueError('No pinned administrator scoring and phase-resource lock for: '
                         + ', '.join(sorted(missing)))
    return {case_id: registry[case_id] for case_id in sorted(case_ids)}


def verify_selected_score_registrations(snapshot):
    bound = read(snapshot)
    if not bound or bound != selected_score_registrations(bound):
        raise ValueError('A selected score registration changed')


def prepare_batch(root, batch, case_ids, seed, admin, mode, *, preregistration=(), bridge_basis_policy=None,
                  qualification_only=False, scratch_root=None, round_unit=None, public_dependency_locator=None,
                  research_public_dependency_locator=None, research_post_edit_public_validation=None,
                  public_product_check=None, research_investigation=None, research_public_feedback=None,
                  standard=None):
    source_id()
    if standard is not None and (qualification_only or not (
            (mode == 'single' and round_unit is None)
            or (mode in (ordinary_batch.BASELINE_MODE, ordinary_batch.RESEARCH_MODE) and round_unit is not None))):
        raise ValueError('The rerun standard is registered for single slots and ordered baseline or research rounds only')
    if scratch_root is not None:
        scratch = frozen_scratch.validate(scratch_root)
        if any(scratch.is_relative_to(path) for path in (root, admin)):
            raise ValueError('Frozen scratch must be separate from public and administrator asset roots')
    research_options = any(value is not None for value in (
        research_public_dependency_locator, research_post_edit_public_validation, research_investigation,
        research_public_feedback))
    if research_public_feedback is not None and research_public_feedback not in public_feedback.VERSIONS:
        raise ValueError('Invalid research public feedback version')
    if research_investigation is not None and research_investigation not in investigation.VERSIONS:
        raise ValueError('Invalid research investigation version')
    research_serial = mode == ordinary_batch.RESEARCH_MODE
    if research_options and ((mode != 'pairs' and not research_serial) or not round_unit
                             or qualification_only or public_dependency_locator is not None):
        raise ValueError('Research-only options require a fresh ordered ordinary/research pair')
    if (research_post_edit_public_validation is not None
            and (research_post_edit_public_validation != post_edit_public_pair.POLICY
                 or any(case not in post_edit_public_pair.CASE_ORDER
                        and case not in public_feedback.rules(research_public_feedback)
                        for case in case_ids))):
        raise ValueError('Automatic validation requires the versioned and already qualified published bridge cases')
    baseline_serial = mode == ordinary_batch.BASELINE_MODE
    if baseline_serial and (not round_unit or qualification_only or public_dependency_locator is not None):
        raise ValueError('Baseline mode needs a frozen ordinary round without research options')
    serial = baseline_serial or research_serial
    case_options = {}
    if research_serial:
        if (not round_unit or qualification_only or preregistration or public_dependency_locator is not None
                or research_public_dependency_locator is not None or research_post_edit_public_validation is not None):
            raise ValueError('Research-only preparation requires a fresh ordered round with case options')
        selection_path = Path(round_unit['root'])/'SELECTION.json'
        selected = research_selection.read(selection_path)
        case_options = research_selection.unit_options(selected, round_unit['number'], case_ids, seed)
        if (selected[investigation.FIELD] != research_investigation
                or selected[public_feedback.FIELD] != research_public_feedback):
            raise ValueError('Research versions differ from selection')
    auto_pair = mode == post_edit_public_pair.MODE
    if public_product_check is not None and not auto_pair:
        raise ValueError('The product check is restricted to its ordered research comparison')
    if round_unit is not None and (mode not in ('pairs', ordinary_batch.BASELINE_MODE, ordinary_batch.RESEARCH_MODE, post_edit_public_pair.MODE) or scratch_root is None):
        raise ValueError("A round unit requires an ordered mode and frozen scratch")
    if auto_pair and (len(case_ids) != 1 or not preregistration or not round_unit or qualification_only):
        raise ValueError('The post-edit public validation pair needs one case and an ordered preregistered round')
    pair_calls = post_edit_public_pair.DEFAULT_CALLS
    read_presentation = None
    if auto_pair:
        selection = Path(round_unit['root'])/'SELECTION.json'
        if selection in preregistration:
            selected = read(selection)
            read_presentation = selected.get(post_edit_public_pair.READ_PRESENTATION_FIELD)
            if public_product_check is not None:
                pair_calls = post_edit_public_pair.selection_call_limit(selected)
        pair_policy = post_edit_public_pair.selection_marker(
            public_dependency_locator, public_product_check, read_presentation)
    else:
        pair_policy = None
    bridge_pair = mode == bridge_checks.MODE
    if bridge_basis_policy is not None and not bridge_pair:
        raise ValueError('A public basis policy requires the public bridge pair')
    if bridge_pair and (case_ids != [bridge_checks.CASE] or not preregistration):
        raise ValueError('The public bridge pair needs the registered development case and preregistration')
    if (mode == 'pairs' or serial) and not 1<=len(set(case_ids))==len(case_ids)<=2:
        raise ValueError('Specify one or two distinct cases for an ordered batch')
    if mode=='single' and len(case_ids)!=1:
        raise ValueError('A single run binds one case')
    extended = set(case_ids) - read(HERE/'cases.json').keys()
    selected_scores = selected_score_registrations(extended)
    batch.mkdir(mode=0o700)
    rng = random.Random(seed)
    cases = list(case_ids) if serial else sorted(case_ids)
    if not serial:
        rng.shuffle(cases)
    device,topology = local_topology(batch/'not-claimed', scratch_root)
    slots, manifest_rows, bound = {}, [], {}
    entries = ('live.py', 'score_admin.py')
    if round_unit is not None:
        entries += ('round_guard.py', 'run_pair.py')
        if round_unit.get('delivery_policy'):
            entries += ('prepare_round.py', 'recover_delivery.py')
    for entry in entries:
        bound[str(HERE/entry)] = file_sha(HERE/entry)
    if research_serial:
        for path in (selection_path, HERE/'research_selection.py', HERE/'prepare_round.py'):
            bound[str(path)] = file_sha(path)
    if extended:
        snapshot = batch/'case-score-registrations.json'
        write(snapshot, selected_scores)
        for path in (INDEX, snapshot, NATIVE_TOOLS, REBUILT, HERE/'benchmark_index.py'):
            bound[str(path)] = file_sha(path)
    experiment = {}
    if bridge_pair:
        experiment = {
            'public_bridge': bridge_checks.pair_identity(bridge_basis_policy),
            'system_commit': subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'], text=True).strip(),
            'preregistration': {str(path):file_sha(path) for path in preregistration},
        }
        bound.update(experiment['preregistration'])
        for path in (bridge_checks.CHECK, bridge_checks.PACKET, Path(bridge_checks.__file__),
                     Path(bridge_checks.m4_yaml.__file__)):
            bound[str(path)] = file_sha(path)
        if bridge_basis_policy is not None:
            for path in (bridge_checks.BASIS, Path(bridge_checks.public_basis_binding.__file__)):
                bound[str(path)] = file_sha(path)
        for name in ('run_pair.py','score_permission_probe.py','score_permission_tools.py',
                     'cases.json','VERSION.json','SHA256SUMS'):
            bound[str(HERE/name)] = file_sha(HERE/name)
        for name in ('supplemental_score_launch.py','supplemental_score_preflight.py','supplemental_baseline.py'):
            path = SYSTEM/'scripts'/name
            bound[str(path)] = file_sha(path)
    if auto_pair:
        experiment = {
            post_edit_public_pair.MARKER: pair_policy,
            'system_commit': subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'], text=True).strip(),
            'preregistration': {str(path):file_sha(path) for path in preregistration},
        }
        bound.update(experiment['preregistration'])
        for name in ('prepare_round.py', 'score_permission_probe.py', 'score_permission_tools.py',
                     'cases.json', 'VERSION.json', 'SHA256SUMS'):
            bound[str(HERE/name)] = file_sha(HERE/name)
        for name in ('supplemental_score_launch.py', 'supplemental_score_preflight.py', 'supplemental_baseline.py'):
            path = SYSTEM/'scripts'/name
            bound[str(path)] = file_sha(path)
    run_namespace = uuid4().hex if extended or auto_pair or research_options or serial else None
    for cid in cases:
        arms = (post_edit_public_pair.registered_case_order(pair_policy)[cid] if auto_pair else
                sorted(bridge_checks.ARMS) if bridge_pair else
                ['RESEARCH'] if research_serial else
                ['BASELINE'] if mode=='single' or baseline_serial else ['BASELINE','RESEARCH'])
        if not auto_pair and not serial:
            rng.shuffle(arms)
        for arm in arms:
            tag = f'{cid}.{arm}'
            run_label = (f'm4m5-{seed}-{tag}' if bridge_pair else
                         f'main140-{run_namespace}-{tag}' if run_namespace else tag)
            options = case_options.get(cid, {})
            locator = options.get(post_edit_public_pair.LOCATOR_FIELD, research_public_dependency_locator)
            automatic = options.get(post_edit_public_pair.OPTION, research_post_edit_public_validation)
            p,command,inputs,files,phases,packet,task,text,route,config = render_configs(
                root,batch,cid,arm,tag,device,single=mode=='single',run_label=run_label,
                bridge_basis_policy=bridge_basis_policy, scratch_root=scratch_root,
                post_edit_public_pair_enabled=auto_pair, public_product_check=public_product_check,
                pair_calls=pair_calls, read_presentation=read_presentation,
                public_dependency_locator=(locator if arm == 'RESEARCH' and research_options
                                           else public_dependency_locator),
                research_post_edit_public=(arm == 'RESEARCH' and automatic is not None),
                standard=standard)
            if arm == 'RESEARCH' and research_investigation is not None:
                p[investigation.FIELD] = research_investigation
            if arm == 'RESEARCH' and research_public_feedback is not None:
                p[public_feedback.FIELD] = research_public_feedback
            if research_serial and arm == 'RESEARCH' and automatic in post_edit_public_pair.SERIAL_POLICIES:
                p[post_edit_public_pair.OPTION] = automatic
            if research_serial and arm == 'RESEARCH' and field_observation.OPTION in options:
                p[field_observation.OPTION] = options[field_observation.OPTION]
            admin_path,scoring = score_binding(admin,cid,config)
            bound[str(admin_path)] = file_sha(admin_path)
            profile_path = batch/f'{tag}.profile.json'
            body = batch/f'{tag}.first-request.body'
            wire,quote = capture(p,first_request(p,task,text,route,packet,config['public_runtime']))
            write(body,wire)
            write(batch/f'{tag}.quote.json',quote)
            slot = {'id':cid,'live_out':str(batch/f'live-{run_label}'),'score_out':str(batch/f'score-{run_label}'),
                    'arm':arm,'profile':str(profile_path),'score_binding':str(admin_path),
                    'score_assets':{**{k:scoring[k] for k in ('files','images','adapter_sha256')},
                                    **({'result_contract':scoring['result_contract']}
                                       if 'result_contract' in scoring else {}),
                                    **({'score_timeout_seconds': scoring['score_timeout_seconds']}
                                       if 'score_timeout_seconds' in scoring else {})},
                    'case_binding':p['case'],'shared_public':route,'phases':phases}
            if bridge_pair:
                slot['bridge_pair'] = bridge_checks.arm_identity(arm, bridge_basis_policy)
                if bridge_basis_policy is not None:
                    slot['bridge_basis_policy'] = bridge_basis_policy
            if post_edit_public_pair.MARKER in p:
                slot[post_edit_public_pair.MARKER] = p[post_edit_public_pair.MARKER]
            manifest_rows.append(slot)
            slots[tag] = {'argv':command+['--endpoint',ENDPOINT],'inputs':inputs,'quote':quote,'slot':slot,
                          'profile':p,'body':str(body),'files':files}
    manifest_path = batch/'resources.json'
    schema = (post_edit_public_pair.SCHEMA if auto_pair else ordinary_batch.BRIDGE_PAIR_SCHEMA if bridge_pair else
              ordinary_batch.SCHEMA if mode=='single' else ordinary_batch.BASELINE_SERIAL_SCHEMA if baseline_serial
              else ordinary_batch.RESEARCH_SERIAL_SCHEMA if research_serial else ordinary_batch.FUSION_SERIAL_SCHEMA)
    if auto_pair:
        post_edit_public_pair.verify_slots(manifest_rows)
    if bridge_pair:
        ordinary_batch.validate_bridge_pair(manifest_rows, experiment['public_bridge'])
    write(manifest_path,{'schema':schema,'dataset_main':DATASET,'topology':topology,'cases':manifest_rows,
                        **({'public_bridge':experiment['public_bridge']} if bridge_pair else {}),
                        **({'scratch_root':str(scratch_root)} if scratch_root is not None else {})})
    for tag,row in slots.items():
        p,slot = row.pop('profile'),row['slot']
        if round_unit is not None:
            p['round_unit'] = round_unit
        marker = {'manifest':manifest_path.name,'sha256':file_sha(manifest_path)}
        if mode=='single':
            p['ordinary_batch'] = marker
        else:
            p['fusion_pair'] = {**marker,'arm':slot['arm'],'implementation_sha256':source_id()}
            row['inputs']['fusion_pair'] = str(manifest_path)
        path = Path(slot['profile'])
        write(path,p)
        common_entry.load_profile(path)
        row['files'].update({str(f):file_sha(f) for f in [path,Path(row['body']),manifest_path,TEMPLATE]})
        row['files'][slot['score_binding']] = bound[slot['score_binding']]
        bound.update(row['files'])
    plan = ordinary_batch.serial_plan([x['phases'] for x in manifest_rows])
    output = batch/'freeze.json'
    if extended:
        verify_selected_score_registrations(snapshot)
    write(output,{'release':SOURCE,'implementation_sha256':source_id(),'dataset':DATASET,'mode':mode,
                  **({rerun_standard.FIELD: standard} if standard is not None else {}),
                  'seed':seed,'order':list(slots),'slots':slots,'resources':str(manifest_path),
                  **({'qualification_only': True} if qualification_only else {}),
                  **experiment,
                  **({'scratch_root':str(scratch_root)} if scratch_root is not None else {}),
                  **({'round_unit': round_unit} if round_unit is not None else {}),
                  'serial_resource_plan':plan,'minimum_at_start':ordinary_batch.peak(plan),'files':bound,
                  'research_live_first_request':'Generated after actual B-prime exchange; retain actual wire and gate'})
    print(f'{file_sha(output)}  {output}')


def verified_plan(batch, digest, label, *, qualification=False):
    path = batch/'freeze.json'
    if file_sha(path)!=digest:
        raise ValueError('Run freeze digest differs')
    plan = read(path)
    if (plan.get('qualification_only') is True) != qualification:
        raise ValueError('Formal and local qualification freezes cannot be interchanged')
    if plan['release']!=SOURCE or plan['dataset']!=DATASET or plan['implementation_sha256']!=source_id():
        raise ValueError('Execution code or dataset differs')
    for p, expected in plan['files'].items():
        if file_sha(Path(p)) != expected:
            raise ValueError(f'Frozen asset differs: {Path(p).name}')
    snapshot = batch/'case-score-registrations.json'
    if str(snapshot) in plan['files']:
        verify_selected_score_registrations(snapshot)
    row = plan['slots'][label]
    if plan['mode'] == ordinary_batch.RESEARCH_MODE:
        research_selection.verify(plan)
    if plan['mode'] == bridge_checks.MODE:
        commit = subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'], text=True).strip()
        ordinal = read(Path(plan['resources']))
        policy = ordinary_batch.validate_bridge_pair(ordinal['cases'], ordinal.get('public_bridge'))
        slots = [plan['slots'][slot]['slot'] for slot in plan['order']]
        if (commit != plan.get('system_commit') or plan.get('public_bridge') != ordinal['public_bridge']
                or ordinal['schema'] != ordinary_batch.BRIDGE_PAIR_SCHEMA or slots != ordinal['cases']
                or label != f"{row['slot']['id']}.{row['slot']['arm']}"):
            raise ValueError('The public bridge freeze does not match the installed release or slot')
        profiles = []
        for item in slots:
            profile_path = Path(item['profile'])
            profile = common_entry.load_profile(profile_path)
            bridge_checks.verify_profile(profile, item['arm'], policy)
            if policy is not None and item['arm'] == 'TREATMENT':
                ref = profile['research']['m4']['basis_binding']
                basis = profile_path.with_name(ref['file'])
                if plan['files'].get(str(basis)) != ref['sha256']:
                    raise ValueError('The public bridge freeze lacks its registered basis binding')
            if (profile['research']['m1']['sha256'] != ordinal['public_bridge']['packet_sha256']
                    or profile['fusion_pair']['arm'] != item['arm']):
                raise ValueError('The public bridge profile assets do not match the slot')
            del profile['fusion_pair']
            del profile['research']['m4']
            del profile['research']['m1']['file']
            del profile['research_fusion']['resources']
            profiles.append(profile)
        if profiles[0] != profiles[1]:
            raise ValueError('The two research profiles differ outside the public bridge change')
    if plan['mode'] == post_edit_public_pair.MODE:
        verify_auto_pair(plan, label)
    return plan,row


def verify_auto_pair(plan, label):
    manifest_path = Path(plan['resources'])
    manifest = read(manifest_path)
    slots = [plan['slots'][name]['slot'] for name in plan['order']]
    commit = subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'], text=True).strip()
    slot_policy = post_edit_public_pair.verify_slots(slots)
    if (manifest['schema'] != post_edit_public_pair.SCHEMA or slots != manifest['cases']
            or plan.get(post_edit_public_pair.MARKER) != slot_policy
            or not plan.get('round_unit') or plan.get('system_commit') != commit
            or not plan.get('preregistration') or any(
                plan['files'].get(path) != digest for path, digest in plan['preregistration'].items())
            or plan['order'] != [f"{item['id']}.{item['arm']}" for item in slots] or label not in plan['order']):
        raise ValueError('The post-edit public validation freeze does not match its registered round and slots')
    calls = post_edit_public_pair.DEFAULT_CALLS
    if slot_policy in post_edit_public_pair.PRODUCT_POLICIES:
        selection = Path(plan['round_unit']['root'])/'SELECTION.json'
        expected = plan['preregistration'].get(str(selection))
        if expected is not None or slot_policy == post_edit_public_pair.PRODUCT_READ_PAIR:
            if not expected or file_sha(selection) != expected:
                raise ValueError('Product comparison selection differs from the freeze')
            selected = read(selection)
            if post_edit_public_pair.selection_policy(selected) != slot_policy:
                raise ValueError('Product comparison policy differs from the frozen selection')
            calls = post_edit_public_pair.selection_call_limit(selected)
    profiles = []
    for slot in slots:
        path = Path(slot['profile'])
        profile = common_entry.load_profile(path)
        post_edit_public_pair.verify_profile(profile, slot['arm'], marker=slot_policy)
        if profile['budget']['calls'] != calls:
            raise ValueError('Post-edit comparison profile differs from the selected request limit')
        marker = profile['fusion_pair']
        if (profile['round_unit'] != plan['round_unit']
                or marker['manifest'] != manifest_path.name or marker['sha256'] != file_sha(manifest_path)
                or marker['implementation_sha256'] != plan['implementation_sha256']
                or profile['case'] != slot['case_binding'] or profile['shared_public'] != slot['shared_public']):
            raise ValueError('The post-edit public validation profile does not belong to this frozen slot')
        profiles.append(post_edit_public_pair.same_method(profile))
    if profiles[0] != profiles[1]:
        raise ValueError('Research profiles differ outside the post-edit public validation and instance identities')
    if len({plan['slots'][name]['quote']['sha256'] for name in plan['order']}) != 1:
        raise ValueError('Research arms must have the same initial M1 wire')


def draft(plan, row, path, provider, history, *, round_digest=None):
    keys = ('prior_ledgers','separate_prior_ledgers','ledger_root','ledger_patterns',
            'historical_totals','independent_cap_micro_cny')
    ledger = {k:copy.deepcopy(history[k]) for k in keys}
    s = row['slot']
    manifest = Path(plan['resources'])
    found = False
    for previous in plan['order']:
        preceding = plan['slots'][previous]['slot']
        if preceding['live_out']==s['live_out']:
            found = True
            break
        unit_digest=file_sha(path)
        from round_guard import terminal_case
        isolated=ordinary_batch.require_terminal(terminal_case(preceding),file_sha(manifest),batch=path.parent,slot=previous,
                                                 round_unit=plan.get('round_unit'),round_digest=round_digest,
                                                 unit_digest=unit_digest,bind_run=True,fusion=True)
        if isolated is None:
            live_supervision.require_successful_exit(Path(preceding['live_out']), path.parent/'live-supervision'/previous,
                                                     slot=previous, freeze=unit_digest)
        ledger_path = Path(preceding['live_out'])/'money.json'
        ledger['separate_prior_ledgers'][str(ledger_path)] = file_sha(ledger_path)
    if not found:
        raise ValueError('Unregistered slot')
    if not ledger['prior_ledgers']:
        raise ValueError('The operator must supply a reconciled opening ledger')
    profile = read(Path(s['profile']))
    p = profile['case']
    amount = 3_600_000 if plan['mode']=='single' else 7_200_000
    if rerun_standard.enabled(profile):
        if plan.get(rerun_standard.FIELD) != rerun_standard.VERSION:
            raise ValueError('The rerun profile does not belong to a rerun freeze')
        amount = int(Decimal(rerun_standard.LIMIT_CNY) * 1_000_000)
    return {**ledger,'status':'DRAFT_NOT_AUTHORIZED','schema':common_paid.PUBLISHED_BUILD_SCHEMA
            if plan['mode']=='single' else common_paid.FUSION_PAIR_SCHEMA,
            'comparison_freeze_sha256':file_sha(path),'arm':s['arm'],'run_id':Path(s['live_out']).name,
            'out':s['live_out'],'assets':row['inputs'],'endpoint':ENDPOINT,'provider_config_sha256':file_sha(provider),
            'case_id':p['id'],'dataset_main':DATASET,'dataset_release':p['dataset_release'],
            'max_calls':profile['budget']['calls'],'cap_micro_cny':amount,'funding_cap_micro_cny':amount,
            'profile_sha256':file_sha(Path(s['profile'])),'initial_request_sha256':row['quote']['sha256'],
            'initial_request':{'path':row['body'],'sha256':row['quote']['sha256']},'files':{**row['files'], **({str(path):file_sha(path)} if plan['mode'] in {bridge_checks.MODE, post_edit_public_pair.MODE} or post_edit_public_pair.MARKER in s else {})}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action',required=True)
    make=sub.add_parser('prepare')
    for item in ('root','batch','admin'):
        make.add_argument('--'+item,type=Path,required=True)
    make.add_argument('--case',choices=registered_case_ids(),action='append',required=True)
    make.add_argument('--seed',type=int,required=True)
    make.add_argument('--mode',choices=['pairs','single',ordinary_batch.BASELINE_MODE,ordinary_batch.RESEARCH_MODE,bridge_checks.MODE,post_edit_public_pair.MODE],default='pairs')
    make.add_argument('--bridge-basis-policy', choices=[bridge_checks.public_basis_binding.POLICY])
    make.add_argument('--public-product-check', choices=[kubebuilder_product.VERSION])
    make.add_argument('--public-dependency-locator', choices=[common_entry.PUBLIC_DEPENDENCY_LOCATOR])
    make.add_argument('--research-public-feedback', choices=public_feedback.VERSIONS)
    make.add_argument('--research-investigation', choices=investigation.VERSIONS)
    make.add_argument('--research-public-dependency-locator', choices=[post_edit_public_pair.LOCATOR_VERSION])
    make.add_argument('--research-post-edit-public-validation', choices=[post_edit_public_pair.POLICY])
    make.add_argument('--scratch-root',type=Path)
    make.add_argument('--round-root',type=Path)
    make.add_argument('--round-unit',type=int)
    from contractedge.graph_repair.harness.delivery_isolation import POLICY
    make.add_argument('--delivery-policy',choices=[POLICY])
    make.add_argument('--preregistration', action='append', type=Path, default=[])
    make.add_argument('--standard', choices=[rerun_standard.VERSION])
    for action in ('preflight','draft','execute','inspect'):
        cmd=sub.add_parser(action)
        cmd.add_argument('--batch',type=Path,required=True)
        cmd.add_argument('--freeze',required=True)
        cmd.add_argument('--slot',required=True)
        cmd.add_argument('--round-sha256')
        if action in ('draft','execute'):
            cmd.add_argument('--provider',type=Path,required=True)
            cmd.add_argument('--history',type=Path,required=True)
        if action=='draft':
            cmd.add_argument('--out',type=Path,required=True)
        if action=='execute':
            cmd.add_argument('--authorized',type=Path,required=True)
    a=parser.parse_args()
    batch=private(a.batch)
    if a.action=='prepare':
        if (a.round_root is None) != (a.round_unit is None):
            parser.error('Round root and unit must be supplied together')
        marker = None
        if a.delivery_policy and a.round_root is None:
            parser.error('Local isolation requires an ordered round')
        if a.round_root is not None:
            from round_guard import unit_batch
            root = private(a.round_root)
            if a.round_unit < 1 or batch != unit_batch(root, a.round_unit):
                parser.error('Incorrect round unit location')
            marker = {'root': str(root), 'number': a.round_unit}
            if a.delivery_policy:
                marker['delivery_policy'] = a.delivery_policy
        prepare_batch(private(a.root),batch,a.case,a.seed,private(a.admin),a.mode,
                      preregistration=tuple(map(private,a.preregistration)), bridge_basis_policy=a.bridge_basis_policy,
                      scratch_root=a.scratch_root, round_unit=marker,
                      public_dependency_locator=a.public_dependency_locator,
                      research_investigation=a.research_investigation,
                      research_public_feedback=a.research_public_feedback,
                      research_public_dependency_locator=a.research_public_dependency_locator,
                      research_post_edit_public_validation=a.research_post_edit_public_validation, public_product_check=a.public_product_check,
                      standard=a.standard)
        return 0
    plan,row=verified_plan(batch,a.freeze,a.slot)
    if 'scratch_root' in plan:
        frozen_scratch.bind(plan['scratch_root'])
    from round_guard import verify, require_active_claim
    if a.action != 'inspect':
        verify(plan, batch, a.freeze, a.round_sha256, slot=a.slot)
        if 'round_unit' in plan and a.action in ('draft', 'execute'):
            require_active_claim(batch, a.freeze, a.round_sha256)
    controller = row['argv']
    if a.round_sha256 is not None:
        controller = controller + ['--ordered-round-sha256', a.round_sha256,
                                   '--ordered-unit-sha256', a.freeze]
    if a.action=='preflight':
        return subprocess.run(controller+['--batch-preflight-only'],cwd=SYSTEM,umask=0o022).returncode
    live_out=Path(row['slot']['live_out'])
    journal=batch/'live-supervision'/a.slot
    if a.action=='inspect':
        print(json.dumps(live_supervision.inspect(live_out,journal),ensure_ascii=False,indent=2))
        return 0
    provider=private(a.provider)
    record=draft(plan,row,batch/'freeze.json',provider,read(private(a.history)),round_digest=a.round_sha256)
    if a.action=='draft':
        write(private(a.out),record)
        return 0
    authorized=read(private(a.authorized))
    source=authorized.pop('source',None)
    if (not isinstance(source,str) or not source.strip()
            or authorized!={**record,'status':'AUTHORIZED'}):
        raise ValueError('The independent approval must match the freshly bound draft and contain its actual source')
    env = dict(os.environ, MSWEA_GLOBAL_CONFIG_DIR=str(batch/'mini-config'),MSWEA_SILENT_STARTUP='1')
    journal.parent.mkdir(mode=0o700,exist_ok=True)
    return live_supervision.supervise(
        controller+['--provider-config',str(provider),'--authorization',str(a.authorized.resolve())],
        cwd=SYSTEM,env=env,out=live_out,log=journal,
        binding={'slot':a.slot,'freeze_sha256':a.freeze,'profile_sha256':file_sha(Path(row['slot']['profile'])),
                 'authorization_sha256':file_sha(a.authorized.resolve())})


if __name__=='__main__':
    raise SystemExit(main())
