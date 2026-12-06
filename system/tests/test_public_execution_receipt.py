from hashlib import sha256
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest
from minisweagent.agents.default import DefaultAgent

from contractedge.graph_repair.config import variant
from contractedge.graph_repair.harness import common_checks, common_entry, common_runtime, research_fusion
from contractedge.graph_repair.prompts.build import agent_config
from contractedge.source.snapshot import compute_snapshot


SYSTEM = Path(__file__).resolve().parents[1]
FIELD = 'public_execution_feedback'
VERSION = 'public-execution-receipt-v1'
TAG = '<public_execution_receipt>'


def feedback_text(output, profile, *, research=False):
    active = variant('live-equivalent')
    template = (SYSTEM / 'tests/graph_repair/livesweagent.fixture.yaml').read_text()
    settings = agent_config(template, active, formal_live=True)['agent']
    if research:
        settings = research_fusion.prompt_settings(settings, {'allowed_paths': [], 'forbidden_paths': []},
                                                  active=active)
        settings['action_observation_template'] += common_checks.OBSERVATION_TEMPLATE
    stub = SimpleNamespace(get_template_vars=lambda: {})
    return DefaultAgent(stub, stub).render_template(
        common_runtime.public_execution_template(settings['action_observation_template'], profile),
        output=output)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'main.go').write_text('package main\n')
    events = []
    state = SimpleNamespace(status='EXECUTION_PASS', exit_code=0, build=False, invalid=None)

    def observe(workspace, output):
        events.append('observe')
        snapshot = compute_snapshot(workspace)
        excerpt = 'main.go:1:1: undefined: sample'
        build_failure = {
            'snapshot_id': snapshot.snapshot_id, 'operation': 'PRODUCTION_COMPILE',
            'compiler': 'go', 'producer': 'FROZEN_PUBLIC_GO_COMPILER_DIAGNOSTIC_V1',
            'status': 'FAILED', 'stderr_excerpt': excerpt,
            'diagnostic_sha256': sha256(excerpt.encode()).hexdigest(), 'stderr_sha256': 'a'*64,
            'source_locations': [{'path': 'main.go', 'line': 1, 'column': 1,
                                  'file_sha256': snapshot.file_digests['main.go']}],
        }
        receipt = {
            'schema_version': 'ce.public_observation.v1', 'case_id': 'fixture',
            'status': state.status, 'process_status': state.status,
            'snapshot_id': snapshot.snapshot_id,
            'launcher': {'returncode': state.exit_code, 'timed_out': state.invalid == 'timeout'},
            'runtime_cleanup': {'status': 'OWNED_CONTAINERS_CLOSED'},
            'source_unchanged_by_public_build': True, 'hidden_semantic_evaluation': 'NOT_RUN',
            'candidate_build_failures': [build_failure] if state.build else [],
            'private_diagnostic': 'MUST_NOT_APPEAR',
        }
        if state.invalid == 'case':
            receipt['case_id'] = 'another-case'
        if state.invalid == 'false-success':
            receipt['launcher']['returncode'] = 1
        if state.invalid == 'identity':
            receipt['snapshot_id'] = 'b'*64
        if state.invalid == 'unfinished':
            receipt['launcher']['returncode'] = None
        if state.invalid == 'semantic':
            receipt['hidden_semantic_evaluation'] = 'PASS'
        if state.invalid == 'schema':
            receipt['schema_version'] = 'unknown'
        if state.invalid == 'cleanup':
            receipt['runtime_cleanup']['status'] = 'CLEANUP_UNCONFIRMED'
        if state.invalid == 'unrecognized':
            receipt['status'] = receipt['process_status'] = 'PASS'
        (output / 'raw').mkdir(parents=True)
        (output / 'raw/scenario.stdout').write_text('log line\n' * 2000)
        if state.invalid != 'missing':
            logged = {**receipt, 'status': 'EXECUTION_FAILED'} if state.invalid == 'different' else receipt
            (output / 'observation.json').write_text(
                'invalid JSON' if state.invalid == 'json' else json.dumps(logged))
        return receipt

    def make(profile, *, research=False):
        checks = SimpleNamespace(observe=lambda *args: (None, True)) if research else None
        env = common_runtime.CommonEnvironment(
            image='fixture', source=source, inputs=tmp_path, workspace=source,
            runner=SimpleNamespace(observe=observe), out=tmp_path/'live', shell_env={},
            profile={**profile, 'case': {'id': 'fixture'}, 'tools': {'public_seconds': 30, 'shell_seconds': 30},
                     'resources': {'memory_bytes': 1048576, 'cpus': 1, 'pids': 64}},
            action_deadline=time.monotonic()+30, final_deadline=time.monotonic()+60,
            source_writable=not research, candidate_checks=checks,
        )
        env.container_id = 'fixture'
        monkeypatch.setattr(env, 'docker', lambda verb, *args, **keys: events.append(verb))
        env.accepting = True
        return env

    return make, state, events


def read_feedback(text):
    _, separator, body = text.partition(TAG+'\n')
    assert separator, 'Explicit public feedback must carry the execution receipt'
    return json.loads(body.split('\n</public_execution_receipt>', 1)[0])


