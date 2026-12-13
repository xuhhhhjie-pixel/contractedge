"""Public observation rules. Never infer a behavior verdict from a process exit."""
from dataclasses import dataclass
from hashlib import sha256
import json

from contractedge.experiments import m1
from contractedge.graph_repair.harness import rendered_checks
from contractedge.graph_repair.state import append_jsonl, write_json

FIELD = 'research_public_feedback'
VERSION = 'public-feedback-v1'
EXTENDED = 'public-feedback-v2'
VERSIONS = (VERSION, EXTENDED)
SCENARIO = 'production-manifest-matrix'
LIMIT = 1024 * 1024


@dataclass(frozen=True)
class Rule:
    manifest: str  # Binds the public requirement, Broken, environment and all bridge inputs.
    anchors: tuple
    operation: str
    modes: tuple
    focus: str
    scenario: str = SCENARIO
    seconds: int = 300


RULES = {
    'R3-KUBESPAWNER-451': Rule(
        '3ba167779b9b59f1e16827b815efc207186cdacb9fd5f42ea50df9cf343009a9',
        ('image_pull_secrets', 'imagePullSecrets'), 'references', ('list', 'legacy', 'omitted'),
        'Pod spec.imagePullSecrets for a list, a legacy string and an omitted setting'),
    'R3-KUBESPAWNER-654': Rule(
        '831a711c1b467d88f9ab8ff612758b89645eeffeed232dd071ac2bfb198b872a',
        ('component_label', 'Service should select', 'Service selector'), 'selector', ('custom', 'default'),
        'a nonempty Service selector matching the Pod labels under custom and default components'),
    'R3-PREFECT-7244': Rule(
        '7559e9d03916e94f2b448fc5db3264d27ad98a87fdded59943409f1e192daeca',
        ('metadata.namespace', 'namespace or image', 'Job manifest'), 'inheritance',
        ('inherited', 'explicit', 'default'),
        'Job namespace and first image with inherited YAML, explicit overrides and usable defaults'),
}


EXTENDED_RULES = {
    **RULES,
    'R3-YTT-550': Rule(
        '919bddf48d5b31c3f0a7f7d4f048162c1360021518a6034c4af158604a99ef8f',
        ('merge keys', 'v1beta1', 'duplicate-key'), 'release', ('control', 'trigger'),
        'the rendered release inventory, explicit CRD storage flags and a plain control', seconds=600),
    'R3-YTT-1000': Rule(
        '7b32b37024515447700d13926c5a30120d52d046b5c1db03296b32309f9ca0c5',
        ('byte-order mark', 'UTF-8'), 'bom', ('control', 'trigger'),
        'the same ConfigMap identity and data with and without a byte-order mark', seconds=600),
    'R3-CDK8S-327': Rule(
        'b6cbe7e4b4315ff1a8ec4401e2429027bfbf42843a898969e715ab3a25f4f125',
        ('annotation', 'string value'), 'annotation', ('nontrigger', 'trigger'),
        'annotation string values after YAML decoding',
        'full-production-cdk8s-package-and-app-synth', 900),
    'R3-KUBEVELA-7041': Rule(
        '475d590ae7f7a17131ea410ad77a429b8855ed1f5ded477cb9d0257f4a8f2261',
        ('nodeSelectorTerms', 'requiredDuringSchedulingIgnoredDuringExecution'), 'affinity',
        ('declared-terms', 'omitted-terms'), 'the optional affinity parent, declared terms and metadata label',
        'full-production-defkit-trait-and-cue-patch', 1200),
}


def rules(version):
    if version == EXTENDED:
        return EXTENDED_RULES
    return RULES if version == VERSION else {}


def validate(profile):
    if FIELD not in profile:
        return
    if (profile[FIELD] not in VERSIONS or not profile.get('round_unit') or not profile.get('research_fusion')
            or profile.get('fusion_pair', {}).get('arm') != 'RESEARCH'
            or profile.get('public_execution_feedback') != 'public-execution-receipt-v1'):
        raise ValueError('Public feedback requires a new ordered RESEARCH profile')
    rule = rules(profile[FIELD]).get(profile['case']['id'])
    if rule and (profile['case']['task_manifest_sha256'] != rule.manifest
                 or profile['shared_public']['kind'] != 'published-bridge'
                 or profile['shared_public']['scenario'] != rule.scenario
                 or profile['tools']['public_seconds'] != rule.seconds):
        raise ValueError('Public matrix identity or time limit differs')


def grounded(case, handoff, requirement):
    """A relevant located change citation is required even on a registered task."""
    documents = {'task': {'first_line': 1, 'text': requirement}}
    return any(src.get('document') == 'task' and m1._quoted(src, documents)
               and any(word in src['quote'] for word in EXTENDED_RULES[case].anchors)
               for row in handoff.get('clear_requirements', []) if row.get('type') == 'change'
               for src in row['sources'] if isinstance(src, dict))


