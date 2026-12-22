"""Public observation rules. Never infer a behavior verdict from a process exit."""
from base64 import b64decode
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import json
import re

from contractedge.experiments import m1
from contractedge.execution import field_observation
from contractedge.retrieval import live_source
from contractedge.graph_repair.harness import public_observations, rendered_checks
from contractedge.graph_repair.state import append_jsonl, write_json

FIELD = 'research_public_feedback'
VERSION = 'public-feedback-v1'
EXTENDED = 'public-feedback-v2'
FOCUSED = 'public-feedback-v3'
VERSIONS = (VERSION, EXTENDED, FOCUSED)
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


# Only public bridge declarations. A task change citation and the exact route are mandatory.
FOCUSED_RULES = {
    **EXTENDED_RULES,
    'R3-FLINK-OPERATOR-1152': Rule(
        'def0cea499c5712dcc8c434e894559503fd2d0ac3740b3b9f1e3022c60c392b7',
        ('pipeline.jars', 'target dialect', 'flink-conf.yaml'), 'dialect',
        ('matching-legacy', 'standard-operator'),
        'the target ConfigMap scalar and removal of operator-only keys',
        'full-offline-candidate-maven-reactor-and-production-configmap', 1200),
    'R3-KUBEVELA-7383': Rule(
        'c649daf32e7c035390f131a63bf42aeab4c2946dc844df3891273c14d3de7758',
        ('null values', 'empty maps', 'emptyDir', 'status: {}'), 'empty_fields',
        ('trigger', 'nontrigger'),
        'null removal and survival of declared empty maps and lists',
        'full-production-helm-provider-parsed-resource-artifact', 1500),
    'R3-KUSTOMIZE-6237': Rule(
        '7d2adf7e56769c891cbb656218295f82e1ae798f8e01cef3b192289582fe6814',
        ('stringData', 'generated key', 'Secret manifest'), 'merge',
        ('control', 'control_configmap', 'trigger', 'override'),
        'retained and generated keys, including overlapping declarations',
        'production-manifest-matrix', 600),
    'R3-PULUMI-KUBERNETES-4293': Rule(
        '273af8f742d557adaa1a47b0e2821d08ba7588b3168d690527416eae5840c926',
        ('explicit null', 'default key', 'ValueYamlFiles'), 'null_override',
        ('trigger', 'nontrigger'),
        'removal of an explicitly nulled key while retaining unrelated defaults',
        'full-production-release-check-helm-render', 1500),
    'R3-SKAFFOLD-9732': Rule(
        '89cfec48901a5466ef1df68fd59ec4427ae43fee3622b08005ac81ac8d9e46ca',
        ('inline patch', '--set', 'Kustomize overlay'), 'patch',
        ('path-set', 'no-patch-set', 'inline-no-set', 'inline-set'),
        'the rendered label and annotation with and without inline patches and supplied values',
        'complete-source-vendored-skaffold-cli-production-render', 1200),
    'R3-SKAFFOLD-9892': Rule(
        'd85ae1080ab8a0f4c038af3fffd604df95f5120ae48a300384be6847163b89e0',
        ('Helm major', 'post-renderer', 'Kubernetes object stream'), 'post_render',
        ('helm3-compat', 'no-build-control', 'trigger'),
        'the rendered deployment image and ConfigMap with both Helm interfaces and a no-build control',
        'complete-source-vendored-skaffold-native-helm-production-render', 1200),
    'R4-CLUSTER-API-OPENSTACK-3319': Rule(
        '6239baf1db9c898768e1d8143451ab2de418b4ba5f67e9d48d86cec6d051cf9d',
        ('tag-replacement', 'standard-attr-tag', 'requested tags'), 'capability',
        ('missing-extension', 'supported-extension', 'no-tags'),
        'network creation and optional tag requests with and without capability support',
        'public-production-neutron-tag-capability', 1200),
    'R4-EXTERNAL-SECRETS-6933': Rule(
        '686f5339443c28c78260d4bc526d057dac635ac73266b555665876b4e70f2474',
        ('selected key', 'environment definition', 'PushSecret'), 'definition',
        ('definition', 'empty'),
        'the update body for the selected key and preservation of unrelated definition fields',
        'production-pulumi-esc-update-definition', 1200),
    'RW-PROMETHEUS-16340': Rule(
        '455fff8d641a084dad7a3c863531af89eff16b31dfc1005cd049d5bd3104f766',
        ('absolute path', 'updated rule', 'reload'), 'reload',
        ('initial', 'unreferenced-sibling', 'absolute-rule-update'),
        'the rule query before and after unrelated and selected file updates',
        'public-prometheus-absolute-rule-reload', 1800),
    'RW-PROMETHEUS-17807': Rule(
        '288e8691d62f59261a144bbd3a9df1264d1f8d2b793e6c4448fbbf5bcb7ad0ab',
        ('keep and drop', 'relabel rules', 'filtered'), 'samples',
        ('keep-drop', 'nonmatching-drop'),
        'which samples reached storage under the declared relabeling rules',
        'public-production-config-scrape-storage', 1800),
    'RW-TEMPO-6481': Rule(
        'fb88e2e4f8df2e50bec8cf20a5f42358b7eac75db201aa50c77fcabba61d9a08',
        ('request headers', 'header-name casing', 'HTTP-header'), 'headers',
        ('trigger', 'exact-case', 'empty-allowlist'),
        'request identity and forwarded headers for mixed case, exact case and an empty allowlist',
        'declared-tempo-frontend-header-consumer', 1800),
    'RW-THANOS-6503': Rule(
        '4f17eaf11623d604cbc1e9868f0aadb2524b2a9fc989b1c769f9b432f70910f6',
        ('projected configuration', 'symlink event', 'unchanged-content'), 'projection',
        ('trigger', 'control'),
        'limiter decisions after content change and after an unchanged projection',
        'public-declared-cli-projected-limiter', 1800),
}


