"""Baseline rerun standard v3: limits, cache-aware money, usage anchor, prompts, timeouts."""
import copy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from contractedge.graph_repair.harness import rerun_standard
from contractedge.model.money import MoneyBudget

TEMPLATE = Path(__file__).with_name('livesweagent.fixture.yaml')


def test_interpreter_caches_are_redirected_out_of_the_workspace(tmp_path):
    for value in rerun_standard.PYTHON_ENV.values():
        target = value.split('=')[-1]
        assert target.startswith(rerun_standard.CACHE_MOUNT + '/')
        assert target.split('/')[2] in rerun_standard.CACHE_DIRS
    # The R3-KOPF-726 command: py_compile ignores PYTHONDONTWRITEBYTECODE but
    # honours the cache prefix.
    work, cache = tmp_path / 'testbed', tmp_path / 'pycache'
    (work / 'pkg').mkdir(parents=True)
    (work / 'pkg' / 'mod.py').write_text('x = 1\n')
    import os
    import sys
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPYCACHEPREFIX': str(cache)}
    subprocess.run([sys.executable, '-m', 'py_compile', 'pkg/mod.py'], cwd=work, env=env, check=True)
    assert not list(work.rglob('*.pyc')) and list(cache.rglob('mod.*.pyc'))


def elf(kind, *, entry=0):
    import struct
    header = b'\x7fELF' + bytes([2, 1, 1]) + bytes(9)
    header += struct.pack('<HHIQQQIHHHHHH', kind, 62, 1, entry, 64, 0, 0, 64, 56, 1, 0, 0, 0)
    return header + struct.pack('<IIQQQQQQ', 1, 5, 0, 0, 0, 120, 120, 4096)


def test_shared_object_rule_accepts_only_elf_shared_objects(tmp_path):
    from contractedge.graph_repair.harness.common_entry import native_shared_object
    cases = {'plugin.so': (elf(3), 0o644, True), 'exec': (elf(2, entry=0x400000), 0o755, False),
             'text.so': (b'not an elf ' * 20, 0o644, False), 'suid.so': (elf(3), 0o4755, False)}
    for name, (body, mode, expected) in cases.items():
        path = tmp_path / name
        path.write_bytes(body)
        path.chmod(mode)
        assert native_shared_object(path, path.stat()) is expected, name


def test_shared_object_rule_is_opt_in_for_the_standard():
    import inspect
    from contractedge.graph_repair.harness import common_entry
    assert inspect.signature(common_entry.seal).parameters['shared_objects'].default is False
    assert inspect.signature(common_entry.quarantine_patch_extras).parameters['shared_objects'].default is False
    source = inspect.getsource(common_entry.run)
    assert "if rerun_standard.enabled(profile):\n                            seal_options['shared_objects'] = True" in source


def standard_profile():
    profile = {'model': {}, 'tools': {'public_seconds': 600, 'shell_seconds': 120},
               'resources': {'cpus': 1, 'memory_bytes': 1, 'pids': 1}}
    return rerun_standard.apply(profile, usage_kind='PROVIDER_REPORTED')


def test_apply_replaces_every_december_limit():
    profile = standard_profile()
    rerun_standard.validate(profile)
    assert profile['budget'] == {'calls': 250, 'tokens': 10_000_000, 'wall_seconds': 3600,
                                 'finalization_seconds': 180}
    assert profile['model']['request_seconds'] == 300 and profile['model']['thinking'] == 'disabled'
    assert profile['request_capacity']['context_limit'] == 1_048_576
    assert profile['request_capacity']['wire_limit_bytes'] == 16 * 1024 ** 2
    assert profile['tools'] == {'public_seconds': 600, 'shell_seconds': 300}
    assert profile['resources']['memory_bytes'] == 4 * 1024 ** 3


@pytest.mark.parametrize('path, value', [
    (('budget', 'calls'), 24), (('budget', 'tokens'), 1_600_000), (('budget', 'wall_seconds'), 1800),
    (('model', 'request_seconds'), 120), (('request_capacity', 'context_limit'), 102400),
    (('tools', 'shell_seconds'), 120), (('pricing', 'limit_cny'), '7.20'), (('resources', 'cpus'), 1),
])
def test_validate_rejects_december_values(path, value):
    profile = standard_profile()
    profile[path[0]][path[1]] = value
    with pytest.raises(ValueError):
        rerun_standard.validate(profile)


