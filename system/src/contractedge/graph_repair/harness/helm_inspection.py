"""Inspect two already completed public renders. No new assertions or scoring."""
from hashlib import sha256
import json
import re

import yaml

from contractedge.dataset.benchmark import checked_public_file, file_sha, public_task
from contractedge.execution import published_helm
from contractedge.graph_repair.harness import investigation, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post
from contractedge.graph_repair.harness.rendered_checks import _RenderLoader, _identity

MAX_BYTES = 1024 * 1024
POD_KINDS = ('Deployment', 'StatefulSet', 'DaemonSet', 'Job', 'Pod')
POD_FIELDS = ('nodeSelector', 'tolerations', 'affinity', 'imagePullSecrets', 'securityContext')


def verify_profile(profile):
    case = profile['case']
    route = profile.get('shared_public', {})
    seconds = profile.get('tools', {}).get('public_seconds')
    if (profile.get(post.OPTION) not in post.HELM_POLICIES or profile.get(post.MARKER) != post.RESEARCH_OPT_IN
            or profile.get(investigation.FIELD) not in investigation.ADAPTIVE_VERSIONS
            or profile.get(public_feedback.FIELD) != public_feedback.FOCUSED
            or post.LOCATOR_FIELD in profile
            or not case.get('id') or case.get('dataset_release') not in ('r1-v4.2', 'r1-v4.3')
            or route.get('kind') != published_helm.ROUTE or route.get('scenario') != published_helm.SUITE
            or type(seconds) is not int or seconds <= 0
            or not all(isinstance(d, str) and re.fullmatch('[0-9a-f]{64}', d)
                       for d in (case.get('task_manifest_sha256'), case.get('source_sha256'),
                                 route.get('environment_sha256')))):
        raise ValueError('Expected a bound research-only Helm render with adaptive public feedback')
    investigation.validate(profile)


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Invalid public stream')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Oversized public stream')
    return data


def _documents(raw):
    # Offsets address UTF-8 bytes in the journal. PyYAML marks count characters.
    text = raw.decode('utf-8')
    loader = _RenderLoader(text)
    count = previous = offset = 0
    try:
        while loader.check_node():
            count += 1
            if count > 128:
                raise ValueError('Too many public objects')
            node = loader.get_node()
            index = node.start_mark.index
            offset += len(text[previous:index].encode())
            previous = index
            obj = loader.construct_document(node)
            if obj is not None:
                if type(obj) is not dict:
                    raise ValueError('Expected YAML mappings')
                yield offset, obj
    finally:
        loader.dispose()


def _items(obj):
    if type(obj) is dict:
        for key, value in obj.items():
            yield key, value
            yield from _items(value)
    elif type(obj) is list:
        for element in obj:
            yield from _items(element)


def _values(root, profile, inputs):
    case = profile['case']
    row, directory, task, manifest = public_task(root, case['id'])
    if (any(row[k] != case[k] for k in ('task_manifest_sha256', 'source_sha256'))
            or file_sha(checked_public_file(directory, manifest, 'environment.json'))
            != profile['shared_public']['environment_sha256']):
        raise ValueError('Public values do not belong to this frozen Helm profile')
    values, summaries = [], []
    for name, filename in (('nontrigger_values', 'control-values.yaml'),
                           ('trigger_values', 'trigger-values.yaml')):
        path = checked_public_file(directory, manifest, task['inputs'][name])
        raw = _read(path)
        docs = list(_documents(raw))
        if len(docs) > 1:
            raise ValueError('Ambiguous public values')
        values.append(docs[0][1] if docs else {})
        if profile[post.OPTION] in (post.HELM_INPUT_POLICY, post.HELM_LOG_POLICY, *post.HELM_RECHECK_POLICIES):
            summaries.append(_input_line(values[-1], inputs, filename, raw))
    return values, summaries


def _field(obj, key):
    if key not in obj:
        return 'absent'
    value = obj[key]
    if value is None:
        return 'null'
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) in (dict, list, str) and not value:
        return 'empty'
    return 'set'


