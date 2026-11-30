"""Common entry: R3 v3.3 file layout unchanged, R1 v4.2 inline layout supported; runtime CPU-quota
degradation is explicit and the python3-free platform probe only triggers when python3 is absent."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

pytest.importorskip('minisweagent')

from contractedge.graph_repair.harness import common_entry, common_runtime  # noqa: E402


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def task_dir(tmp_path, files):
    d = tmp_path / 'task'
    d.mkdir()
    for name, text in files.items():
        (d / name).write_text(text)
    manifest = {'files': sorted(files), 'file_sha256': {n: sha(d / n) for n in files}}
    return d, manifest


ENV = {'editable_paths': ['chart/templates/*'], 'scenarios': []}


def test_r3_file_layout_reads_exactly_what_the_frozen_entry_read(tmp_path):
    d, m = task_dir(tmp_path, {'requirement.md': 'Fix the chart.\n', 'environment.json': json.dumps(ENV)})
    task = {'requirement_file': 'requirement.md', 'environment_file': 'environment.json'}
    requirement, inputs, layout = common_entry.public_inputs(d, m, task)
    # e9abe0e: checked_public_file(...requirement_file).read_text() / json.loads(...environment_file)
    assert requirement == common_entry.checked_public_file(d, m, 'requirement.md').read_text()
    assert inputs == json.loads(common_entry.checked_public_file(d, m, 'environment.json').read_text())
    assert layout == ('file', 'requirement.md')
    prepared = tmp_path / 'inputs'
    prepared.mkdir()
    (prepared / 'requirement.md').write_text('Fix the chart.\n')
    assert common_entry.prepared_requirement(prepared, layout) == requirement


def test_r1_inline_layout(tmp_path):
    task = {'schema_version': 'contractedge.method_task.v1', 'requirement': 'Render with each values file.',
            'execution_config': 'environment.json'}
    import yaml
    d, m = task_dir(tmp_path, {'task.yaml': yaml.safe_dump(task), 'environment.json': json.dumps(ENV)})
    requirement, inputs, layout = common_entry.public_inputs(d, m, task)
    assert (requirement, inputs, layout) == ('Render with each values file.', ENV, ('inline', 'task.yaml'))
    assert common_entry.editable_policy(task, inputs)['allowed_paths'] == ['chart/templates/*']
    assert common_entry.prepared_requirement(d, layout) == requirement


def test_r1_inline_layout_checks_the_execution_file_hash(tmp_path):
    task = {'requirement': 'r', 'execution_config': 'environment.json'}
    d, m = task_dir(tmp_path, {'environment.json': json.dumps(ENV)})
    (d / 'environment.json').write_text(json.dumps({**ENV, 'editable_paths': ['**']}))
    with pytest.raises(ValueError):
        common_entry.public_inputs(d, m, task)


def test_task_without_any_layout_is_rejected(tmp_path):
    d, m = task_dir(tmp_path, {'environment.json': '{}'})
    with pytest.raises(ValueError):
        common_entry.public_inputs(d, m, {'requirement': 'r'})


# ----------------------------------------------------------------------------- runtime
PROFILE = {'tools': {'public_seconds': 300, 'shell_seconds': 120},
           'resources': {'cpus': 1, 'memory_bytes': 1 << 30, 'pids': 128}}
PLATFORM = {'system': 'Linux', 'node': 'n', 'release': 'r', 'version': 'v', 'machine': 'x86_64', 'processor': ''}


def environment(tmp_path):
    source = tmp_path / 'source'
    (source / '.git').mkdir(parents=True)
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    out = tmp_path / 'out'
    out.mkdir()
    return common_runtime.CommonEnvironment(
        image='sha256:' + 'a' * 64, source=source, inputs=inputs, runner=None, workspace=tmp_path, out=out,
        shell_env={}, profile=PROFILE, action_deadline=1e18, final_deadline=1e18)


def fake_daemon(env, cfs='true', python3=None):
    calls = []
    cid = 'c' * 64

    def docker(*args, deadline, check=True):
        calls.append(list(args))
        if args[0] == 'info':
            return cfs + '\n'
        if args[0] == 'create':
            return cid + '\n'
        if args[0] == 'inspect':
            return json.dumps([{'Image': env.config.image, 'HostConfig': {
                'NetworkMode': 'none', 'Privileged': False, 'ReadonlyRootfs': True,
                'NanoCpus': 1000000000 if '--cpus=1' in args else 0},
                'Mounts': [{'Type': 'bind', 'Destination': t, 'Source': str(p), 'RW': w}
                           for t, (p, w) in env.mounts.items()]}])
        if args[0] == 'exec' and args[2] == 'python3':
            if python3 is not None:
                raise subprocess.CalledProcessError(python3, list(args))
            return json.dumps(PLATFORM)
        if args[0] == 'exec' and args[2] == 'sh':
            return 'Linux\nn\nr\nv\nx86_64\n'
        return ''
    env.docker = docker
    return calls


def test_cpu_quota_supported_keeps_the_frozen_create_arguments(tmp_path):
    env = environment(tmp_path)
    frozen_args = list(env.config.run_args)
    assert '--cpus=1' in frozen_args
    calls = fake_daemon(env, cfs='true')
    assert env.start() == PLATFORM
    create = next(c for c in calls if c[0] == 'create')
    assert create == ['create', '--name', env.name, '--label', 'contractedge.common=' + env.name, '-w', '/testbed',
                      '--entrypoint=/bin/sleep', *frozen_args, env.config.image, 'infinity']
    assert env.limits == {'cpus_requested': '1', 'cpus_enforced': True, 'degradation': None, 'platform_probe': 'python3'}
    assert [c[2] for c in calls if c[0] == 'exec'] == ['python3']


def test_cpu_quota_unavailable_is_omitted_and_recorded(tmp_path):
    env = environment(tmp_path)
    frozen_args = list(env.config.run_args)
    calls = fake_daemon(env, cfs='false')
    env.start()
    create = next(c for c in calls if c[0] == 'create')
    assert '--cpus=1' not in create
    assert [a for a in frozen_args if a != '--cpus=1'] == create[8:-2]
    assert env.limits['cpus_enforced'] is False and 'CPUCfsQuota=false' in env.limits['degradation']
    record = json.loads((env.out / 'container.json').read_text())
    assert record['limits']['cpus_enforced'] is False and record['nano_cpus'] == 0


@pytest.mark.parametrize('code', [126, 127])
def test_platform_probe_falls_back_only_when_python3_is_absent(tmp_path, code):
    env = environment(tmp_path)
    fake_daemon(env, python3=code)
    assert env.start() == PLATFORM
    assert env.limits['platform_probe'] == 'uname'


def test_platform_probe_other_failures_still_fail(tmp_path):
    env = environment(tmp_path)
    fake_daemon(env, python3=1)
    with pytest.raises(subprocess.CalledProcessError):
        env.start()


def test_controller_checkpoints_record_versions_outside_the_workspace(tmp_path):
    env = environment(tmp_path)
    (env.source / 'chart').mkdir()
    (env.source / 'chart' / 'values.yaml').write_text('a: 1\n')
    git_before = sorted(p.name for p in (env.source / '.git').rglob('*'))
    env.checkpoint(0)                                  # Broken baseline
    env.checkpoint(1)                                  # unchanged: no version
    (env.source / 'chart' / 'values.yaml').write_text('a: 2\n')
    env.checkpoint(2)
    (env.source / 'chart' / 'new.yaml').write_text('b: 1\n')
    env.checkpoint(3)
    rows = [json.loads(line) for line in (env.out / 'checkpoints' / 'index.jsonl').read_text().splitlines()]
    assert [r['after_tool'] for r in rows] == [2, 3] and env.checkpoints['count'] == 2 and env.checkpoints['errors'] == 0
    first = (env.out / 'checkpoints' / '0001.patch').read_text()
    assert '-a: 1' in first and '+a: 2' in first and 'new.yaml' not in first
    assert 'new.yaml' in (env.out / 'checkpoints' / '0002.patch').read_text()
    assert sorted(p.name for p in (env.source / '.git').rglob('*')) == git_before


def test_checkpoint_failure_is_recorded_not_raised(tmp_path, monkeypatch):
    env = environment(tmp_path)

    def broken(*args, deadline, bind=True):
        raise subprocess.CalledProcessError(128, ['git'])
    monkeypatch.setattr(env, '_ckpt_git', broken)
    env.checkpoint(1)
    assert env.checkpoints['errors'] == 1 and (env.out / 'checkpoint_errors.jsonl').exists()