def test_validate_allows_only_the_registered_long_limit():
    profile = standard_profile()
    profile['budget'] = rerun_standard.budget(7200)
    rerun_standard.validate(profile)
    with pytest.raises(ValueError):
        rerun_standard.budget(5400)


@pytest.mark.parametrize('arm', [None, 'BASELINE'])
def test_validate_rejects_research_settings_outside_a_research_slot(arm):
    profile = standard_profile()
    if arm:
        profile['fusion_pair'] = {'arm': arm}
    for key in ('m2', 'research_investigation', 'post_edit_public_validation'):
        changed = copy.deepcopy(profile)
        changed[key] = {}
        with pytest.raises(ValueError):
            rerun_standard.validate(changed)


def test_validate_accepts_research_settings_in_an_ordered_research_slot():
    profile = standard_profile()
    profile.update(fusion_pair={'arm': 'RESEARCH'}, research={}, research_fusion={}, m2={},
                   research_investigation='investigation-window-v3')
    rerun_standard.validate(profile)
    profile['action_budget_diagnostic'] = 'x'
    with pytest.raises(ValueError):
        rerun_standard.validate(profile)


@pytest.mark.parametrize('arm', ['BASELINE', 'RESEARCH'])
def test_ordered_go_slots_require_the_pinned_go_shell(arm):
    profile = standard_profile()
    profile.update(fusion_pair={'arm': arm}, method_image=rerun_standard.GO_METHOD_IMAGE)
    with pytest.raises(ValueError, match='Go shell'):
        rerun_standard.validate(profile)
    profile['tools']['shell_environment'] = rerun_standard.GO_SHELL_ENVIRONMENT
    rerun_standard.validate(profile)
    # A standalone single slot keeps the upstream login shell.
    del profile['fusion_pair'], profile['tools']['shell_environment']
    rerun_standard.validate(profile)


def test_go_constants_match_the_shared_runtime():
    common_runtime = pytest.importorskip('contractedge.graph_repair.harness.common_runtime')
    assert rerun_standard.GO_METHOD_IMAGE == common_runtime.GO_METHOD_IMAGE
    assert rerun_standard.GO_SHELL_ENVIRONMENT == common_runtime.GO_SHELL_ENVIRONMENT


def money(tmp_path, cache=True):
    return MoneyBudget(tmp_path / 'money.json', limit_cny='10.00', model='deepseek-flash',
                       input_cny_per_million='2', output_cny_per_million='8',
                       cache_hit_cny_per_million='0.04' if cache else None)


def test_cache_hits_settle_at_their_own_rate(tmp_path):
    ledger = money(tmp_path)
    call = ledger.reserve('deepseek-flash', 1_001_024, 8192)
    ledger.settle(call, {'prompt_tokens': 1_000_000, 'completion_tokens': 1000,
                         'prompt_cache_hit_tokens': 900_000, 'prompt_cache_miss_tokens': 100_000})
    # 0.9M * 0.04 + 0.1M * 2 + 1000 * 8 / 1M = 0.036 + 0.2 + 0.008
    assert ledger.summary()['committed_micro_cny'] == 244_000


def test_inconsistent_cache_split_uses_the_miss_rate(tmp_path):
    ledger = money(tmp_path)
    call = ledger.reserve('deepseek-flash', 1_001_024, 8192)
    ledger.settle(call, {'prompt_tokens': 1_000_000, 'completion_tokens': 0,
                         'prompt_cache_hit_tokens': 900_000, 'prompt_cache_miss_tokens': 1})
    assert ledger.summary()['committed_micro_cny'] == 2_000_000


def test_historical_ledger_settings_are_unchanged(tmp_path):
    ledger = money(tmp_path, cache=False)
    assert 'cache_hit_cny_per_million' not in ledger.settings
    call = ledger.reserve('deepseek-flash', 1024, 0)
    ledger.settle(call, {'prompt_tokens': 1000, 'completion_tokens': 0,
                         'prompt_cache_hit_tokens': 1000, 'prompt_cache_miss_tokens': 0})
    assert ledger.summary()['committed_micro_cny'] == 2000