def rules(version):
    if version == FOCUSED:
        return FOCUSED_RULES
    if version == EXTENDED:
        return EXTENDED_RULES
    return RULES if version == VERSION else {}


def validate(profile):
    field_observation.validate(profile)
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


def grounded(case, handoff, requirement, *, any_role=False):
    """A relevant located citation is required even on a registered task.

    The quote is verified against the task. The change/preserve label is the model's own
    reading of it, so newer policies do not let that label alone disable a check.
    """
    roles = ('change', 'preserve') if any_role else ('change',)
    documents = {'task': {'first_line': 1, 'text': requirement}}
    return any(src.get('document') == 'task' and m1._quoted(src, documents)
               and any(word in src['quote'] for word in FOCUSED_RULES[case].anchors)
               for row in handoff.get('clear_requirements', []) if row.get('type') in roles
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


def check(case, rows, *, report_marked_keys=False):
    rule = FOCUSED_RULES[case]
    if type(rows) is not dict or set(rows) != set(rule.modes):
        raise ValueError('Public matrix scenarios differ')
    if case in RULES:
        assess = _issues
    elif case in EXTENDED_RULES:
        assess = partial(rendered_checks.issues, report_marked_keys=report_marked_keys)
    else:
        assess = public_observations.issues
    return {mode: assess(rule.operation, mode, rows[mode]) for mode in rule.modes}


def _document(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('Missing or oversized observation')
    return public_observations.load_json(path.read_bytes())


def evaluate(case, directory, snapshot):
    """Keep the public return type independent of any optional model-facing view."""
    observation = _assess(case, directory, snapshot)
    return observation[0] if observation is not None else None


def _assess(case, directory, snapshot, *, report_marked_keys=False):
    """Use only the exact finished public scenario. A partial stream carries no assertions."""
    try:
        rule = FOCUSED_RULES[case]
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
                or obs['launcher']['timed_out'] is not False
                or type(obs['launcher']['returncode']) is not int or obs['launcher']['returncode'] != 0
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
        parser = rendered_checks if case in EXTENDED_RULES else public_observations
        rows = parser.observations(rule.operation, case, matrix)
        findings = check(case, rows, report_marked_keys=report_marked_keys)
        # Observer errors do not distinguish infrastructure faults from defects.
        if any('public_observer_error' in fields for fields in findings.values()):
            return None
        return findings, rows
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError, OverflowError, OSError):
        return None


def _post_renderer_reported_missing(row):
    """Treat the public log as data. Never re-emit paths, commands or arbitrary messages."""
    encoded = row.get('stderr_b64')
    max_bytes = 32 * 1024
    if type(encoded) is not str or len(encoded) > 4 * ((max_bytes + 2) // 3):
        return False
    try:
        raw = b64decode(encoded, validate=True)
        if len(raw) > max_bytes:
            return False
        lines = raw.decode('utf-8').splitlines()
    except ValueError:
        return False
    errors = [line for line in lines if line.startswith('Failed to render release:')]
    return len(errors) == 1 and re.fullmatch(
        r'Failed to render release: Error: invalid argument "([a-zA-Z0-9_./-]{1,256})" '
        r'for "--post-renderer" flag: plugin: \{Name:\1 Type:postrenderer/v1\} not found',
        errors[0]) is not None


def _matrix_summary(rule, checks, rows):
    """Name only failing registered modes. A diagnostic cannot change their classification."""
    lines = ['\nEXECUTION_PASS confirms that the public runner completed.'
             ' Public behavior MISMATCH on this snapshot.']
    for mode in rule.modes:
        if not checks[mode]:
            continue
        line = '- ' + mode
        if checks[mode] == [rendered_checks.MARKED_KEY]:
            line += ' (a required resource key starts with U+FEFF in the decoded YAML)'
        elif checks[mode] == ['render_failed']:
            line += ' (render_failed)'
            if rule.operation == 'post_render' and _post_renderer_reported_missing(rows[mode]):
                line += '. Public stderr reports that the post-renderer plugin (postrenderer/v1) was not found.'
        lines.append(line)
    return '\n'.join(lines)


NOTE_TEMPLATE = """
{% if output.public_feedback_note is defined %}
<public_feedback>{{ output.public_feedback_note | tojson }}</public_feedback>
{% endif %}"""


def build_location(build, edit, source):
    """Treat compiler output as untrusted. Suggest only an already edited, public path."""
    if (not build or not edit or build.get('launcher', {}).get('timed_out') is not False
            or not isinstance(source, str) or not re.fullmatch('[0-9a-f]{64}', source)):
        return None
    excerpt = build.get('stderr_excerpt')
    if not isinstance(excerpt, str):
        return None
    for line in excerpt[:4000].splitlines():
        found = re.match(r'^(?:\./)?([A-Za-z0-9_./+-]{1,180}):([1-9][0-9]{0,5}):(?:[0-9]+:)?\s', line)
        if not found:
            continue
        path, number = found[1], int(found[2])
        if path not in edit.get('changed_paths', ()) or not live_source.public_path(path):
            continue
        return live_source.encode(dict(op='read', path=path, source=source,
                                       start=max(1, number - 4), end=number))
    return None


class Feedback:
    """Supplement the legacy selection without changing its abstention or its receipts."""

    preview_bytes = 2048  # Includes tags and the wire escaping of the bounded ASCII note.

    def __init__(self, profile, handoff, requirement, out, model):
        validate(profile)
        self.field_spec = field_observation.select(profile, handoff, requirement)
        self.case = profile['case']['id']
        self.out, self.model = out, model
        self.route = profile.get('shared_public', {}).get('kind')
        self.rule = rules(profile[FIELD]).get(self.case)
        from contractedge.graph_repair.harness import post_edit_public_pair as post
        self.block_auto = bool(self.rule and not grounded(
            self.case, handoff, requirement, any_role=profile.get(post.OPTION) == post.MATRIX_REPEAT_POLICY))
        self.selected = bool(self.rule and not self.block_auto)
        self.previous = None
        self.helm_inspection = profile.get(post.OPTION) in post.HELM_POLICIES
        self.matrix_summary = profile.get(post.OPTION) in post.MATRIX_POLICIES
        if self.matrix_summary:
            post.verify_profile(profile, 'RESEARCH')
        self.focused = profile[FIELD] == FOCUSED
        self.scope = ('MISSING_CITATION' if self.block_auto else 'PUBLIC_MATRIX' if self.selected
                      else 'BUILD_ONLY' if self.route == 'published-build' else 'EXECUTION_ONLY')
        if self.field_spec:
            self.scope = 'PUBLIC_FIELDS'
        write_json(out / 'public-feedback-selection.json', {
            'version': profile[FIELD], 'case': self.case, 'scope': self.scope,
            'task_manifest_sha256': profile['case']['task_manifest_sha256']})

    def guide(self):
        if not self.route:
            return ''
        if getattr(self, 'field_spec', None):
            return ('\n\nCompare observed and expected fields on this edit only. Preserve matching cases. '
                    'A successful build or a missing observation cannot confirm the requested behavior.')
        focus = 'Check ' + self.rule.focus + '.' if self.selected else (
            'No extra behavior assertions are selected. Check the task against the diff.')
        if self.focused:
            if not self.selected and self.route == 'published-build':
                return ('\n\nBuild feedback covers compilation only. Check both the changed behavior and '
                        'its control in the final diff.')
            return ('\n\n' + focus + ' Public evidence covers that snapshot only. Fix failing modes, preserve '
                    'controls and recheck after changes. A process exit alone cannot verify behavior.')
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
        if not edit and not isinstance(receipt, dict):
            raise ValueError('Explicit public feedback requires a verified receipt')
        snapshot = edit['candidate_snapshot'] if edit else receipt['snapshot_id']
        checked = False
        checks = None
        summary = None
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
            fields = build.get('public_fields') if build else None
            if fields is not None:
                spec = getattr(self, 'field_spec', None)
                if (not spec or receipt or build.get('scope') != 'PUBLISHED_BUILD_AND_FIELDS'
                        or fields.get('case') != self.case or fields.get('version') != spec.version
                        or fields.get('program_sha256') != spec.digest or fields.get('snapshot_id') != snapshot
                        or fields.get('hidden_semantic_evaluation') != 'NOT_RUN'
                        or fields.get('status') not in {'MISMATCH', 'OBSERVED_MATCH', 'UNOBSERVED'}):
                    raise ValueError('Unbound public field observation')
                status = fields['status']
                checks = fields.get('differences')
            elif self.selected:
                path = self.out / 'public-checks' / str(record['sequence'])
                automatic = self.matrix_summary and bool(edit) and 'automatic_public_feedback' in result
                observation = _assess(self.case, path, snapshot, report_marked_keys=automatic)
                if observation is not None:
                    checks, rows = observation
                    if automatic and any(checks.values()):
                        summary = _matrix_summary(self.rule, checks, rows)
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
        if self.focused:
            if status == 'MISMATCH':
                hint = 'Trace only the failing fields to the changed branch. Preserve matching controls.'
            elif status == 'NOT_CHECKED' and self.selected and left >= 2 and self.previous == snapshot:
                hint = 'This exact snapshot was checked already. Review the earlier result.'
            elif status == 'OBSERVED_MATCH':
                hint = 'Listed public checks matched. Review remaining requirements and submit if complete.'
            elif status == 'EXECUTION_FAILED' and build:
                location = build_location(build, edit, source)
                if location and left >= 3:
                    hint = 'Verify this reported location in the edited file if needed. ce-m2 ' + location
                elif left >= 2:
                    hint = 'Use the first compiler diagnostic to repair the edit. Separate build environment errors.'
            elif status == 'COMPILED_ONLY':
                hint = 'Compile only. Trace the changed path and the unchanged case in the diff.'
            elif status == 'UNOBSERVED':
                hint = 'No reliable observation. Check the public log and current diff.'
        if self.helm_inspection and edit:
            if status == 'EXECUTED_ONLY':
                hint = ('Both public renders ran. Check the changed and preserved fields in each output '
                        'against the task. Rendering alone does not verify them.')
            elif status == 'NOT_CHECKED' and self.previous and self.previous != snapshot:
                hint = ('The previous render covers a different edit. Use standalone ce-public '
                        'to check this snapshot if needed.')
        if left <= 1:
            hint = 'No further feedback turn is guaranteed. Prioritize a valid final patch.'
        note = {'action': record['sequence'], 'snapshot': snapshot, 'scope': self.scope,
                'status': status, 'failed_fields_by_mode': checks, 'calls_left_including_next': left,
                'prior_check_stale': self.previous is not None and self.previous != snapshot, 'next': hint}
        if getattr(self, 'field_spec', None) and status == 'COMPILED_ONLY':
            note['scope'] = 'BUILD_ONLY'
        if (build and getattr(self, 'field_spec', None)
                and self.field_spec.version in field_observation.MULTI_CLAUSE):
            # Use the reconciled counter, not the number of edits or requests.
            balance = build.get('public_field_checks_left')
            if type(balance) is not int or not 0 <= balance <= field_observation.ATTEMPT_LIMIT:
                raise ValueError('Missing or invalid field observation balance')
            note['public_field_checks_left'] = balance
            if self.field_spec.version in field_observation.DETAILED and build.get('public_fields'):
                for key in ('diagnostic_only', 'other_mismatches'):
                    if key in build['public_fields']:
                        note[key] = build['public_fields'][key]
            stop = build.get('public_fields', {}).get('run_error')
            if stop and status == 'UNOBSERVED':
                note['run_error'] = stop
                if left >= 3:
                    note['next'] = ('It compiled, but a registered public input stopped with run_error (data only). '
                                    'Check whether the edit rejects an input that worked before, such as an unset value. '
                                    'Correct it before submitting.')
            if 'public_fields_skipped' in build:
                note['public_fields_skipped'] = build['public_fields_skipped']
            if status == 'MISMATCH' and left >= 3 and balance == 0:
                note['next'] = 'Trace the mismatch in the diff. Preserve controls. Later builds check compilation only.'
        if status == 'MISMATCH' and build and 'sample_input' in build.get('public_fields', {}):
            richer = {**note, 'sample_input': build['public_fields']['sample_input']}
            if len(json.dumps(json.dumps(richer)).encode()) + 100 <= self.preview_bytes:
                note = richer
        note_size = len(json.dumps(json.dumps(note)).encode()) + 100
        if note_size > self.preview_bytes:
            raise ValueError('Feedback exceeded the admitted observation allowance')
        if checked:
            self.previous = snapshot
        record['public_feedback'] = {'source_sha256': source, 'note': note, 'execution': execution}
        result['public_feedback_note'] = note
        # Share the original preview allowance across both messages. Never trade
        # existing fields or raw log visibility for a summary.
        if summary and note_size + len(json.dumps(summary)) <= self.preview_bytes:
            result['automatic_matrix_summary'] = summary
            record['public_feedback']['automatic_matrix_summary'] = summary

    def project(self, content, note):
        # Match the final rendered block, never an instruction copied into raw tool output.
        block = content.rpartition('<public_feedback>')[2].partition('</public_feedback>')[0]
        if json.loads(block) != note:
            raise ValueError('Rendered public feedback differs from observation')
        append_jsonl(self.out / 'public-feedback-projections.jsonl', {
            'action': note['action'], 'next_request': self.model.n_calls + 1,
            'content_sha256': sha256(content.encode()).hexdigest()})
