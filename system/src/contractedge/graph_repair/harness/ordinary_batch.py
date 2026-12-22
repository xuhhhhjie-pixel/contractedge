"""Capacity and serial completion gates for bound ordinary Live batches."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from contractedge.dataset.benchmark import confined, file_sha
from contractedge.graph_repair.harness import (bridge_checks, native_score_result, post_edit_public,
                                                   post_edit_public_pair)
from contractedge.graph_repair.harness.common_paid import PUBLISHED_BUILD_M2_PAIR
from contractedge.graph_repair.harness.live_score_resources import FIELDS, plan

SCHEMA = 'contractedge.ordinary_live_score_batch.v1'
PAIR_SCHEMA = 'contractedge.ordinary_same_case_live_score_pair.v1'
FUSION_PAIR_SCHEMA = 'contractedge.fusion_same_case_live_score_pair.v1'
BASELINE_MODE = 'baseline'
RESEARCH_MODE = 'research'
RESEARCH_SERIAL_SCHEMA = 'contractedge.research_serial_live_score_batch.v1'
BASELINE_SERIAL_SCHEMA = 'contractedge.baseline_serial_live_score_batch.v1'
FUSION_SERIAL_SCHEMA = 'contractedge.fusion_serial_live_score_batch.v1'
BRIDGE_PAIR_SCHEMA = 'contractedge.public_bridge_live_score_pair.v1'
FUSION_PUBLIC_OUTCOMES = {
    'CHECK_BUILD_FAILED', 'OBSERVED_ASSERTION_PASS', 'OBSERVED_ASSERTION_FAIL',
    'OBSERVED_EXPECTED_BUSINESS_ERROR', 'EXIT_ONLY', 'UNOBSERVED',
}
EMPTY = dict.fromkeys(FIELDS, 0)
SCORE_OUTCOMES = {('PASS', 'ALL_EXPECTED_CELLS_MATCH'),
                  ('SEMANTIC_FAIL', 'REQUIRED_BEHAVIOR_FAILED')}


def read(path):
    return json.loads(path.read_bytes())


def add(left, right):
    return {k: left[k] + right[k] for k in FIELDS}


def serial_plan(cases):
    prior = {}
    rows = []
    for case in cases:
        score = case['score_required_free']
        live = case['live_required_free']
        if any(not any(r.get('bytes',0)>0 and r.get('inodes',0)>0 for r in phase.values())
               for phase in (score, live)):
            raise ValueError('The batch needs explicit Live and scoring capacity')
        final = case['post_score_retained']
        phases = plan(live, case['sealed_retained'], score, case['score_start_margin'])
        # Validate post-score resources using the same units as the planner.
        plan({}, final, {})
        devices = set(prior) | set(phases) | set(final)
        if any(final.get(d,EMPTY)[k] < case['sealed_retained'].get(d,EMPTY)[k]
               for d in devices for k in FIELDS):
            raise ValueError('Post-score retention cannot omit the sealed delivery')
        minimum = {d: phases[d]['minimum_at_live_start'] if d in phases else EMPTY
                   for d in devices}
        running = {d: add(prior.get(d,EMPTY),minimum[d]) for d in devices}
        before = prior
        prior = {d: add(prior.get(d,EMPTY),final.get(d,EMPTY)) for d in devices}
        rows.append({'case_minimum':minimum,'previous_retention':before,'retention_after_case':prior,
                     'minimum_against_current_batch_start':running})
    return rows


def peak(rows):
    devices = set().union(*(r['minimum_against_current_batch_start'] for r in rows))
    return {d: {k: max(max(r['minimum_against_current_batch_start'].get(d,EMPTY)[k],
                           r['retention_after_case'].get(d,EMPTY)[k]) for r in rows)
                for k in FIELDS} for d in sorted(devices)}


def shortfalls(required, available):
    return [{'device': d,'unit':k,'required':r[k],'available':available.get(d,EMPTY)[k],
             'shortfall':r[k]-available.get(d,EMPTY)[k]}
            for d,r in sorted(required.items()) for k in FIELDS if r[k]>available.get(d,EMPTY)[k]]


def system_locations(out, deadline=None):
    # Use the same daemon as the real Live runtime and the same temp selection
    # as the subprocesses using the host default temporary directory.
    from contractedge.graph_repair.harness.common_entry import docker_local
    from contractedge.graph_repair.harness.common_runtime import remaining
    import time

    limit = time.monotonic()+25 if deadline is None else deadline
    docker_local(limit)
    docker_root = subprocess.check_output(['docker','info','--format','{{.DockerRootDir}}'],
                                          text=True,timeout=min(12,remaining(limit))).strip()
    return {k:str(Path(p).resolve(strict=True)) for k,p in
            {'output':out.parent,'scratch':tempfile.gettempdir(),'docker':docker_root}.items()}


def measure(locations):
    paths = {}
    available = {}
    for k,name in locations.items():
        path = Path(name)
        stat = path.stat()
        v = os.statvfs(path)
        device = str(stat.st_dev)
        resources = {'bytes':v.f_frsize*v.f_bavail,'inodes':v.f_favail}
        if device in available:
            available[device] = {unit:min(available[device][unit],resources[unit]) for unit in FIELDS}
        else:
            available[device] = resources
        paths[k] = {'path':name,'device':device}
    return available,paths


def verify_scoring_assets(cases):
    files = {}
    images = {}
    for case in cases:
        impact = case['score_assets']
        if not impact['files'] or not impact['images']:
            raise ValueError('The ordinary batch needs frozen scoring assets')
        for bound, combined in ((impact['files'], files), (impact['images'], images)):
            for key, expected in bound.items():
                if key in combined and combined[key]!=expected:
                    raise ValueError('Conflicting scoring asset bindings')
                combined[key]=expected
    for filename, expected in files.items():
        path=Path(filename)
        if not path.is_absolute() or file_sha(path)!=expected:
            raise ValueError(f'A frozen scoring asset changed: {path.name}')
    actual = subprocess.check_output(['docker','image','inspect',*images],timeout=20)
    if [record['Id'] for record in json.loads(actual)]!=list(images.values()):
        raise ValueError('A fixed scoring image is unavailable or changed')


def scoreable_stop(live, case, closed, writers):
    """Recognize a proved final shell timeout without authorizing any new call.

    The binding and predecessor gates separately enforce the full patch,
    ledger, supervision, replay and score checks, as for normal submission.
    """
    status = closed.get('run_status')
    if status != 'ToolStop':
        return status in ('Submitted', 'BudgetStop')
    if writers.get('dispatch_closed') is not True or writers.get('remaining') != []:
        return False
    result, delivery = read(live/'result.json'), read(live/'delivery.json')
    events = [json.loads(line) for line in (live/'tools.jsonl').read_bytes().splitlines()]
    if not events:
        return False
    last = events[-1]
    profile = Path(case['profile'])
    seconds = read(profile)['tools']['shell_seconds']
    command = last.get('command')
    calls, transports = closed.get('model_calls'), closed.get('transport_entries')
    return bool(
        closed.get('closed') is True and result.get('run_status') == status
        and result.get('detail') == 'Tool timed out and further dispatch was closed'
        and delivery.get('status') in ('SEALED', 'EMPTY_PATCH')
        and delivery.get('selection') == 'CURRENT_AFTER_WRITER_CLOSURE'
        and delivery.get('candidate_tree') and delivery['candidate_tree'] == delivery.get('replay_tree')
        and read(live/'identity.json')['profile_sha256'] == file_sha(profile)
        and all(type(n) is int for n in (calls, transports, seconds))
        and 0 < len(events) <= calls == transports <= 24 and seconds > 0
        and all(type(e.get('sequence')) is int and e['sequence'] == i and 'error' not in e
                for i, e in enumerate(events, 1))
        and not any(e.get('status') == 'TOOL_TIMEOUT' for e in events[:-1])
        and isinstance(command, str) and command.strip() and not command.strip().startswith('ce-')
        and last.get('status') == 'TOOL_TIMEOUT'
        and 0 < last['start_monotonic'] < last['deadline_monotonic'] <= last['end_monotonic']
        <= closed['closed_at_monotonic'] <= writers['confirmed_at_monotonic'] <= delivery['sealed_at_monotonic']
        and last['deadline_monotonic'] - last['start_monotonic'] == seconds
        and all(read(p)['status'] in ('EXECUTION_PASS', 'EXECUTION_FAILED')
                for p in (live/'public-checks').glob('*/observation.json')))


def require_predecessor(case, batch_digest, *, bind_run=False, fusion=False):
    live,score = (Path(case[k]) for k in ('live_out','score_out'))
    try:
        registered=read(live/'batch_preflight.json')
        closed=read(live/'generation_closed.json')
        writers=read(live/'writer_closure.json')
        result=read(live/'result.json')
        delivery=read(live/'delivery.json')
        claim=read(score/'CLAIM.json')
        invocation=read(score/'INVOCATION.json')
        scored=read(score/'RESULT.json')
        raw_score=score/'independent-score/score.json'
        raw=read(raw_score)
        ledger=read(live/'money.json')['calls']
        expected=delivery['patch_sha256']
        contract=case['score_assets'].get('result_contract')
        if contract is not None:
            # Opt-in native result contract: reason_code and adapter digest come from the fixed table
            # and the bound adapter, never from the result. Other routes skip this block.
            view=native_score_result.interpret(raw,contract=contract,case_id=case['id'],patch_sha256=expected,
                                               adapter_sha256=case['score_assets']['adapter_sha256'])
            if view['exit_code']!=scored['exit_code']:
                raise ValueError('native score exit code differs from the recorded result')
            raw={**raw,'reason_code':view['reason_code'],'adapter_sha256':view['adapter_sha256']}
        if bind_run:
            paid=read(live/'paid_claim.json')
            argv=invocation['argv']
            if (registered.get('run_id')!=live.name or paid['run_id']!=live.name
                    or argv[-4:]!=['--patch',str(live/'candidate.patch'),
                                    '--output',str(score/'independent-score')]):
                raise ValueError('predecessor score or claim belongs to a different run')
        if (registered['batch_manifest_sha256']!=batch_digest or registered['case_id']!=case['id']
                or not closed['closed'] or not scoreable_stop(live, case, closed, writers)
                or not writers['dispatch_closed'] or writers['remaining']
                or any(row['status']!='SETTLED' for row in ledger)
                or closed['model_calls']!=len(ledger)
                or (live/'provider_stop.json').exists()
                or delivery['status'] not in {'SEALED','EMPTY_PATCH'}
                or result['delivery']!=delivery or file_sha(live/'candidate.patch')!=expected
                or claim['max_score_invocations']!=1 or invocation['max_calls']!=1
                or invocation['umask']!='022' or scored['scorer_invocations']!=1
                or invocation['preflight_sha256']!=file_sha(score/'preflight.stdout')
                or not expected==invocation['patch_sha256']==scored['patch_sha256']==raw['patch_sha256']
                or raw['case_id']!=case['id'] or raw['status']!=scored['status']
                or raw['adapter_sha256']!=case['score_assets']['adapter_sha256']
                or raw['reason_code']!=scored['reason'] or file_sha(raw_score)!=scored['score_sha256']
                or (scored['status'],scored['reason']) not in SCORE_OUTCOMES):
            raise ValueError('unconfirmed completion or shared infrastructure failure')
        actions = live / 'candidate-checks/actions.jsonl'
        status = FUSION_PUBLIC_OUTCOMES if fusion else {'EXECUTION_PASS','EXECUTION_FAILED'}
        # A registered local observer has no shared launcher. Its frozen slot
        # carries an explicit null even though the profile omits the key.
        route = case.get('shared_public')
        if fusion and route is not None and not isinstance(route, dict):
            raise ValueError('Invalid frozen public route')
        if fusion and route is not None and route.get('kind') == 'published-build':
            status = {'EXECUTION_PASS','EXECUTION_FAILED'}
        if 'bridge_pair' in case:
            require_bridge_public_closure(live, case)
        # Ordinary 5940 keeps explicit ce-public, so it has no automatic checks.
        if fusion and (case['arm'] == 'BASELINE' or 'shared_public' in case):
            for report in (live / 'public-checks').glob('*/observation.json'):
                if read(report)['status'] not in {'EXECUTION_PASS', 'EXECUTION_FAILED'}:
                    raise ValueError('explicit public check infrastructure failure')
        require_post_edit_closure(live, case)
        if fusion and case['arm'] == 'RESEARCH' and not actions.is_file():
            abstention = read(live / 'fusion_m5_abstention.json')
            if abstention.get('status') != 'ABSTAINED' or abstention.get('execution') != 'NOT_RUN':
                raise ValueError('missing registered-check execution or explicit abstention')
        if ('bridge_pair' not in case and not (fusion and not actions.exists()) and
                any(log.get('observation',{}).get('status') not in status
                    for log in map(json.loads,actions.read_text().splitlines()) if log.get('status') != 'UNCHANGED')):
            raise ValueError('public infrastructure failure')
    except (OSError,KeyError,ValueError,TypeError) as err:
        raise ValueError(f'Prior ordinary batch case {case["id"]} did not close cleanly: {err}') from err


def require_post_edit_closure(live, case):
    policy = post_edit_public_pair.policy_for(case)
    if policy in post_edit_public_pair.PRODUCT_POLICIES:
        from contractedge.graph_repair.harness import product_closure
        product_closure.require_published_build_closure(live, case)
    elif policy is not None:
        require_auto_public_closure(live, case)

def require_auto_public_closure(live, case):
    profile = read(live/'identity.json')['profile']
    post_edit_public_pair.verify_profile(profile, case['arm'], marker=case[post_edit_public_pair.MARKER])
    if profile['case']['id'] != case['id']:
        raise ValueError('Public validation profile belongs to a different case')
    abstention = read(live/'fusion_m5_abstention.json')
    selection = live/'fusion_m4_selection.json'
    if (abstention.get('status') != 'ABSTAINED' or abstention.get('execution') != 'NOT_RUN'
            or abstention.get('reason') != 'NO_REGISTERED_PUBLIC_SCENARIO'
            or ((selection.exists() or selection.is_symlink())
                and read(confined(live, selection.name)) != {
                    key: value for key, value in abstention.items() if key != 'execution'})):
        raise ValueError('The post-edit public validation arm did not close its unregistered check')

    # The one-shot observer uses public-checks, separate from registered M4
    # checks. Historical no-op rows cannot stand in for an execution receipt.
    journal = live/'candidate-checks'
    if journal.exists() or journal.is_symlink():
        journal = confined(live, 'candidate-checks', directory=True)
        if {path.name for path in journal.iterdir()} - {'registration.json', 'actions.jsonl'}:
            raise ValueError('Unexpected execution artifacts for an unregistered check')
        actions = journal/'actions.jsonl'
        if actions.exists() or actions.is_symlink():
            last = 0
            for line in confined(journal, actions.name).read_text().splitlines():
                row = json.loads(line)
                if (set(row) != {'action', 'source_sha256', 'status'} or row['status'] != 'UNCHANGED'
                        or type(row['action']) is not int or row['action'] <= last
                        or not re.fullmatch('[0-9a-f]{64}', row['source_sha256'])
                        or row['source_sha256'] != abstention.get('source_sha256')):
                    raise ValueError('Unexpected action evidence for an unregistered check')
                last = row['action']

    for directory in (live/'public-checks').glob('*'):
        report = directory / 'observation.json'
        if read(report)['status'] not in {'EXECUTION_PASS', 'EXECUTION_FAILED'}:
            raise ValueError('Public check did not establish a valid observation')
    if require_automatic_closure(live, profile, case, ''):
        require_automatic_closure(live, profile, case, '-2')
    elif any((live / f'automatic-public-{kind}-2.json').exists() for kind in ('intent', 'complete')):
        raise ValueError('A second automatic public validation requires a closed first run')


def require_automatic_closure(live, profile, case, suffix):
    intent = live / f'automatic-public-intent{suffix}.json'
    complete = live / f'automatic-public-complete{suffix}.json'
    if not any(path.exists() or path.is_symlink() for path in (intent, complete)):
        return False
    if suffix and profile.get(post_edit_public_pair.OPTION) not in post_edit_public_pair.REPEAT_POLICIES:
        raise ValueError('Unexpected second automatic public validation')
    if profile.get(post_edit_public_pair.OPTION) not in post_edit_public_pair.AUTOMATIC_POLICIES:
        raise ValueError('Unexpected automatic public validation on this arm')
    root = read(confined(live, intent.name))
    terminal = read(confined(live, complete.name))
    sequence = root['tool_sequence']
    if type(sequence) is not int or sequence < 1:
        raise ValueError('Invalid automatic public tool sequence')
    prefix = f'public-checks/{sequence}'
    expected = confined(live, f'{prefix}/observation.json')
    started = confined(live, f'{prefix}/launcher/process-started.json')
    observation = read(expected)
    identity = sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
    if (any(terminal.get(k) != v for k, v in root.items()) or root['observation'] != str(expected)
            or root['case_id'] != case['id'] or observation['case_id'] != case['id']
            or root['check_identity'] != identity
            or observation['schema_version'] != 'ce.public_observation.v1'
            or observation['status'] not in post_edit_public.COMPLETE
            or observation['process_status'] != observation['status']
            or observation['source_unchanged_by_public_build'] is not True
            or observation['hidden_semantic_evaluation'] != 'NOT_RUN'
            or observation['snapshot_id'] != root['snapshot_id']
            or observation['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
            or observation['launcher']['timed_out'] is not False
            or type(observation['launcher']['returncode']) is not int
            or (observation['status'] == 'EXECUTION_PASS' and observation['launcher']['returncode'] != 0)
            or terminal['observation_sha256'] != file_sha(expected)
            or terminal['start_sha256'] != file_sha(started)):
        raise ValueError('Automatic public validation lacks a closed, bound observation')
    return True


def require_bridge_public_closure(live, case):
    selected = read(live / 'fusion_m4_selection.json')
    identity = read(live / 'identity.json')['public_bridge_pair']
    policy = case.get('bridge_basis_policy')
    expected = {**bridge_checks.pair_identity(policy), 'arm': case['arm'],
                'enabled': case['bridge_pair'] is not None}
    if identity != expected:
        raise ValueError('Live public bridge identity differs from the frozen arm')
    for path in (live / 'public-checks').glob('*/observation.json'):
        if read(path)['status'] not in {'EXECUTION_PASS', 'EXECUTION_FAILED'}:
            raise ValueError('Explicit public bridge infrastructure failure')
    actions = live / 'candidate-checks/actions.jsonl'
    if selected['status'] == 'ABSTAINED':
        if actions.exists() or read(live/'fusion_m5_abstention.json')['execution'] != 'NOT_RUN':
            raise ValueError('Unexpected public bridge observation on an abstained arm')
        return
    if not expected['enabled'] or selected['status'] != 'REGISTERED_PUBLIC_CHECK':
        raise ValueError('Unexpected public bridge selection')
    rows = [json.loads(line) for line in actions.read_text().splitlines()]
    if (not rows or rows[0]['action'] != 0 or rows[0]['status'] != 'EXECUTED'
            or any(row['status'] != 'UNCHANGED' and
                   (not row.get('closure_confirmed') or row['observation']['status'] not in
                    FUSION_PUBLIC_OUTCOMES) for row in rows)):
        raise ValueError('Public bridge infrastructure, identity or observation closure failure')


def validate_bridge_pair(cases, identity):
    fields = ('id', 'case_binding', 'shared_public', 'score_binding', 'score_assets')
    policy = bridge_checks.pair_policy(identity)
    if (len(cases) != 2
            or {row['arm'] for row in cases} != bridge_checks.ARMS
            or any(cases[0][k] != cases[1][k] for k in fields)
            or cases[0]['id'] != bridge_checks.CASE or cases[0]['shared_public']['kind'] != 'published-bridge'
            or any(row.get('bridge_basis_policy') != policy
                   or row['bridge_pair'] != bridge_checks.arm_identity(row['arm'], policy) for row in cases)):
        raise ValueError('The public bridge arms, registrations or common identities differ')
    return policy


def require_terminal(case, batch_digest, *, batch, slot, round_unit=None, round_digest=None,
                     unit_digest=None, qualification=False, bind_run=False, fusion=False):
    """Use the ordinary gate or revalidate a separate frozen isolation receipt."""
    from contractedge.graph_repair.harness import delivery_isolation

    path = delivery_isolation.receipt_path(batch, slot)
    if path.exists() or path.is_symlink():
        if (not round_unit or round_unit.get('delivery_policy') != delivery_isolation.POLICY
                or not round_digest or not unit_digest):
            raise ValueError('Local failure receipt is outside the ordered isolation contract')
        return delivery_isolation.verify(batch,slot,case,round_digest=round_digest,
                                        unit_digest=unit_digest,qualification=qualification)
    require_predecessor(case,batch_digest,bind_run=bind_run,fusion=fusion)
    return None


def check(profile, profile_path, out, *, round_digest=None, unit_digest=None, qualification=False):
    fusion = 'fusion_pair' in profile
    cfg = profile['fusion_pair'] if fusion else profile['ordinary_batch']
    if (not fusion and set(cfg)!={'manifest','sha256'}) or not re.fullmatch('[0-9a-f]{64}',cfg['sha256']):
        raise ValueError('The ordinary batch needs an exact manifest binding')
    path = confined(profile_path.resolve(strict=True).parent,cfg['manifest'])
    if file_sha(path)!=cfg['sha256']:
        raise ValueError('The ordinary batch resource manifest changed')
    manifest = read(path)
    if manifest.get('scratch_root') != profile.get('scratch_root'):
        raise ValueError('Batch scratch binding differs from its profile')
    schema=manifest['schema']
    schemas = ({FUSION_PAIR_SCHEMA, FUSION_SERIAL_SCHEMA, BASELINE_SERIAL_SCHEMA,
                RESEARCH_SERIAL_SCHEMA, BRIDGE_PAIR_SCHEMA, post_edit_public_pair.SCHEMA}
               if fusion else {SCHEMA, PAIR_SCHEMA})
    if schema not in schemas or manifest['dataset_main']!=profile['case']['dataset_main']:
        raise ValueError('The batch data identity differs from the paid profile')
    serial_fusion = schema == FUSION_SERIAL_SCHEMA
    baseline_serial = schema == BASELINE_SERIAL_SCHEMA
    research_serial = schema == RESEARCH_SERIAL_SCHEMA
    bridge_pair = schema == BRIDGE_PAIR_SCHEMA
    auto_pair = schema == post_edit_public_pair.SCHEMA
    auto_policy = post_edit_public_pair.policy_for(profile)
    research_auto = auto_policy == post_edit_public_pair.RESEARCH_OPT_IN
    if (research_auto and not (serial_fusion or research_serial)) or (not research_auto and auto_pair != (auto_policy is not None)):
        raise ValueError('The post-edit public validation profile and manifest must use the same comparison')
    pair = fusion or schema == PAIR_SCHEMA
    cases=manifest['cases']
    case_ids={x['id'] for x in cases}
    basis_policy = pair_policy = None
    if bridge_pair:
        basis_policy = validate_bridge_pair(cases, manifest.get('public_bridge'))
    elif auto_pair:
        pair_policy = post_edit_public_pair.verify_slots(cases)
    elif research_serial:
        if (not 1 <= len(cases) == len(case_ids) <= 2 or not profile.get('round_unit')
                or not profile.get('research_fusion') or qualification):
            raise ValueError('A research batch needs one or two distinct cases in a frozen round')
    elif baseline_serial:
        if not 1 <= len(cases) == len(case_ids) <= 2 or not profile.get('round_unit'):
            raise ValueError('A baseline batch needs one or two distinct cases in a frozen round')
    elif serial_fusion:
        if len(cases) not in (2, 4) or len(case_ids)*2 != len(cases):
            raise ValueError('A fused batch must have one or two complete pairs')
        for first, second in zip(cases[::2], cases[1::2]):
            if (first['id'] != second['id'] or {first['arm'], second['arm']} != {'BASELINE', 'RESEARCH'}
                    or first.get('shared_public') != second.get('shared_public')
                    or first.get('case_binding') != second.get('case_binding')):
                raise ValueError('Each fused case pair requires adjacent arms with the same public identity')
    elif pair:
        if len(cases)!=2 or case_ids!={profile['case']['id']}:
            raise ValueError('A same-case pair needs exactly two slots for the same public case')
    elif not cases or len(case_ids)!=len(cases):
        raise ValueError('A batch needs a unique ordered case list')
    outputs=[Path(x[k]) for x in cases for k in ('live_out','score_out')]
    if len(set(outputs))!=len(outputs) or any(p.parent!=path.parent or p!=p.resolve() for p in outputs):
        raise ValueError('Each batch destination must be unique and within the private batch root')
    position=next((i for i,x in enumerate(cases)
                   if x['id']==profile['case']['id'] and Path(x['live_out'])==out),None)
    if position is None:
        raise ValueError('The batch authorization applies to a different case or output')
    allowed_arms = (bridge_checks.ARMS if bridge_pair or auto_pair else
                    {'BASELINE'} if baseline_serial else
                    {'RESEARCH'} if research_serial else {'BASELINE', 'RESEARCH'})
    if fusion and ({slot.get('arm') for slot in cases} != allowed_arms
                   or cases[position].get('arm') != cfg['arm']):
        raise ValueError('Fusion pair profile and slot arm do not match')
    if bridge_pair:
        slot = cases[position]
        bridge_checks.verify_profile(profile, slot['arm'], basis_policy)
        if (Path(slot['profile']) != profile_path.resolve()
                or slot['bridge_pair'] != bridge_checks.arm_identity(cfg['arm'], basis_policy)
                or profile['research']['m1']['sha256'] != bridge_checks.pair_identity()['packet_sha256']):
            raise ValueError('The public bridge profile does not belong to this frozen slot')
    slot = cases[position]
    if (post_edit_public_pair.policy_for(slot) != auto_policy
            or slot.get(post_edit_public_pair.MARKER) != profile.get(post_edit_public_pair.MARKER)):
        raise ValueError('The slot and profile disagree on automatic public validation')
    if research_serial and (Path(slot['profile']) != profile_path.resolve()
                            or slot['case_binding'] != profile['case']):
        raise ValueError('The research-only slot does not bind the supplied profile')
    if auto_pair or research_auto:
        post_edit_public_pair.verify_profile(profile, slot['arm'], marker=pair_policy if auto_pair else auto_policy)
        if Path(slot['profile']) != profile_path.resolve() or not profile.get('round_unit'):
            raise ValueError('The post-edit public validation profile does not belong to the frozen round slot')
    if fusion and (bridge_pair or auto_pair or serial_fusion or research_serial or 'shared_public' in profile):
        slot = cases[position]
        if (slot.get('shared_public') != profile.get('shared_public') or not slot.get('case_binding')
                or any(profile['case'].get(key) != value for key, value in slot['case_binding'].items())):
            raise ValueError('The frozen shared contract or case identity differs from the profile')
    if profile.get('action_budget_diagnostic') == PUBLISHED_BUILD_M2_PAIR:
        if (not pair or {x.get('m2') for x in cases} != {True, False}
                or cases[position].get('m2') is not ('m2' in profile)):
            raise ValueError('The M2 comparison profile does not match its pair slot')
    if any(Path(x[k]).exists() for x in cases[position:] for k in ('live_out','score_out')):
        raise ValueError('A current or later batch slot has already been claimed')
    for before in cases[:position]:
        require_terminal(before,cfg['sha256'],batch=path.parent,slot=f"{before['id']}.{before.get('arm','')}",
                         round_unit=profile.get('round_unit'),round_digest=round_digest,unit_digest=unit_digest,
                         qualification=qualification,bind_run=pair,fusion=fusion)
    all_rows=serial_plan([c['phases'] for c in cases])
    remaining=serial_plan([c['phases'] for c in cases[position:]])
    locations=system_locations(out)
    available,topology=measure(locations)
    if topology!=manifest['topology'] or set(peak(all_rows))!=set(available):
        raise ValueError('The current output, scratch or Docker filesystems differ from the frozen batch')
    required=peak(remaining)
    deficits=shortfalls(required,available)
    if 'scratch_root' in manifest:
        from contractedge.execution import frozen_scratch
        for dev,floor in required.items():
            frozen_scratch.backing_store(dev,floor['bytes'])
    verify_scoring_assets(cases[position:])
    return {'status':'RESOURCE_REFUSED' if deficits else 'PASS','case_id':cases[position]['id'],
            'sequence':position+1,'batch_manifest_sha256':cfg['sha256'],
            'topology':topology,'available':available,'required_for_suffix':required,
            'required_for_current_case':remaining[0]['case_minimum'],
            'required_for_entire_batch_on_day_one':peak(all_rows),
            'planned_prefix_retention':all_rows[position]['previous_retention'],
            **({'public_bridge_basis_policy':basis_policy} if basis_policy is not None else {}),
            'shortfalls':deficits, **({'run_id':out.name} if pair else {})}