def test_usage_anchored_estimate_only_for_append_only_conversations():
    common_model = pytest.importorskip('contractedge.graph_repair.harness.common_model')
    LiveModel = common_model.LiveModel
    first = ({'role': 'system', 'content': 's' * 100}, {'role': 'user', 'content': 'u' * 100})
    model = SimpleNamespace(anchor=(first, 'reply', 5000), MESSAGE_OVERHEAD_TOKENS=16)
    appended = first + ({'role': 'assistant', 'content': 'reply'}, {'role': 'user', 'content': 'o' * 40})
    estimate, method = LiveModel.anchored_estimate(model, SimpleNamespace(messages=appended))
    assert (estimate, method) == (5000 + 40 + 16, 'USAGE_ANCHORED')
    rewritten = ({'role': 'system', 'content': 'x'},) + appended[1:]
    estimate, method = LiveModel.anchored_estimate(model, SimpleNamespace(messages=rewritten))
    assert method == 'FULL_BYTE_BOUND' and estimate == 1 + 100 + 5 + 40 + 4 * 16
    model.anchor = None
    assert LiveModel.anchored_estimate(model, SimpleNamespace(messages=first))[1] == 'FULL_BYTE_BOUND'


def test_published_build_route_keeps_live_tool_creation():
    yaml = pytest.importorskip('yaml')
    from contractedge.graph_repair.prompts.build import PUBLISHED_BUILD_WORKFLOW, published_build_config
    agent = yaml.safe_load(TEMPLATE.read_text())['agent']
    kept = published_build_config(copy.deepcopy(agent), keep_live_tools=True)
    removed = published_build_config(copy.deepcopy(agent))
    assert '## Creating your own tools' in kept['instance_template']
    assert PUBLISHED_BUILD_WORKFLOW in kept['instance_template']
    assert kept['action_observation_template'] == agent['action_observation_template']
    assert '## Creating your own tools' not in removed['instance_template']


def timed_out_environment(monkeypatch, *, standard):
    common_runtime = pytest.importorskip('contractedge.graph_repair.harness.common_runtime')
    env = common_runtime.CommonEnvironment.__new__(common_runtime.CommonEnvironment)
    calls = []
    env.__dict__.update(accepting=True, tool_count=0, public_seconds=600, action_deadline=float('inf'),
                        source_reader=None, literal_policy=None, candidate_paused=False, candidate_checks=None,
                        rerun_standard=standard, container_id='c' * 64, out=Path('.'), post_edit_public=None,
                        config=SimpleNamespace(timeout=300), main_pid=7 if standard else None,
                        shell_policy=None)
    monkeypatch.setattr(common_runtime, 'append_jsonl', lambda path, record: calls.append(('log', record)))
    monkeypatch.setattr(env, 'docker', lambda *args, **kw: calls.append(('docker', args)) or '', raising=False)

    def expire(self, command, cwd='', *, timeout=None):
        raise subprocess.TimeoutExpired(command, timeout, output=b'partial')
    monkeypatch.setattr(common_runtime.DockerEnvironment, 'execute', expire)
    return common_runtime, env, calls


def test_standard_timeout_kills_the_command_and_keeps_dispatch_open(monkeypatch):
    common_runtime, env, calls = timed_out_environment(monkeypatch, standard=True)
    with pytest.raises(subprocess.TimeoutExpired):
        env.execute('sleep 1000')
    assert env.accepting
    kills = [args[-1] for kind, args in calls if kind == 'docker' and args[0] == 'exec' and 'kill -KILL' in args[-1]]
    # docker-init (PID 1), the resident sleep and the killing shell are spared.
    assert len(kills) == 1 and '[ "$p" = 1 ]' in kills[0] and '[ "$p" = 7 ]' in kills[0] and '"$$"' in kills[0]
    assert [record['status'] for kind, record in calls if kind == 'log'] == ['TOOL_TIMEOUT_CONTINUED']


def test_standard_timeout_without_resident_identity_closes_dispatch(monkeypatch):
    common_runtime, env, calls = timed_out_environment(monkeypatch, standard=True)
    env.main_pid = None
    with pytest.raises(common_runtime.ToolStop):
        env.execute('sleep 1000')
    assert not env.accepting


def test_december_timeout_still_closes_dispatch(monkeypatch):
    common_runtime, env, calls = timed_out_environment(monkeypatch, standard=False)
    with pytest.raises(common_runtime.ToolStop):
        env.execute('sleep 1000')
    assert not env.accepting