def _input_line(values, inputs, filename, raw):
    """Show only fixed, supported paths from this input, never raw keys, names or strings."""
    facts = []
    for section, keys in (
            ('deployment', ('annotations',)),
            ('serviceAccount', ('create', 'automount', 'automountServiceAccountToken', 'annotations'))):
        group = values.get(section)
        if type(group) is dict:
            facts.extend(f'{section}.{key}={_field(group, key)}' for key in keys if key in group)
    if 'logging' in values:
        facts.append('logging=' + _field(values, 'logging'))
    if not facts:
        return ''
    location = ''
    try:
        if inputs is not None and not inputs.is_symlink() and _read(inputs / filename) == raw:
            location = ' /inputs/' + filename
    except (ValueError, OSError):
        # A missing, mismatched or unsafe mount cannot supply a path hint.
        pass
    return 'Public input' + location + ': ' + ' '.join(facts)


def _token_differs(doc, kind, values):
    # Evidence only. Never infer a default, choose between aliases or grade a workload.
    account = values.get('serviceAccount')
    if type(account) is not dict or account.get('create') is not True:
        return False
    name = account.get('name')
    flags = [account[k] for k in ('automount', 'automountServiceAccountToken') if k in account]
    if type(name) is not str or not name or len(flags) != 1 or type(flags[0]) is not bool:
        return False
    if kind == 'ServiceAccount' and doc['metadata']['name'] == name:
        actual = doc.get('automountServiceAccountToken')
    elif kind in POD_KINDS:
        pod = doc['spec'] if kind == 'Pod' else doc['spec']['template']['spec']
        if pod.get('serviceAccountName') != name:
            return False
        actual = pod.get('automountServiceAccountToken')
    else:
        return False
    return type(actual) is bool and actual != flags[0]


def _fields(doc, kind, keys, mode):
    """Emit fixed labels only. No resource names or free-form values."""
    fields = []
    names = {v['name'] for k, v in mode if k == 'serviceAccount' and type(v) is dict
             and type(v.get('name')) is str and v['name']}
    if 'annotations' in keys and kind in ('Deployment', 'VolumeSnapshotClass', 'ServiceAccount'):
        meta = doc['metadata']
        fields.append('metadata.annotations=' + _field(meta, 'annotations'))
        pairs = {(k, v) for key, a in mode if key == 'annotations' and type(a) is dict
                 for k, v in a.items() if type(k) is str and type(v) is str}
        if pairs and type(meta.get('annotations')) is dict:
            shared = sum(meta['annotations'].get(k) == v for k, v in pairs)
            fields.append(f'input_annotation_pairs_present={shared}/{len(pairs)}')
    if 'serviceAccount' in keys:
        if kind == 'ServiceAccount':
            fields.append('automountServiceAccountToken=' + _field(doc, 'automountServiceAccountToken'))
            if names:
                fields.append('name_in_input=' + str(doc['metadata']['name'] in names))
        if kind == 'RoleBinding':
            count = sum(subject.get('kind') == 'ServiceAccount' for subject in doc.get('subjects', []))
            fields.append(f'ServiceAccount_subjects={count}')
    if kind in POD_KINDS:
        pod = doc['spec'] if kind == 'Pod' else doc['spec']['template']['spec']
        if type(pod) is not dict:
            raise ValueError('Invalid pod')
        if 'serviceAccount' in keys:
            fields += ['pod.' + k + '=' + _field(pod, k)
                       for k in ('serviceAccountName', 'automountServiceAccountToken')]
            if names and 'serviceAccountName' in pod:
                fields.append('pod.serviceAccountName_in_input=' + str(pod['serviceAccountName'] in names))
        fields += ['pod.' + k + '=' + _field(pod, k) for k in POD_FIELDS if k in keys]
        if 'securityContext' in keys or 'logging' in keys:
            for index, container in enumerate(pod['containers']):
                prefix = f'container[{index}]'
                if 'securityContext' in keys:
                    fields.append(prefix + '.securityContext=' + _field(container, 'securityContext'))
                if 'logging' in keys:
                    if type(container) is not dict:
                        raise ValueError('Invalid container')
                    args = container.get('args')
                    if args is None:
                        fields.append(prefix + '.args=' + _field(container, 'args'))
                        continue
                    if type(args) is not list or not all(type(x) is str for x in args):
                        raise ValueError('Invalid container arguments')
                    flags = [a for a in args if re.fullmatch(r'--v=[0-9]{1,4}', a)]
                    zap = sum(a.startswith('--zap-') for a in args)
                    fields.append(f'{prefix} --zap-* count={zap} --v=N count={len(flags)}')
                    fields.extend(flags)
    return fields