@pytest.mark.parametrize('research', [False, True])
@pytest.mark.parametrize('status, exit_code, compiler', [
    ('EXECUTION_PASS', 0, False),
    ('EXECUTION_FAILED', 0, True),  # a classified failure survives outer exit zero
    ('EXECUTION_FAILED', 3, False),
    ('INVALID_OBSERVATION', 0, False),
])
def test_explicit_results_survive_clipping_for_both_roles(runtime, research, status, exit_code, compiler):
    make, state, events = runtime
    state.status, state.exit_code, state.build = status, exit_code, compiler
    profile = {FIELD: VERSION}
    env = make(profile, research=research)
    output = env.execute('ce-public')
    original = feedback_text(output, {}, research=research)
    extended = feedback_text(output, profile, research=research)
    assert '<elided_chars>' in original
    assert extended.split(TAG, 1)[0].rstrip() == original.rstrip()
    assert 'MUST_NOT_APPEAR' not in extended
    assert read_feedback(extended) == {
        'execution_status': status, 'process_status': status,
        'snapshot_id': compute_snapshot(env.source).snapshot_id,
        'independent_semantic_evaluation': 'NOT_RUN',
        **({'candidate_build_failure_observed': True} if compiler else {}),
    }
    assert events.count('observe') == 1


@pytest.mark.parametrize('invalid', ['missing', 'json', 'identity', 'unfinished', 'different',
                                     'schema', 'semantic', 'unrecognized', 'timeout', 'cleanup',
                                     'case', 'false-success'])
def test_invalid_or_unclosed_observation_uses_existing_stop_contract(runtime, invalid):
    make, state, events = runtime
    state.invalid = invalid
    env = make({FIELD: VERSION})
    with pytest.raises(common_runtime.ToolStop):
        env.execute('ce-public')
    assert not env.accepting
    assert 'unpause' not in events


def test_legacy_and_automatic_feedback_are_unaltered(runtime):
    make, _, _ = runtime
    output = make({}).execute('ce-public')
    assert set(output) == {'returncode', 'output'}
    automatic = {'returncode': 0, 'output': 'build log', 'system_observation': 'AUTOMATIC'}
    for research in (False, True):
        assert feedback_text(automatic, {FIELD: VERSION}, research=research) == feedback_text(
            automatic, {}, research=research)


def test_receipt_remains_bound_to_each_execution_snapshot(runtime):
    make, _, _ = runtime
    profile = {FIELD: VERSION}
    env = make(profile, research=True)
    first = read_feedback(feedback_text(env.execute('ce-public'), profile))
    (env.source/'main.go').write_text('package second\n')
    second = read_feedback(feedback_text(env.execute('ce-public'), profile))
    assert first['snapshot_id'] != second['snapshot_id']
    assert second['snapshot_id'] == compute_snapshot(env.source).snapshot_id


def test_profile_version_is_explicit_and_unknown_values_are_rejected(tmp_path):
    path = tmp_path/'profile.json'
    path.write_text(json.dumps({'schema': 'contractedge.common_live_local.v1', FIELD: 'unknown'}))
    with pytest.raises(ValueError, match='Unsupported public execution feedback format'):
        common_entry.load_profile(path)


def test_release_profile_stamps_feedback_version(tmp_path, monkeypatch):
    import live

    profile = {'method_image': 'fixture'}
    monkeypatch.setattr(live, 'case_assets', lambda *args: (
        {'public_runtime': {'runtime_image': 'fixture'}}, profile, tmp_path, {}, '', None, {}))
    monkeypatch.setattr(live, 'image', lambda *args: None)
    rendered, *_ = live.render_configs(tmp_path, tmp_path, 'fixture', 'BASELINE', 'test',
                                      'device', synthetic=True)
    assert rendered[FIELD] == VERSION


def test_next_request_carries_receipt_and_charges_its_wire_capacity(tmp_path, runtime):
    from tests.test_common_live_paid import fixture, make_synthetic
    from contractedge.graph_repair.harness.common_model import BudgetStop

    make, _, _ = runtime
    profile = {FIELD: VERSION}
    output = make(profile).execute('ce-public')
    old, new = (feedback_text(output, value) for value in ({}, profile))
    messages = [{'role': 'user', 'content': old}]
    with fixture('fixture response') as (server, endpoint, _, arrived):
        live = tmp_path/'admitted'
        live.mkdir()
        server.run = live
        model = make_synthetic(live, endpoint)
        model.query(messages)
        model.query([{'role': 'user', 'content': new}])
        assert [request['messages'][-1]['content'] for request in arrived] == [old, new]
        first, second = (json.loads(line) for line in (live/'capacity.jsonl').read_text().splitlines())
        before = (live/'provider-attempts/01/request.body').stat().st_size
        after = (live/'provider-attempts/02/request.body').stat().st_size
        assert second['wire_bytes'] == after > before == first['wire_bytes']
        assert second['money_input_token_bound'] - first['money_input_token_bound'] == after-before

        denied = tmp_path/'denied'
        denied.mkdir()
        limited = make_synthetic(denied, endpoint,
                                 edit=lambda p: p['request_capacity'].update(wire_limit_bytes=before))
        with pytest.raises(BudgetStop, match='WIRE_BYTE_LIMIT'):
            limited.query([{'role': 'user', 'content': new}])
        assert len(arrived) == 2
        assert not list((denied/'provider-attempts').iterdir())