def test_selection_opt_in_is_exact_and_serial_only():
    assert rerun_standard.selection_enabled({'mode': 'baseline', 'units': []}) is False
    assert rerun_standard.selection_enabled({'mode': 'baseline', rerun_standard.FIELD: rerun_standard.VERSION})
    assert rerun_standard.selection_enabled({'mode': 'research', rerun_standard.FIELD: rerun_standard.VERSION})
    for bad in ({'mode': 'baseline', rerun_standard.FIELD: 'other'},
                {'mode': 'pairs', rerun_standard.FIELD: rerun_standard.VERSION},
                {'mode': 'baseline', rerun_standard.FIELD: rerun_standard.VERSION, 'calls_per_arm': 24}):
        with pytest.raises(ValueError):
            rerun_standard.selection_enabled(bad)


def test_round_limits_keep_december_values_and_scale_the_standard():
    assert rerun_standard.round_limits(False, 2) == {
        'calls_per_arm': 24, 'reservation_micro_cny': 300_000, 'arm_micro_cny': 7_200_000,
        'total_calls': 48, 'total_micro_cny': 14_400_000, 'scores': 2}
    assert rerun_standard.round_limits(True, 2) == {
        'calls_per_arm': 250, 'reservation_micro_cny': 10_000_000, 'arm_micro_cny': 10_000_000,
        'total_calls': 500, 'total_micro_cny': 20_000_000, 'scores': 2}


def test_arm_ledger_bounds_follow_the_profile():
    december = {'budget': {'calls': 24}}
    standard = standard_profile()
    fifty = [{'charged_micro_cny': 10_000}] * 50
    assert not rerun_standard.check_arm_ledger(december, fifty)
    assert rerun_standard.check_arm_ledger(standard, fifty)
    assert not rerun_standard.check_arm_ledger(standard, [{'charged_micro_cny': 10_000_001}])
    assert not rerun_standard.check_arm_ledger(december, [{'charged_micro_cny': 300_001}])


def ordered_baseline_profile():
    profile = standard_profile()
    profile['fusion_pair'] = {'arm': 'BASELINE', 'manifest': 'resources.json', 'sha256': 'a' * 64,
                              'implementation_sha256': 'b' * 64}
    profile['shared_public'] = {'kind': 'published-bridge', 'environment_sha256': 'c' * 64, 'scenario': 's'}
    return profile


def test_paid_validation_accepts_the_ordinary_arm_of_an_ordered_round():
    common_paid = pytest.importorskip('contractedge.graph_repair.harness.common_paid')
    common_paid.validate_profile(ordered_baseline_profile())


def ordered_research_profile():
    profile = ordered_baseline_profile()
    profile['fusion_pair']['arm'] = 'RESEARCH'
    profile.update(research={'editing': 'literal-c'}, research_fusion={'kind': 'literal-c-c2-reducer-v1'})
    return profile


def test_paid_validation_accepts_the_research_arm_of_an_ordered_round():
    common_paid = pytest.importorskip('contractedge.graph_repair.harness.common_paid')
    common_paid.validate_profile(ordered_research_profile())


@pytest.mark.parametrize('change', [
    lambda p: p.pop('research_fusion'),
    lambda p: p['fusion_pair'].update(arm='TREATMENT'),
    lambda p: p.update(post_edit_public_pair='post-edit-public-locator-pair-v1'),
    lambda p: p['budget'].update(calls=24),
])
def test_paid_validation_refuses_incomplete_research_arms(change):
    common_paid = pytest.importorskip('contractedge.graph_repair.harness.common_paid')
    profile = ordered_research_profile()
    change(profile)
    with pytest.raises(ValueError):
        common_paid.validate_profile(profile)


@pytest.mark.parametrize('change', [
    lambda p: p['fusion_pair'].update(arm='RESEARCH'),
    lambda p: p.update(research={'editing': 'native-shell'}),
    lambda p: p.update(ordinary_batch={'manifest': 'x', 'sha256': 'a' * 64}),
    lambda p: p['fusion_pair'].update(sha256='short'),
    lambda p: p['budget'].update(calls=24),
])
def test_paid_validation_refuses_other_ordered_arms_and_limits(change):
    common_paid = pytest.importorskip('contractedge.graph_repair.harness.common_paid')
    profile = ordered_baseline_profile()
    change(profile)
    with pytest.raises(ValueError):
        common_paid.validate_profile(profile)