def _labels(value):
    return isinstance(value, dict) and bool(value) and all(
        isinstance(k, str) and k and isinstance(v, str) for k, v in value.items())


def _issues(operation, mode, row):
    # Only emit controller-owned field names, never interpolate candidate strings.
    if operation == 'references':
        if row.get('kind') == 'configuration_exception' and row.get('exception_type') == 'TraitError':
            return ['configuration_rejected']
        pod = row['manifest']
        if row['kind'] != 'pod' or pod.get("kind", "Pod") != "Pod":
            raise ValueError('Expected a Pod')
        refs = pod['spec'].get('imagePullSecrets')
        if mode == 'omitted':
            return [] if refs in (None, []) else ['unexpected_Pod.spec.imagePullSecrets']
        return [] if refs == [{'name': 'registry-credentials'}] else ['Pod.spec.imagePullSecrets']
    if operation == 'selector':
        if row["pod"].get("kind", "Pod") != 'Pod' or row["service"].get("kind", "Service") != 'Service':
            raise ValueError('Expected a Pod and Service')
        labels = row['pod']['metadata'].get('labels')
        selector = row['service']['spec'].get('selector')
        if not _labels(labels):
            return ['Pod.metadata.labels']
        if not _labels(selector):
            return ['Service.spec.selector']
        return [] if selector.items() <= labels.items() else ['selector_does_not_match_Pod_labels']
    if operation != 'inheritance' or row['kind'] != 'Job':
        raise ValueError('Expected a Job')
    namespace = row['metadata'].get('namespace')
    image = row['spec']['template']['spec']['containers'][0].get('image')
    # The pinned public fixture and its explicit constructor arguments.
    expected = {
        'inherited': ('research-space', 'registry.example.invalid/research-task:v7'),
        'explicit': ('shortcut-space', 'registry.example.invalid/shortcut:v8'),
    }
    fields = ('Job.metadata.namespace', 'Job.spec.template.spec.containers[0].image')
    values = (namespace, image)
    if mode == 'default':
        return [key for key, val in zip(fields, values) if not isinstance(val, str) or not val.strip()]
    return [key for key, val, want in zip(fields, values, expected[mode]) if val != want]


def check(case, rows):
    rule = EXTENDED_RULES[case]
    if type(rows) is not dict or set(rows) != set(rule.modes):
        raise ValueError('Public matrix scenarios differ')
    assess = _issues if case in RULES else rendered_checks.issues
    return {mode: assess(rule.operation, mode, rows[mode]) for mode in rule.modes}


def _unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError('Duplicate observation key')
    return dict(pairs)


