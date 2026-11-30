"""`--variant` on the common Live entry: the default must stay byte-identical to the frozen Live-equivalent run.

Expected digests were computed on the unmodified clean-baseline commit e9abe0e (before this change):
- dumps(variant('live-equivalent'))                                  -> VARIANT_DUMPS_SHA256
- agent_config(livesweagent.fixture.yaml, variant('live-equivalent')) -> AGENT_CONFIG_SHA256
"""
import hashlib
import itertools
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip('minisweagent')

from contractedge.graph_repair.config import VARIANTS, dumps, variant  # noqa: E402
from contractedge.graph_repair.harness import common_entry  # noqa: E402
from contractedge.graph_repair.prompts.build import agent_config  # noqa: E402

FIXTURE = Path(__file__).with_name('livesweagent.fixture.yaml')
LIVE_YAML_SHA256 = 'fb7d55796071a7652b7a4bb796e218e1074df3e02788aef576573c46d7846b0e'
VARIANT_DUMPS_SHA256 = 'fa0b6350e13214a86939c1bc17dedeeeae22fd05a897b7e2818f0101242ff392'
AGENT_CONFIG_SHA256 = '08e6a213f7e114788ff680794f7fd13cf35e1bf5b2c70088b796614cae0f3d0a'
REQUIRED = ['--profile', 'p.json', '--public', 'pub', '--tools', 'tools', '--live-yaml', 'live.yaml',
            '--out', 'out', '--endpoint', 'http://127.0.0.1:9/v1']


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parsed(monkeypatch, argv):
    seen = {}
    monkeypatch.setattr(common_entry, 'run', lambda args: seen.setdefault('args', args) and 0)
    saved = dict(os.environ)          # main() rewrites GIT_* variables for the published tools
    try:
        assert common_entry.main(argv) == 0
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return seen['args']


def test_cli_default_is_live_equivalent(monkeypatch):
    assert common_entry.DEFAULT_VARIANT == 'live-equivalent'
    assert parsed(monkeypatch, REQUIRED).variant == 'live-equivalent'


def test_cli_accepts_registered_and_rejects_unknown(monkeypatch):
    for name in sorted(VARIANTS):
        assert parsed(monkeypatch, REQUIRED + ['--variant', name]).variant == name
    with pytest.raises(SystemExit):
        parsed(monkeypatch, REQUIRED + ['--variant', 'not-a-variant'])


def test_default_variant_and_model_config_bytes_unchanged():
    assert sha(FIXTURE.read_text()) == LIVE_YAML_SHA256
    selected = variant(common_entry.DEFAULT_VARIANT)
    assert sha(dumps(selected)) == VARIANT_DUMPS_SHA256
    config = agent_config(FIXTURE.read_text(), selected)
    assert sha(json.dumps(config, sort_keys=True, default=str)) == AGENT_CONFIG_SHA256


_RUNS = itertools.count()


class _StopRunner:
    def __init__(self, *args, **kwargs):
        pass


def _identity_for(monkeypatch, tmp_path, variant_arg):
    """Run the entry up to the identity record, then stop at the Docker check (no container, no model)."""
    tools, public = tmp_path / 'tools', tmp_path / 'public'
    tools.mkdir(exist_ok=True)
    public.mkdir(exist_ok=True)
    req = tmp_path / 'requirement.txt'
    req.write_text('requirement')
    env = tmp_path / 'environment.json'
    env.write_text('{}')
    profile = {'budget': {'wall_seconds': 1800, 'finalization_seconds': 90}, 'case': {'id': 'C1', 'task_manifest_sha256': 'm', 'source_sha256': 's'},
               'live_yaml_sha256': 'L', 'tools_sha256': 'T'}
    monkeypatch.setattr(common_entry.minisweagent, '__version__', '1.17.5')
    monkeypatch.setattr(common_entry, 'load_profile', lambda path: profile)
    monkeypatch.setattr(common_entry, 'file_sha', lambda path: 'L')
    monkeypatch.setattr(common_entry, 'tool_identity', lambda root: 'T')
    monkeypatch.setattr(common_entry, 'public_task', lambda root, cid: (
        {'task_manifest_sha256': 'm', 'source_sha256': 's'}, tmp_path,
        {'requirement_file': 'requirement.txt', 'environment_file': 'environment.json'}, {'file_sha256': {}}))
    monkeypatch.setattr(common_entry, 'checked_public_file', lambda d, m, rel: tmp_path / rel)
    monkeypatch.setattr(common_entry, 'editable_policy', lambda task, inputs: {'allowed_paths': ['a'], 'forbidden_paths': []})
    monkeypatch.setattr(common_entry, 'BenchmarkPublicRunner', _StopRunner)

    def stop(deadline):
        raise RuntimeError('stop before Docker')
    monkeypatch.setattr(common_entry, 'docker_local', stop)
    out = tmp_path / f'out-{variant_arg or "default"}-{next(_RUNS)}'
    args = SimpleNamespace(profile=tmp_path / 'p.json', public=public, tools=tools, live_yaml=FIXTURE, out=out,
                           endpoint='http://127.0.0.1:9/v1')
    if variant_arg is not None:
        args.variant = variant_arg
    assert common_entry.run(args) == 2
    result = json.loads((out / 'result.json').read_text())
    assert result['real_provider_called'] is False and 'stop before Docker' in result['detail']
    return json.loads((out / 'identity.json').read_text())['variant']


def test_identity_variant_default_matches_frozen_live_equivalent(monkeypatch, tmp_path):
    frozen = variant('live-equivalent').to_json()
    assert _identity_for(monkeypatch, tmp_path, None) == frozen          # Namespace without the new field
    assert _identity_for(monkeypatch, tmp_path, 'live-equivalent') == frozen
    assert sha(json.dumps(_identity_for(monkeypatch, tmp_path, 'live-equivalent'), sort_keys=True)) == VARIANT_DUMPS_SHA256


def test_identity_records_selected_non_default_variant(monkeypatch, tmp_path):
    assert _identity_for(monkeypatch, tmp_path, 'submit-only') == variant('submit-only').to_json()
