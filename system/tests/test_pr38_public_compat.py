import json
import subprocess

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_entry, common_runtime


def bundle(tmp_path, files):
    for name, body in files.items():
        (tmp_path / name).write_bytes(body)
    return {'files': list(files), 'file_sha256': {n: file_sha(tmp_path/n) for n in files}}


def test_checked_public_inputs_keep_legacy_text_and_bind_inline_task(tmp_path):
    files = {
        'requirement.md': b'Preserve this.\r\nKeep this too.\r\n',
        'environment.json': b'{"network":"none"}\n',
        'task.yaml': b'requirement: Render two public examples.\nexecution_config: environment.json\n',
    }
    manifest = bundle(tmp_path, files)
    legacy = {'requirement_file':'requirement.md','environment_file':'environment.json'}
    result = common_entry.public_requirements(tmp_path, manifest, legacy)
    assert result == ('requirement.md', 'Preserve this.\nKeep this too.\n', files['requirement.md'])
    inline = {'requirement':'Render two public examples.','execution_config':'environment.json'}
    assert common_entry.public_requirements(tmp_path, manifest, inline) == (
        'task.yaml',inline['requirement'],files['task.yaml'])
    (tmp_path/'task.yaml').write_text('requirement: changed')
    with pytest.raises(ValueError,match='hash mismatch'):
        common_entry.public_requirements(tmp_path, manifest, inline)


@pytest.mark.parametrize('code,message,fallback',[
    (127, 'exec: "python3": executable file not found in $PATH', True),
    (126, 'exec: "python3": permission denied', False),
    (127, 'Error response from daemon: No such container', False),
    (1, 'exec: "python3": executable file not found in $PATH', False),
])
def test_platform_fallback_requires_exact_missing_executable(tmp_path, code, message, fallback):
    env = object.__new__(common_runtime.CommonEnvironment)
    env.container_id = 'container'
    env.out = tmp_path
    seen = []

    def docker(*args, **kwargs):
        seen.append(args)
        if args[2] == 'python3':
            raise subprocess.CalledProcessError(code, args, stderr=message)
        assert args[2:4] == ('sh','-c')
        return 'Linux\nnode\nrelease\nversion\nx86_64\n'

    env.docker = docker
    if fallback:
        info = env.probe_platform(32)
        assert info == dict(system='Linux',node='node',release='release',version='version',machine='x86_64',processor='')
        assert json.loads((tmp_path/'container_platform_probe.json').read_bytes())['source']=='uname'
        assert len(seen)==2
    else:
        with pytest.raises(subprocess.CalledProcessError):
            env.probe_platform(32)
        assert len(seen)==1


def test_python_platform_preserves_existing_receipt(tmp_path):
    env = object.__new__(common_runtime.CommonEnvironment)
    env.container_id = 'test'
    env.out = tmp_path
    expected = dict(system='Linux',node='node',release='ver',version='tag',machine='x86_64',processor='')
    env.docker = lambda *args, **kw: json.dumps(expected)
    assert env.probe_platform(22)==expected
    assert not (tmp_path/'container_platform_probe.json').exists()


def test_helm_image_is_resolved_by_exact_content_not_tag(monkeypatch):
    from contractedge.execution import published_helm
    digest = 'sha256:' + 'a'*64
    seen = []

    def inspect(argv, **kwargs):
        seen.append(argv[-1])
        return digest + '\n'

    monkeypatch.setattr(published_helm.subprocess, 'check_output', inspect)
    assert published_helm.image_reference('contractedge/r1-helm-cli:label@'+digest)==digest
    assert seen==[digest]
    with pytest.raises(ValueError, match='identity'):
        published_helm.image_reference('contractedge/r1-helm-cli@sha256:'+'b'*64)


def test_registered_helm_route_keeps_both_published_commands():
    from contractedge.execution import published_helm
    runtime={'schema_version':'contractedge.public_execution.v1','platform':'linux/amd64',
             'network':'none','runtime_image':'alpine/helm@sha256:'+'c'*64,
             'scenarios':[{'name':'trigger','argv':['template','ct','/work/chart']},
                          {'name':'control','argv':['template','ct','/work/chart']}]}
    published_helm.validate(runtime)
    with pytest.raises(ValueError, match='scenarios'):
        published_helm.validate({**runtime,'scenarios':runtime['scenarios'][:1]})
    with pytest.raises(ValueError, match='read-only'):
        published_helm.validate({**runtime,'public_mounts':[{'writable':True}]})


def test_platform_handles_real_docker_missing_binary_on_stdout(tmp_path):
    env = object.__new__(common_runtime.CommonEnvironment)
    env.container_id = 'container'
    env.out = tmp_path
    raw = ('OCI runtime exec failed: exec failed: unable to start container process: '
           'exec: "python3": executable file not found in $PATH\r\n')

    def docker(*args, **kwargs):
        if args[2]=='python3':
            raise subprocess.CalledProcessError(127,args,output=raw,stderr='')
        return 'Linux\nnode\nrelease\nversion\nx86_64\n'

    env.docker=docker
    assert env.probe_platform(32)['machine']=='x86_64'
