"""Identity-pinned public registrations for the five tracks of GitHub main."""
import hashlib
import json
from pathlib import PurePosixPath
import re

from contractedge.dataset.benchmark import checked_public_file, editable_policy, file_sha, public_task

from contractedge.execution import published_native

from assets import HERE, read

INDEX = HERE / 'main140_cases.json'
SCORE_LOCK = HERE / 'main140_score_locks.json'
NATIVE_TOOLS = HERE / 'main140_dedicated_tools.json'


def case_index():
    return read(INDEX)['cases']


def case_ids():
    return sorted(set(case_index()) | read(HERE / 'cases.json').keys())


def member_wire(case_id, registered):
    row = {'case_id': case_id, 'primary_class': registered['track'],
           'task_path': 'task', 'task_manifest_sha256': registered['task_manifest_sha256'],
           'source_sha256': registered['source_sha256']}
    return (json.dumps(row, sort_keys=True, separators=(',', ':')) + '\n').encode()


def supplementary_case(root, case_id):
    entry = case_index()[case_id]
    route_kind = {'generic:build:1': 'published-build', 'generic:bridge:1': 'published-bridge'}.get(entry['route'])
    if entry['route'].startswith('dedicated:'):
        route_kind = 'published-dedicated'
    if route_kind is None:
        raise ValueError(f"{case_id}: no common release adapter for {entry['route']}")
    public = root / 'benchmarks' / case_id
    wire = member_wire(case_id, entry)
    if (public / 'manifest.jsonl').read_bytes() != wire:
        raise ValueError('Public member does not match the pinned main case')
    row, directory, task, manifest = public_task(public, case_id)
    if route_kind == 'published-dedicated':
        environment_file, runtime = published_native.checked_contract(directory, manifest, task)
        tools = read(NATIVE_TOOLS)[case_id]
        runner = published_native.verify_tools(
            HERE/'public-tools', task, case_id, tools['runner_manifest_sha256'])
        if runner.as_posix() != tools['runner'] or not editable_policy(task, runtime)['allowed_paths']:
            raise ValueError('Native runner or public edit policy differs from its registration')
        scenario = runner.parts[2]
    else:
        environment_file = checked_public_file(directory, manifest, 'environment.json')
        runtime = read(environment_file)
        scenarios = runtime.get('scenarios', [])
        if (len(scenarios) != 1 or runtime.get('platform') != 'linux/amd64' or runtime.get('network') != 'none'
                or runtime.get('schema_version') != 'contractedge.public_execution.v1'
                or task.get('public_self_check_runner')
                or not runtime.get('runtime_image', '').rsplit('@', 1)[-1].startswith('sha256:')
                or not editable_policy(task, runtime)['allowed_paths']):
            raise ValueError('Unqualified shared public execution or edit policy')
        argv = scenarios[0]['argv']
        script = PurePosixPath(argv[1]) if len(argv) >= 2 else PurePosixPath('.')
        expected = 'build.sh' if route_kind == 'published-build' else 'run.sh'
        tail = argv[2:]
        if tail and (route_kind != 'published-build' or len(tail) != 1
                     or not re.fullmatch(r'\./(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*',
                                         tail[0])):
            raise ValueError('Scenario has an unsupported package argument')
        mounts = runtime.get('public_mounts', [])
        if any(mount.get('writable')
               or manifest['file_sha256'].get(mount['archive']) != mount['sha256']
               for mount in mounts):
            raise ValueError('The shared runner requires its declared read-only archives')
        if (len(argv) < 2 or argv[0] != 'sh' or script.name != expected
                or script.as_posix() != argv[1] or script.parent.as_posix() not in {m['target'] for m in mounts}
                or '..' in script.parts or not script.is_relative_to('/work/.contractedge-deps')):
            raise ValueError('Scenario is outside the registered public script mount')
        scenario = scenarios[0]['name']
    data = read(HERE / 'cases.json')['RW-TEMPO-6435']
    profiles = data['profiles']
    # For the adopted pair, both arms share the same public provenance and the
    # same method shell. The public runner uses the benchmark's own image.
    case = {'dataset_main': read(INDEX)['dataset_commit'], 'dataset_release': entry['release'],
            'id': case_id, 'case_version': entry['release'],
            'public_manifest_sha256': hashlib.sha256(wire).hexdigest(),
            'task_manifest_sha256': row['task_manifest_sha256'], 'source_sha256': row['source_sha256']}
    route = {'kind': route_kind, 'environment_sha256': file_sha(environment_file),
             'scenario': scenario}
    for profile in profiles.values():
        profile.update(case=dict(case), shared_public=dict(route),
                       tools={**profile['tools'], 'public_seconds': min(
                           int(runtime.get('timeout_seconds',profile['tools']['public_seconds'])),3420)})
        if route_kind == 'published-dedicated':
            profile['shared_public']['native_tools_sha256'] = tools['runner_manifest_sha256']
    locked = read(SCORE_LOCK).get(case_id, {})
    if 'case_version' in locked:
        for profile in profiles.values():
            profile['case']['case_version'] = locked['case_version']
    # The trusted score lock supplies reviewed phase floors for formal use.
    # Local qualification's independent resource checks remain in force.
    return {**locked, 'profiles': profiles, 'public_runtime': runtime}, public