def _streams(folder, case_id):
    if folder.is_symlink():
        raise ValueError('Unsafe public path')
    execution = json.loads(_read(folder / 'public_execution.json'))
    runs = execution['scenarios']
    if (execution['case_id'] != case_id or execution['status'] != 'EXECUTION_PASS'
            or execution['private_materials_loaded'] is not False
            or execution['hidden_semantic_evaluation'] != 'NOT_RUN'
            or [r['scenario'] for r in runs] not in (['trigger', 'control'], ['trigger', 'nontrigger-control'])
            or any(type(r['exit_code']) is not int or r['exit_code'] != 0
                   or r['timed_out'] is not False or r['output_limited'] is not False for r in runs)):
        raise ValueError('Cannot establish both public renders')
    names = (runs[1]['scenario'], 'trigger')
    # Keep warnings and any unexpected streams visible via the original view.
    if any(sorted(folder.rglob('*.' + ext)) != [folder / (n + '.' + ext) for n in names]
           for ext in ('stdout', 'stderr')):
        raise ValueError('Unexpected public output')
    if any(_read(folder / (n + '.stderr')) for n in names):
        raise ValueError('Preserve public warnings')
    return [(name, _read(folder / (name + '.stdout'))) for name in names]


# The compact view discloses a small, fixed vocabulary only. It never
# interpolates arbitrary user strings, command arguments or resource names.
_LOG_KEYS = ('level', 'format', 'timeEncoding')
_LOG_WORDS = frozenset(('debug', 'info', 'warn', 'error', 'dpanic', 'panic', 'fatal',
                        'console', 'json', 'iso8601', 'rfc3339', 'rfc3339nano', 'epoch', 'millis', 'nano'))
_LOG_FLAGS = frozenset(('--zap-log-level', '--zap-encoder', '--zap-time-encoding', '--zap-level'))


def _log_value(value):
    if type(value) is int and 0 <= value <= 99:
        return str(value)
    return value if type(value) is str and value in _LOG_WORDS else 'other'


def _log_groups(obj, path=()):
    if type(obj) is not dict:
        return
    fields = [f'{key}={_log_value(obj[key])}' for key in _LOG_KEYS if key in obj]
    if fields:
        yield path, ' '.join(fields)
    if len(path) < 2:
        for name, child in obj.items():
            if type(name) is str and re.fullmatch('[A-Za-z][a-zA-Z0-9_-]{0,47}', name):
                yield from _log_groups(child, (*path, name))


def _log_lines(values, pods):
    """Compare observable arguments with the public inputs, without inferring a flag mapping."""
    groups, labels = [], {}
    for value in values:
        group = {}
        for path, text in _log_groups(value.get('logging')):
            group[path] = text
            if path not in labels:
                if len(labels) >= 8:
                    return []
                labels[path] = f'L{len(labels)+1}'
        groups.append(group)
    if not labels:
        return []
    out = ['Selected log settings. L = group in public input order across both renders. '
           'Name suffixes are lexical hints only. Other values are masked.']
    suffixes = {key: re.sub('([a-z0-9])([A-Z])', r'\1-\2', path[-1]).replace('_', '-').lower()
                for path, key in labels.items() if path}
    for (title, containers), value, group in zip(pods, values, groups, strict=True):
        out.append(f"{title} logging={_field(value, 'logging')}")
        out.extend(f'{labels[path]} {text}' for path, text in group.items())
        for number, index, container in containers:
            fields = []
            name = container.get('name')
            if type(name) is str and re.fullmatch('[a-z0-9][-a-z0-9]{0,62}', name):
                matches = [key for key, tail in suffixes.items() if name == tail or name.endswith('-' + tail)]
                if len(matches) == 1:
                    fields.append('name-suffix=' + matches[0])
            for arg in container.get('args') or ():
                flag, eq, val = arg.partition('=')
                if eq and flag in _LOG_FLAGS:
                    fields.append(flag + '=' + _log_value(val))
                    if len(fields) > 12:
                        return []
            if fields:
                out.append(f'#{number} container[{index}] ' + ' '.join(fields))
    return out