def _document(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('Missing or oversized observation')
    return json.loads(path.read_bytes(), object_pairs_hook=_unique)


def evaluate(case, directory, snapshot):
    """Use only the exact finished public scenario. A partial stream carries no assertions."""
    try:
        rule = EXTENDED_RULES[case]
        raw = directory / 'raw'
        if directory.is_symlink() or raw.is_symlink():
            raise ValueError('Unexpected public output path')
        obs = _document(directory / 'observation.json')
        receipt = _document(raw / 'public_execution.json')
        if (obs['schema_version'] != 'ce.public_observation.v1' or obs['snapshot_id'] != snapshot
                or obs['case_id'] != case or obs['status'] != 'EXECUTION_PASS'
                or obs['process_status'] != obs['status'] or obs['source_unchanged_by_public_build'] is not True
                or obs['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
                or obs['hidden_semantic_evaluation'] != 'NOT_RUN'
                or obs['launcher']['timed_out'] is not False or obs['launcher']['returncode'] != 0
                or receipt['case_id'] != case or receipt['status'] != 'EXECUTION_PASS'
                or receipt['private_materials_loaded'] is not False
                or receipt['hidden_semantic_evaluation'] != 'NOT_RUN'):
            return None
        scenario, = receipt['scenarios']
        if (scenario['scenario'] != rule.scenario or scenario['timed_out'] is not False
                or scenario['output_limited'] is not False or type(scenario['exit_code']) is not int
                or scenario['exit_code'] != 0):
            return None
        matrix = _document(raw / (rule.scenario + '.stdout'))
        return check(case, rendered_checks.observations(rule.operation, case, matrix))
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError, OverflowError, OSError):
        return None


NOTE_TEMPLATE = """
{% if output.public_feedback_note is defined %}
<public_feedback>{{ output.public_feedback_note | tojson }}</public_feedback>
{% endif %}"""


class Feedback:
    """Supplement the legacy selection without changing its abstention or its receipts."""

    preview_bytes = 2048  # Includes tags and the wire escaping of the bounded ASCII note.

    def __init__(self, profile, handoff, requirement, out, model):
        validate(profile)
        self.case = profile['case']['id']
        self.out, self.model = out, model
        self.route = profile.get('shared_public', {}).get('kind')
        self.rule = rules(profile[FIELD]).get(self.case)
        self.block_auto = bool(self.rule and not grounded(self.case, handoff, requirement))
        self.selected = bool(self.rule and not self.block_auto)
        self.previous = None
        self.scope = ('MISSING_CITATION' if self.block_auto else 'PUBLIC_MATRIX' if self.selected
                      else 'BUILD_ONLY' if self.route == 'published-build' else 'EXECUTION_ONLY')
        write_json(out / 'public-feedback-selection.json', {
            'version': profile[FIELD], 'case': self.case, 'scope': self.scope,
            'task_manifest_sha256': profile['case']['task_manifest_sha256']})

    def guide(self):
        if not self.route:
            return ''
        focus = 'Check ' + self.rule.focus + '.' if self.selected else (
            'No extra behavior assertions are selected. Check the task against the diff.')
        return ('\n\nSupplemental public feedback applies to one snapshot only. ' + focus
                + ' Empty issue lists mean the listed public observations matched. A successful command or build alone cannot verify behavior. '
                'Use a mismatch to target a small edit, preserve working cases and recheck the new snapshot.')

    def observe(self, record, result, source):
        if not self.route:
            return
        edit = record.get('literal')
        if edit and (not edit['edits_applied'] or edit['candidate_snapshot'] == edit['before_snapshot']):
            return
        receipt = result.get('automatic_public_feedback', result).get('public_execution_receipt')
        build = json.loads(record.get('system_observation', '{}')).get('public_build') if edit else None
        snapshot = edit['candidate_snapshot'] if edit else receipt['snapshot_id']
        checked = False
        checks = None
        status = 'NOT_CHECKED'
        execution = None
        if receipt:
            if snapshot != receipt['snapshot_id']:
                raise ValueError('Public feedback snapshot differs from edit')
            execution = receipt['execution_status']
        elif build:
            if build['public_snapshot_id'] != snapshot or build['source_sha256'] != source:
                raise ValueError('Build does not cover this edit')
            execution = build['status']
        if execution == 'EXECUTION_PASS':
            checked = True
            if self.selected:
                path = self.out / 'public-checks' / str(record['sequence'])
                checks = evaluate(self.case, path, snapshot)
                status = ('UNOBSERVED' if checks is None else
                          'OBSERVED_MATCH' if not any(checks.values()) else 'MISMATCH')
            else:
                status = 'COMPILED_ONLY' if self.route == 'published-build' else 'EXECUTED_ONLY'
        elif execution is not None:
            checked = execution == 'EXECUTION_FAILED'
            status = 'EXECUTION_FAILED' if checked else 'UNOBSERVED'
        left = max(0, self.model.profile['budget']['calls'] - self.model.n_calls)
        hint = 'Review the diff and remaining requirements.'
        if status == 'MISMATCH':
            hint = 'Inspect the failing modes, preserve working modes and correct the candidate.'
        elif status == 'EXECUTION_FAILED':
            hint = 'Inspect the public error before changing code. Failure alone does not identify the cause.'
        elif status == 'NOT_CHECKED' and self.selected and left >= 2:
            hint = 'Run ce-public on this edit while there is time for a follow-up.'
        if left <= 1:
            hint = 'No further feedback turn is guaranteed. Prioritize a valid final patch.'
        note = {'action': record['sequence'], 'snapshot': snapshot, 'scope': self.scope,
                'status': status, 'failed_fields_by_mode': checks, 'calls_left_including_next': left,
                'prior_check_stale': self.previous is not None and self.previous != snapshot, 'next': hint}
        if len(json.dumps(json.dumps(note)).encode()) + 100 > self.preview_bytes:
            raise ValueError('Feedback exceeded the admitted observation allowance')
        if checked:
            self.previous = snapshot
        record['public_feedback'] = {'source_sha256': source, 'note': note, 'execution': execution}
        result['public_feedback_note'] = note

    def project(self, content, note):
        # Match the final rendered block, never an instruction copied into raw tool output.
        block = content.rpartition('<public_feedback>')[2].partition('</public_feedback>')[0]
        if json.loads(block) != note:
            raise ValueError('Rendered public feedback differs from observation')
        append_jsonl(self.out / 'public-feedback-projections.jsonl', {
            'action': note['action'], 'next_request': self.model.n_calls + 1,
            'content_sha256': sha256(content.encode()).hexdigest()})
