"""Adapters for the selected M1, literal-C, public C2 and feedback reducer."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

from contractedge.dataset.benchmark import confined, file_sha
from contractedge.execution.literal import LiteralTarget, PlanRejected, apply_literal_edits, safe_target
from contractedge.experiments import m1, m3_literal_protocol
from contractedge.graph_repair import behavior, behavior_feedback
from contractedge.graph_repair.harness.common_checks import CandidateChecks, checked_asset, source_tree_sha
from contractedge.graph_repair.harness import bridge_checks, post_edit_public_pair, public_basis_binding
from contractedge.graph_repair.harness.live_score_resources import plan
from contractedge.graph_repair.state import append_jsonl, write_json
from contractedge.source.snapshot import compute_snapshot

EDIT = 'ce-edit'


def edit(source, policy, raw, finish_reason=None):
    verdict = m3_literal_protocol.classify(raw, finish_reason)
    if verdict['status'] != 'DELIVERY_LITERAL_EDITS':
        return verdict
    snapshot = compute_snapshot(source)
    body = json.loads(raw)
    targets = {}
    try:
        for item in body['edits']:
            name, rel, operation = (item[k] for k in ('change_id', 'path', 'operation'))
            target = LiteralTarget(name, rel, operation, snapshot.file_digests.get(rel))
            if name in targets and targets[name] != target:
                raise PlanRejected('A change ID must identify exactly one path and operation')
            targets[name] = target
        applied = apply_literal_edits(source, policy, body, snapshot_id=snapshot.snapshot_id,
                                      targets=tuple(targets.values()))
    except (PlanRejected, UnicodeError) as exc:
        return {'status': 'DELIVERY_LITERAL_REJECTED', 'errors': [{'problem': str(exc)}],
                'edits_applied': False, 'before_snapshot': snapshot.snapshot_id}
    return {**verdict, 'edits_applied': True, 'changed_paths': list(applied['changed']),
            'before_snapshot': snapshot.snapshot_id, 'candidate_snapshot': applied['snapshot'].snapshot_id}


def public_packet(path, digest, source, requirement, requirement_file):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('M1 packet differs from the registered identity')
    packet = json.loads(raw)
    docs = packet['documents']
    if not docs or len({item['id'] for item in docs}) != len(docs):
        raise ValueError('M1 packet must identify unique public documents')
    official = [item for item in docs if item['source_kind'] == 'public_requirement']
    if (len(official) != 1 or official[0]['id'] != 'task' or official[0]['first_line'] != 1
            or official[0]['path'] != requirement_file or official[0]['text'].strip() != requirement.strip()):
        raise ValueError('M1 packet task differs from the verified public task')
    for doc in docs:
        if doc is official[0]:
            continue
        if doc['source_kind'] != 'broken_source':
            raise ValueError('M1 packet contains a non-public source role')
        text = doc['text']
        start = doc['first_line'] - 1
        lines = safe_target(source, doc['path']).read_text().splitlines(keepends=True)
        if start < 0 or not text or ''.join(lines[start:start+len(text.splitlines())]) != text:
            raise ValueError('M1 source excerpt differs from the prepared Broken')
    return packet, raw


def m1_handoff(model, base, ref, source, requirement, requirement_file, out):
    path = confined(base, ref['file'])
    packet, raw = public_packet(path, ref['sha256'], source, requirement, requirement_file)
    config = {'schema': m1.CONFIG_SCHEMA, 'm1': 'evidence-roles', **m1.MODEL_PROFILE}
    response = model.query_stage(m1.request_for(packet, config), config['context_tokens'])
    mechanical, handoff = m1.process(raw, ref['sha256'], response.content, response.metadata.get('finish_reason'),
                                    verified_coordinates=True)
    write_json(out / 'm1_handoff.json', {'packet_sha256': ref['sha256'], 'call_sequence': model.n_calls,
               'content': response.content, 'mechanical': mechanical, 'handoff': handoff,
               'citation_projection': m1.LIVE_CITATION_PROJECTION})
    return handoff, mechanical


def registered_basis(check, handoff):
    return any(source['document'] == 'task' and row['type'] == 'change'
               and any(basis['document'] == 'task' and source['quote'] == basis['quote'] for basis in check['basis'])
               for row in handoff['clear_requirements'] for source in row['sources'])


def execution_status(check_status, row):
    if row is not None and row['state'] in ('PASS', 'FAIL'):
        return 'PASS' if row['state'] == 'PASS' else 'SEMANTIC_FAIL'
    if check_status == 'CHECK_BUILD_FAILED':
        return 'BUILD_FAIL'
    if check_status in ('BUILD_TIMEOUT', 'CHECK_TIMEOUT'):
        return 'TIMEOUT'
    if check_status.startswith('INFRA') or check_status == 'CHECK_RUNTIME_ERROR':
        return 'INFRA_ERROR'
    return 'UNCLASSIFIED'


class Feedback:
    """Bind each registered public assertion to a separate versioned obligation."""

    def __init__(self, out, name, baseline, check):
        self.out, self.baseline = out, baseline
        self.state = behavior.empty()
        self.previous = baseline
        for index, assertion in enumerate(check['checks']):
            obligation = f'{name}:{index}'
            version = m1.sha(json.dumps([check['basis'], check['condition'], check['kind'], assertion],
                                        sort_keys=True, ensure_ascii=False).encode())
            self.state['obligations'][obligation] = {
                'id': obligation, 'grounding': 'GROUNDED', 'version': version,
                'kind': check['kind'], 'condition': check['condition'],
                'expected': json.dumps(assertion, ensure_ascii=False), 'outcomes': {},
                'check_ids': [obligation],
            }
            self.state['checks'][obligation] = {'id': obligation, 'scenario': name,
                                                'baseline_result': None, 'public_label': name}

    def observe(self, source, result):
        if source != result['source_sha256']:
            return {'status': 'STALE_EVIDENCE', 'source_sha256': source,
                    'discarded_source_sha256': result['source_sha256'],
                    'coverage': behavior_feedback.summary(self.state, source)}
        rows = {row['index']: row for row in result.get('assertion_observations', [])}
        stale = behavior_feedback.stale(self.state, self.previous, source)
        changes, actions = [], []
        for index, (oid, ob) in enumerate(self.state['obligations'].items()):
            state = execution_status(result['status'], rows.get(index))
            row = rows.get(index)
            entry = {'id': m1.sha(json.dumps([source, oid, row, state], sort_keys=True).encode()),
                     'identity': {'tree_before': source, 'tree_after': source},
                     'check_id': oid, 'obligation_versions': {oid: ob['version']},
                     'scenario': self.state['checks'][oid]['scenario'], 'result': state,
                     'detail': result['status'], 'excerpt': json.dumps(row, ensure_ascii=False) if row else '',
                     'failing': [oid] if state == 'SEMANTIC_FAIL' else []}
            self.state['evidence'].append(entry)
            projected = behavior_feedback.reduce(self.state, entry, source, self.baseline)
            changes.extend(projected['changes'])
            actions.extend(projected['next_actions'])
        self.previous = source
        record = {'status': result['status'], 'source_sha256': source, 'stale_from_previous': stale,
                  'coverage': behavior_feedback.summary(self.state, source),
                  'changes': changes, 'next_actions': actions}
        append_jsonl(self.out / 'fusion_m6.jsonl', record)
        write_json(self.out / 'fusion_m6_state.json', self.state)
        return record


class FusedChecks:
    """Select only a registered, public-source check. Abstention has an output."""

    def __init__(self, profile, research, handoff, source, modules, helm, out, *, published_build=None,
                 bridge_check=None, public_runner=None, workspace=None, tools_sha=None, observation_limit=None,
                 mechanical=None, product_selected=False):
        self.source = source
        self.initial_source = self.previous_source = source_tree_sha(source)
        self.handoff = handoff
        self.out = out
        self.runner = None
        self.feedback = None
        self.baseline_feedback = None
        self.published_build = published_build
        spec = research['m4']
        self.selection = {'status': 'ABSTAINED', 'source_sha256': self.initial_source,
                          'reason': 'NO_REGISTERED_PUBLIC_SCENARIO'}
        if getattr(published_build, 'fields', None):
            from contractedge.execution import field_observation
            self.selection.update(status='REGISTERED_PUBLIC_CHECK', check_id=field_observation.VERSION,
                                  check_sha256=published_build.fields.digest, reason='VERIFIED_PUBLIC_M1_CITATION')
        if product_selected:
            from contractedge.execution import kubebuilder_product
            self.selection.update(status='REGISTERED_PUBLIC_CHECK', check_id=kubebuilder_product.VERSION,
                                  reason='VERIFIED_PUBLIC_M1_CITATIONS')
        if spec['kind'] in {'offline-krusty', bridge_checks.KIND}:
            check = checked_asset(profile.parent, spec) if spec['kind'] == 'offline-krusty' else bridge_check
            if check is None:
                raise ValueError('The bridge check needs a verified public registration')
            self.selection['reason'] = 'NO_MECHANICALLY_ACCEPTED_PUBLIC_TASK_BINDING'
            eligible = False
            if check['kind'] == 'target':
                binding = spec.get('basis_binding')
                if binding is None:
                    eligible = registered_basis(check, handoff)
                else:
                    receipt = public_basis_binding.bind(
                        profile.parent, binding, research['m1'], check, spec['sha256'],
                        self.initial_source, handoff, mechanical)
                    write_json(out / 'fusion_m4_basis_binding.json', receipt)
                    eligible = receipt['status'] == 'BOUND'
            if eligible:
                if spec['kind'] == bridge_checks.KIND:
                    self.runner = bridge_checks.BridgeChecks(
                        source=source, out=out, handoff=handoff, runner=public_runner, workspace=workspace,
                        check=check, digest=spec['sha256'], tools_sha=tools_sha, limit=observation_limit)
                else:
                    self.runner = CandidateChecks(profile, research, source=source, modules=modules, helm=helm,
                                                  out=out, handoff=handoff)
                self.feedback = Feedback(out, spec['id'], self.initial_source, self.runner.check)
                self.selection = {'status': 'REGISTERED_PUBLIC_CHECK', 'source_sha256': self.initial_source,
                                  'check_id': spec['id'], 'check_sha256': spec['sha256'],
                                  'origin': 'PREGENERATED_REGISTERED_PUBLIC_CHECK_NO_GENERATION_CALL'}
        write_json(out / 'fusion_m4_selection.json', self.selection)

    def calibrate(self, deadline):
        if self.runner is None:
            write_json(self.out / 'fusion_m5_abstention.json', {**self.selection, 'execution': 'NOT_RUN'})
            if self.selection['status'] == 'ABSTAINED':
                write_json(self.out / 'fusion_m6_abstention.json', self.abstention())
            return True
        self.runner.previous_source = None  # Execute the verified Broken exactly once for calibration.
        note, closed = self.observe(0, deadline)
        self.baseline_feedback = json.loads(note)
        return closed

    def abstention(self):
        return {'status': 'ABSTAINED', 'source_sha256': self.previous_source, 'reason': self.selection['reason'],
                'm5_execution': 'NOT_RUN', 'm6_coverage': 'UNKNOWN'}

    def task(self, requirement, *, disclose_check=True):
        if self.runner is not None:
            task = self.runner.task(requirement, disclose_check=disclose_check)
            if self.baseline_feedback is not None:
                task += '\n\nPublic baseline calibration (valid for this source only):\n'
                task += json.dumps(self.baseline_feedback, ensure_ascii=False)
            return task
        selection = self.abstention()
        registered = getattr(self, 'selection', {})
        if registered.get('status') == 'REGISTERED_PUBLIC_CHECK':
            selection = {**registered, 'm5_execution': 'ON_CANDIDATE_CHANGE', 'm6_coverage': 'NOT_RUN'}
        return (requirement + '\n\nMechanically verified B-prime (pending means uncertainty):\n'
                + json.dumps(self.handoff, ensure_ascii=False)
                + '\n\nPublic check selection and coverage:\n' + json.dumps(selection, ensure_ascii=False))

    def observe(self, sequence, deadline):
        source = source_tree_sha(self.source)
        if self.runner is None:
            previous = self.previous_source
            changed = source != previous
            if self.published_build is not None:
                note, closed = self.published_build.observe(sequence, deadline)
                self.previous_source = self.published_build.previous_source
                if note is None:
                    return None, closed
                build = json.loads(note)
                if build['source_sha256'] != source or self.previous_source != source:
                    raise ValueError('Published build feedback belongs to a stale candidate')
                m4 = self.abstention() if self.selection['status'] == 'ABSTAINED' else self.selection
                product = build.get('public_fields', build.get('product_check', {}))
                coverage = product.get('status', 'UNKNOWN')
                event = {'source_sha256': source, 'public_build': build, 'm4': m4,
                         'm6_coverage': coverage,
                         'stale_from_previous': previous if changed else None}
                append_jsonl(self.out / 'fusion_m6.jsonl', event)
                return json.dumps(event, ensure_ascii=False), closed
            self.previous_source = source
            if changed:
                event = self.abstention()
                append_jsonl(self.out / 'fusion_m6.jsonl', event)
                return json.dumps(event, ensure_ascii=False), True
            return None, True
        note, closed = self.runner.observe(sequence, deadline)
        self.previous_source = self.runner.previous_source
        if note is None:
            return None, closed
        detail = json.loads(note)
        detail['reducer'] = self.feedback.observe(source, detail['result'])
        return json.dumps(detail, ensure_ascii=False), closed


def resource_check(out, spec, *, docker_root):
    """Use the existing planner and re-measure frozen role paths by device."""
    from contractedge.execution import frozen_scratch
    scratch = frozen_scratch.validate(spec['scratch_root']) if 'scratch_root' in spec else Path('/tmp').resolve(strict=True)
    paths = {'run': out.parent.resolve(strict=True), 'tmp': scratch,
             'docker': Path(docker_root).resolve(strict=True),
             'score': Path(spec['score_root']).resolve(strict=True)}
    expected = {key: str(path.stat().st_dev) for key, path in paths.items()}
    if expected != spec['devices_by_role']:
        raise ValueError('Research resource device map changed')
    phases = {name: spec[name] for name in ('live_required_free', 'sealed_retained',
                                            'score_required_free', 'score_start_margin')}
    covered = set().union(*(phase.keys() for phase in phases.values()))
    if covered != set(expected.values()):
        raise ValueError('Research plan must cover every registered device')
    required = plan(**phases)
    live_device = expected['run']
    if required[live_device]['live_phase_minimum']['bytes'] < 2 * 1024**3:
        raise ValueError('Research plan weakens the existing build floor')
    if expected['score'] not in phases['score_required_free']:
        raise ValueError('Research plan lacks its scoring phase floor')
    actual = {}
    predecessor = spec['prior_group_retained']
    if predecessor.keys() - required.keys():
        raise ValueError('Unbound preceding group device')
    for role, device in expected.items():
        info = os.statvfs(paths[role])
        available = {'bytes': info.f_bavail * info.f_frsize, 'inodes': info.f_favail}
        need = required[device]['minimum_at_live_start']
        prior = predecessor.get(device, {'bytes':0, 'inodes':0})
        if set(prior) != set(need) or any(type(value) is not int or value < 0 for value in prior.values()):
            raise ValueError('Invalid preceding group retained usage')
        # Retained future bytes reduce startup headroom. Already present bytes
        # are accounted for by statvfs and must not appear in this input.
        actual[device] = {'available': available, 'required': {k: need[k]+prior[k] for k in need}}
    result = {'devices_by_role': expected, 'by_device': actual, 'plan': required}
    if any(row['available'][k] < row['required'][k] for row in actual.values() for k in row['required']):
        raise frozen_scratch.InsufficientCapacity('Research resource floor refused: ' + json.dumps(result, sort_keys=True))
    return result


def observed_docker_root(deadline_seconds):
    return subprocess.check_output(['docker', 'info', '--format', '{{.DockerRootDir}}'],
                                   text=True, timeout=min(10, deadline_seconds)).strip()


def validate_profile(profile):
    import re
    from contractedge.graph_repair.harness.common_paid import MODEL, RESEARCH_CAPACITY

    fusion = profile['research_fusion']
    if set(fusion) != {'kind', 'resources', 'implementation_sha256'} or fusion['kind'] != 'literal-c-c2-reducer-v1':
        raise ValueError('Unregistered research fusion profile')
    paired = 'fusion_pair' in profile
    local_bridge_qualification = (profile['pricing']['usage_kind'] == 'SYNTHETIC_LOCAL'
                                  and profile['case']['id'] == bridge_checks.CASE
                                  and profile.get('shared_public', {}).get('kind') == 'published-bridge'
                                  and profile['budget']['calls'] == 24)
    calls = post_edit_public_pair.paired_call_limit(profile) if paired or local_bridge_qualification else 12
    cap = '7.20' if paired or local_bridge_qualification else '3.60'
    from contractedge.graph_repair.harness import rerun_standard
    if rerun_standard.enabled(profile):
        # The shared rerun standard replaces the December 24-call limits for
        # both arms; the method checks below are unchanged.
        rerun_standard.validate(profile)
        if not paired or profile['fusion_pair']['arm'] != 'RESEARCH':
            raise ValueError('The rerun standard admits research fusion only in an ordered RESEARCH slot')
        limits_differ = False
    else:
        limits_differ = (profile['model'] != MODEL or profile['request_capacity'] != RESEARCH_CAPACITY
                         or profile['budget'] != {'calls': calls, 'tokens': 1600000, 'wall_seconds': 3600,
                                                  'finalization_seconds': 180}
                         or profile['pricing']['limit_cny'] != cap)
    if (limits_differ or not profile.get('m2', {}).get('m2_retrieval')
            or not profile.get('initial_retrieval') or not profile.get('m2_prefer')
            or {'ordinary_batch', 'action_budget_diagnostic', 'm2_usage_task', 'supplied_source'} & profile.keys()):
        raise ValueError('Research fusion must use its single shared registered budget and method')
    research = profile['research']
    if (set(research) != {'m1', 'm4', 'editing'} or research['editing'] != 'literal-c'
            or set(research['m1']) != {'kind', 'file', 'sha256'} or research['m1']['kind'] != 'live-b-prime'):
        raise ValueError('Research fusion requires live B-prime and strict literal-C')
    if research['m4']['kind'] not in ('offline-krusty', 'unregistered', bridge_checks.KIND) or (
            research['m4']['kind'] == 'unregistered' and set(research['m4']) != {'kind'}):
        raise ValueError('Research fusion requires a registered public check or explicit abstention')
    expected_m4 = {'kind', 'id', 'file', 'sha256'}
    if 'basis_binding' in research['m4']:
        binding = research['m4']['basis_binding']
        formal_treatment = paired and profile['fusion_pair']['arm'] == 'TREATMENT' and (
            profile['pricing']['usage_kind'] == 'PROVIDER_REPORTED')
        if (not (local_bridge_qualification or formal_treatment) or research['m4']['kind'] != bridge_checks.KIND
                or not isinstance(binding, dict) or set(binding) != {'policy', 'file', 'sha256'}
                or binding['policy'] != public_basis_binding.POLICY
                or not isinstance(binding['file'], str) or not binding['file']
                or not isinstance(binding['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', binding['sha256'])):
            raise ValueError('Public basis binding requires a versioned bridge qualification or frozen treatment')
        expected_m4.add('basis_binding')
    if research['m4']['kind'] == bridge_checks.KIND and (
            set(research['m4']) != expected_m4
            or not re.fullmatch(r'[a-f0-9]{64}', research['m4']['sha256'])
            or (profile['pricing']['usage_kind'] != 'SYNTHETIC_LOCAL'
                and profile.get('fusion_pair', {}).get('arm') != 'TREATMENT')):
        raise ValueError('A versioned bridge check requires its pinned qualification or treatment profile')
    if (set(fusion['resources']) != {'file', 'sha256'}
            or any(not re.fullmatch('[a-f0-9]{64}', digest) for digest in (
                fusion['resources']['sha256'], fusion['implementation_sha256'],
                research['m1']['sha256'], profile['case']['public_manifest_sha256']))
            or not re.fullmatch('[a-f0-9]{40}', profile['case']['dataset_main'])):
        raise ValueError('Unbound research source or resource identities')


def prompt_settings(settings, policy, *, active):
    from contractedge.graph_repair import m2
    from contractedge.graph_repair.prompts.build import (
        END, LIVE_SUBMIT_COMMAND, PUBLISHED_BUILD_WORKFLOW, published_build_config,
    )

    settings = published_build_config(settings)
    prompt = settings['instance_template'].replace('Any example or file-writing action is subject to the case edit policy.',
                                                     'The candidate mount is read-only to Bash.')
    workflow = (
        '## Recommended Workflow\n\n'
        '1. Use the public task, verified B-prime information and current candidate evidence.\n'
        '2. Use Bash to inspect and ce-m2 for suitable evidence. Apply edits only with ce-edit, within the public policy.\n'
        '3. Use the controller’s registered public result and its candidate identity. If it abstains or a check was not run, '
        'treat the corresponding behavior as unverified. Use the structured feedback when planning the next action.\n'
        f'4. When finished, issue only the command {LIVE_SUBMIT_COMMAND} in its own Bash fence. '
        'This ends the task and you cannot continue working after it.\n\n'
    )
    prompt = prompt.replace(PUBLISHED_BUILD_WORKFLOW, workflow, 1)
    # The workflow normalization above replaces all content before Important
    # Rules, including any M2 notes added by the native prompt builder.
    retrieval = m2.live_prompt_section(active)
    if retrieval:
        retrieval = (retrieval + m2.REPAIR_PREFERENCE).replace(
            'Use ordinary Bash for other investigation and editing.',
            'Use ordinary Bash for other investigation and ce-edit for editing.',
        ).replace(
            'not cover the needed operation, and for editing and permitted execution.',
            'not cover the needed investigation or permitted execution. Use ce-edit for editing.',
        )
    initial = m2.INITIAL_RETRIEVAL.replace('a normal single Bash edit action', 'a single ce-edit action')
    edit_note = (
        '## Literal source editing\n\n'
        'Inside your single Bash fence, write ce-edit followed by one space and the JSON edits object. '
        'This is a controller action. Do not invoke it with other Shell commands or wrap the JSON in Shell quotes.\n'
        + m3_literal_protocol.output_instruction()
        + 'Allowed literal edit paths: ' + json.dumps(policy['allowed_paths'], ensure_ascii=False) + '\n'
        + 'Forbidden edit paths: ' + json.dumps(policy['forbidden_paths'], ensure_ascii=False) + '\n'
        + 'Use one change_id per path and operation, with a unique current '
        'literal anchor for MODIFY. CREATE needs an empty old_text and the complete new file. '
        'A rejected transaction leaves the candidate unchanged. A changed candidate receives its own public feedback.\n\n'
    )
    notes = '{% raw %}' + retrieval + initial + edit_note + '{% endraw %}'
    settings['instance_template'] = prompt.replace(END, notes + END, 1)
    return settings