def _view(streams, values, raw, key, summaries, *, log_settings=False):
    keys = {k for k, _ in _items(values)}
    stop = len(raw) - len(investigation.tail_text(raw, investigation.PUBLIC_TAIL).encode())
    lines = ['Helm output, selected fields only. Same # = same resource identity. Compare both inputs to the task. No behavior verdict.',
             f'Original log: ce-page {key} 0. Replace 0 with an @ byte offset below.']
    start = 0
    numbers = {}
    detailed = lines.copy()
    show_logs = log_settings and any('logging' in v for v in values)
    pods = []
    for i, ((name, data), value) in enumerate(zip(streams, values, strict=True)):
        identities, rows, details = set(), [], []
        containers = []
        pods.append((name, containers))
        mode = list(_items(value))
        for offset, doc in _documents(data):
            identity = _identity(doc)
            if identity in identities or not all(identity[i] for i in (0, 1, 3)):
                raise ValueError('Invalid or duplicate rendered identity')
            identities.add(identity)
            fields = _fields(doc, identity[1], keys, mode)
            if fields:
                position = start + offset
                at = f'@{position}' if position < stop else 'in tail of page 0'
                number = numbers.setdefault(identity, len(numbers) + 1)
                rows.append(f"{identity[1]} #{number} {at} " + ' '.join(fields))
                if show_logs and identity[1] in POD_KINDS:
                    pod = doc['spec'] if identity[1] == 'Pod' else doc['spec']['template']['spec']
                    containers.extend((number, j, item) for j, item in enumerate(pod['containers']))
                if summaries:
                    differs = _token_differs(doc, identity[1], value)
                    details.append(rows[-1] + (' token_flag_differs_from_same_named_input' if differs else ''))
        if not identities or not rows:
            raise ValueError('No covered objects in a render')
        accounts = sum(t[1] == 'ServiceAccount' for t in identities)
        heading = f"{name} ({len(identities)} objects, ServiceAccount count={accounts})"
        lines.append(heading)
        lines.extend(rows)
        if summaries:
            detailed.append(heading)
            if summaries[i]:
                detailed.append(summaries[i])
            detailed.extend(details)
        start += len(data)
    view = '\n'.join(lines)
    if investigation.wire_bytes(view) > investigation.PUBLIC_WIRE_BYTES:
        raise ValueError('Use original public paging instead')
    # Keep every original observation and byte offset when the extra facts do not fit.
    if summaries:
        expanded = '\n'.join(detailed)
        if investigation.wire_bytes(expanded) <= investigation.PUBLIC_WIRE_BYTES:
            if show_logs:
                # Retain the entire V2 view if details would crowd out a resource or page reference.
                extra = _log_lines(values, pods)
                if extra:
                    extended = expanded + '\n' + '\n'.join(extra)
                    if investigation.wire_bytes(extended) <= investigation.PUBLIC_WIRE_BYTES:
                        return extended
            return expanded
    return view


def _bound_view(record, page, profile, root, directory, inputs, output):
    streams = _streams(directory / 'raw', profile['case']['id'])
    raw = b''.join(data for _, data in streams)
    digest = sha256(raw).hexdigest()
    if (raw != record[output].encode() or page['sha256'] != digest
            or page['key'] != f"{record['sequence']}-{digest[:16]}" or page['bytes'] != len(raw)):
        raise ValueError('Public render streams differ from journal')
    values, summaries = _values(root, profile, inputs)
    return _view(streams, values, raw, page['key'], summaries,
                 log_settings=profile[post.OPTION] in (post.HELM_LOG_POLICY, *post.HELM_RECHECK_POLICIES))


def project(record, result, profile, root, directory, *, inputs=None):
    """Project only a successful, verified, *paged* automatic action. Keep raw data addressable."""
    page = record.get('public_log_page')
    if page is None or profile.get(post.OPTION) not in post.HELM_POLICIES:
        return result
    receipt = result['public_execution_receipt']
    if (result.get('returncode') != 0 or receipt['execution_status'] != 'EXECUTION_PASS' or receipt['process_status'] != 'EXECUTION_PASS'
            or receipt['independent_semantic_evaluation'] != 'NOT_RUN'
            or receipt['snapshot_id'] != record['literal']['candidate_snapshot']):
        return result
    try:
        view = _bound_view(record, page, profile, root, directory, inputs, 'automatic_public_output')
    except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError, RecursionError, yaml.YAMLError):
        record['helm_view'] = 'ORIGINAL_LOG'
        return result
    record['helm_view'] = 'TWO_RENDERS'
    record['public_log_view'] = view
    return {**result, 'output': view}


def project_recheck(record, result, profile, root, directory, *, source, source_root, inputs=None):
    """Use the current explicit check's own streams. Keep its original first page on uncertainty."""
    if profile.get(post.OPTION) not in post.HELM_RECHECK_POLICIES or 'public_log_page' not in record:
        return result
    from contractedge.graph_repair.harness.post_edit_public import START
    from contractedge.source.snapshot import compute_snapshot

    try:
        verify_profile(profile)
        receipt = result['public_execution_receipt']
        snapshot = receipt['snapshot_id']
        page = record['public_log_page']
        feedback = record['public_feedback']
        note = feedback['note']
        if (record['command'].strip() != 'ce-public' or 'literal' in record
                or 'automatic_public_output' in record
                or type(result['returncode']) is not int or result['returncode'] != 0
                or record['public_execution_receipt'] != receipt
                or receipt['execution_status'] != 'EXECUTION_PASS' or receipt['process_status'] != 'EXECUTION_PASS'
                or receipt['independent_semantic_evaluation'] != 'NOT_RUN'
                or note != result['public_feedback_note'] or note['action'] != record['sequence']
                or note['status'] != 'EXECUTED_ONLY' or note['snapshot'] != snapshot
                or not re.fullmatch('[0-9a-f]{64}', source)
                or page['source'] != source or feedback['source_sha256'] != source
                or directory.is_symlink() or record['public_observation'] != str(directory / 'observation.json')):
            return result
        # record_explicit ran while the original launcher result was in hand.
        # Recheck the snapshot after the writer's pause/resume transition.
        data = _read(directory / 'observation.json')
        binding = json.loads(_read(directory / 'explicit-complete.json'))
        expected = {
            'check_identity': sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest(),
            'snapshot_id': snapshot, 'observation_sha256': sha256(data).hexdigest(),
            'start_sha256': sha256(_read(directory / START)).hexdigest(),
        }
        if (type(binding) is not dict or not isinstance(binding.get('utc'), str)
                or binding != {**expected, 'utc': binding['utc']}):
            return result
        observation = json.loads(data)
        if (observation['schema_version'] != 'ce.public_observation.v1'
                or observation['case_id'] != profile['case']['id'] or observation['snapshot_id'] != snapshot
                or observation['launcher']['timed_out'] is not False or observation['launcher']['returncode'] != 0
                or observation['status'] != 'EXECUTION_PASS' or observation['process_status'] != 'EXECUTION_PASS'
                or observation['source_unchanged_by_public_build'] is not True
                or observation['runtime_cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
                or observation['hidden_semantic_evaluation'] != 'NOT_RUN'
                or compute_snapshot(source_root).snapshot_id != snapshot):
            return result
        view = _bound_view(record, page, profile, root, directory, inputs, 'output')
    except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError, RecursionError, yaml.YAMLError):
        return result
    record.update(helm_view='TWO_RENDERS', model_output=view, public_log_view=view)
    return {**result, 'output': view}
