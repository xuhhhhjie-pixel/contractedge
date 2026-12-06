"""Faults are injected into local disposable processes and fixture receipts."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest
from contractedge.execution.public import run_tool


def read(path):
    return json.loads(path.read_bytes())


def wait_file(path, timeout=8):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if path.exists():
            return read(path)
        time.sleep(0.02)
    pytest.fail(f'Fixture receipt was not written: {path}')


def start_supervision(tmp_path, child_code):
    out = tmp_path / 'synthetic-live'
    logs = tmp_path / 'supervision'
    child = (
        'import os, time\n'
        'from pathlib import Path\n'
        f'out = Path({str(out)!r})\n'
        + child_code
    )
    parent = (
        'import sys\nfrom pathlib import Path\n'
        'from contractedge.execution.live_supervision import supervise\n'
        f'raise SystemExit(supervise([sys.executable, "-c", {child!r}], '
        f'cwd=Path({str(tmp_path)!r}), env=None, out=Path({str(out)!r}), '
        f'log=Path({str(logs)!r}), binding={{"slot": "fixture", "freeze_sha256": "synthetic"}}))\n'
    )
    process = subprocess.Popen([sys.executable, '-c', parent], start_new_session=True)
    return process, out, logs


def terminate_fixture(p):
    if p.poll() is None:
        p.kill()
    p.wait(timeout=5)


def test_public_tool_persists_waited_status(tmp_path):
    output = tmp_path / 'launcher'
    result = run_tool([sys.executable, '-c', 'raise SystemExit(7)'], output, 3)
    assert result['returncode'] == 7
    started = read(output / 'process-started.json')
    collected = read(output / 'process-collected.json')
    assert started['process']['pid'] > 0
    assert collected['returncode'] == 7
    assert collected['signal'] is None
    assert collected['timed_out'] is False


@pytest.mark.parametrize('code', [0, 2, 7])
def test_supervisor_preserves_exit_and_only_observes_the_ledger(tmp_path, code):
    from contractedge.execution.live_supervision import inspect, require_successful_exit
    body = {"calls": [{"status": "SETTLED", "charged_micro_cny": 100},
                      {"status": "RESERVED", "reserved_micro_cny": 300}]}
    script = (
        'out.mkdir()\n'
        f'(out / "money.json").write_text({json.dumps(body)!r})\n'
        f'raise SystemExit({code})\n'
    )
    p, out, logs = start_supervision(tmp_path, script)
    try:
        assert p.wait(timeout=8) == code
        terminal = read(logs / 'controller-exit.json')
        assert terminal['exit_code'] == code
        assert terminal['signal'] is None
        result = inspect(out, logs)
        assert result['state'] == ('CONTROLLER_EXITED' if code == 0 else 'CONTROLLER_FAILED')
        if code == 0:
            require_successful_exit(out, logs, slot='fixture', freeze='synthetic')
            with pytest.raises(ValueError, match='unconfirmed or abnormal'):
                require_successful_exit(out, logs, slot='wrong-slot', freeze='synthetic')
        else:
            with pytest.raises(ValueError, match='unconfirmed or abnormal'):
                require_successful_exit(out, logs, slot='fixture', freeze='synthetic')
        assert result['observed']['ledger']['settled_micro_cny'] == 100
        assert result['observed']['ledger']['unknown_reserved_micro_cny'] == 300
        assert 'delivery.json' in result['observed']['missing_receipts']
        assert read(out / 'money.json') == body
        assert inspect(out, logs) == result
        assert not (out / 'generation_closed.json').exists()
    finally:
        terminate_fixture(p)


def test_supervisor_survives_child_sigkill(tmp_path):
    from contractedge.execution.live_supervision import inspect
    p, out, logs = start_supervision(tmp_path, 'time.sleep(20)\n')
    try:
        started = wait_file(logs / 'controller-started.json')
        os.kill(started['process']['pid'], signal.SIGKILL)
        assert p.wait(timeout=8) == 137
        result = inspect(out, logs)
        assert result['exit']['exit_code'] is None
        assert result['exit']['signal'] == signal.SIGKILL
        assert result['state'] == 'CONTROLLER_INTERRUPTED'
    finally:
        terminate_fixture(p)


def test_external_sigterm_to_supervisor_only_reaches_its_child(tmp_path):
    from contractedge.execution.live_supervision import inspect
    p, out, logs = start_supervision(tmp_path, 'time.sleep(20)\n')
    bystander = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
    try:
        wait_file(logs / 'controller-started.json')
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=8) == 143
        result = inspect(out, logs)
        assert result['exit']['supervisor_received_signal'] == signal.SIGTERM
        assert result['exit']['signal'] == signal.SIGTERM
        assert bystander.poll() is None
    finally:
        terminate_fixture(p)
        terminate_fixture(bystander)


def test_existing_supervision_directory_never_starts_a_retry(tmp_path):
    from contractedge.execution.live_supervision import supervise
    logs = tmp_path / 'supervision'
    logs.mkdir()
    out = tmp_path / 'live'
    with pytest.raises(FileExistsError):
        supervise([sys.executable, '-c', f'open({str(out)!r}, "x")'], cwd=tmp_path,
                  out=out, log=logs, env=None, binding={'slot':'fixture'})
    assert not out.exists()


def test_offline_inspection_preserves_incomplete_raw_and_ignores_reused_pids(tmp_path):
    from contractedge.execution.live_supervision import inspect
    from contractedge.execution.process_receipt import process_identity, process_state

    running = process_identity(os.getpid())
    assert process_state(running) == 'ALIVE'
    assert process_state({**running, 'start_ticks':running['start_ticks'] + 1}) == 'GONE'
    out = tmp_path / 'live'
    action = out / 'public-checks/01'
    (action / 'launcher').mkdir(parents=True)
    (action / 'raw').mkdir()
    raw = action / 'raw/public_execution.json'
    raw.write_text('{"status":')
    observation, = inspect(out, tmp_path / 'absent')['observed']['public_launchers']
    assert observation['state'] == 'RAW_RESULT_INCOMPLETE'
    assert raw.read_text() == '{"status":'


def test_interruption_cannot_unlock_scoring_or_the_successor(tmp_path, monkeypatch):
    from contractedge.dataset.benchmark import file_sha
    from contractedge.execution.process_receipt import write_receipt
    from contractedge.graph_repair.harness import ordinary_batch

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'release'))
    import score_admin

    live, score = tmp_path / 'live', tmp_path / 'score'
    live.mkdir()
    resources, profile, binding = (tmp_path / name for name in ('resources', 'profile', 'binding'))
    write_receipt(resources, {})
    write_receipt(profile, {})
    write_receipt(binding, {'case_id':'fixture', 'broken':{'sha256':'public-broken'},
                            'adapter_sha256':'stub'})
    slot = {'id':'fixture', 'live_out':str(live), 'score_out':str(score), 'profile':str(profile),
            'score_binding':str(binding), 'case_binding':{'source_sha256':'public-broken'},
            'score_assets':{'adapter_sha256':'stub'}}
    write_receipt(live / 'batch_preflight.json', {'status':'PASS', 'run_id':live.name, 'case_id':'fixture',
                                                 'batch_manifest_sha256':file_sha(resources)})
    write_receipt(live / 'paid_claim.json', {'run_id':live.name})
    write_receipt(live / 'identity.json', {'profile_sha256':file_sha(profile)})
    with pytest.raises(ValueError, match='did not close cleanly.*generation_closed'):
        ordinary_batch.require_predecessor(slot, file_sha(resources), bind_run=True, fusion=True)
    # Present a valid fixture binding without importing any protected scoring payload.
    monkeypatch.setattr(score_admin, 'verified_plan', lambda *_, **__: ({'resources':str(resources)}, {'slot':slot}))
    monkeypatch.setattr(ordinary_batch, 'verify_scoring_assets', lambda _: None)
    monkeypatch.setattr(sys, 'argv', ['score_admin.py', '--batch', str(tmp_path),
                                     '--slot', 'fixture', '--freeze', 'fixture'])
    with pytest.raises(FileNotFoundError, match='generation_closed'):
        score_admin.main()
    write_receipt(live / 'generation_closed.json', {'closed':True, 'run_status':'Submitted'})
    with pytest.raises(ValueError, match='exit is unconfirmed or abnormal'):
        score_admin.main()
    assert not score.exists()
    assert not (tmp_path / 'pending-score-bindings').exists()
    from live import draft

    # Even when the underlying predecessor gate has accepted its receipts,
    # the release cannot draft the successor without its supervisor exit.
    monkeypatch.setattr(ordinary_batch, 'require_predecessor', lambda *_a, **_kw: None)
    plan = {'order':['previous', 'next'], 'resources':str(resources),
            'slots':{'previous':{'slot':slot}, 'next':{'slot':{'live_out':str(tmp_path / 'next')}}}}
    history = dict.fromkeys(('prior_ledgers', 'separate_prior_ledgers', 'ledger_root', 'ledger_patterns',
                             'historical_totals', 'independent_cap_micro_cny'))
    with pytest.raises(ValueError, match='exit is unconfirmed or abnormal'):
        draft(plan, plan['slots']['next'], resources, tmp_path / 'unused-provider', history)


def test_dead_supervisor_is_reported_without_inventing_exit_or_observation(tmp_path):
    from contractedge.execution.live_supervision import inspect
    from contractedge.execution.process_receipt import process_state
    go = tmp_path / 'let-launcher-finish'
    raw = tmp_path / 'synthetic-live/candidate-checks/16/raw/public_execution.json'
    launcher_code = ('import time\nfrom pathlib import Path\n'
                     f'go = Path({str(go)!r})\n'
                     'deadline = time.monotonic() + 15\n'
                     'while not go.exists() and time.monotonic() < deadline:\n    time.sleep(.02)\n'
                     'assert go.exists()\n'
                     f'Path({str(raw)!r}).write_text(\'{{"status":"EXECUTION_PASS"}}\')\n')
    script = (
        'from contractedge.execution.public import run_tool\n'
        'import sys\n'
        'path = out / "candidate-checks/16"\n'
        '(path / "raw").mkdir(parents=True)\n'
        f'run_tool([sys.executable, "-c", {launcher_code!r}], path / "launcher", 20)\n'
    )
    p, out, logs = start_supervision(tmp_path, script)
    try:
        started = wait_file(logs / 'controller-started.json')
        launcher = out / 'candidate-checks/16/launcher'
        child = wait_file(launcher / 'process-started.json')
        assert child['process']['pid'] != started['process']['pid']
        p.kill()
        p.wait(timeout=5)
        assert inspect(out, logs)['state'] == 'CONTROLLER_RUNNING_SUPERVISOR_LOST'
        os.kill(started['process']['pid'], signal.SIGKILL)
        # Signal delivery and an orphan's output do not prove the controller has exited.
        deadline = time.monotonic() + 5
        while process_state(started['process']) == 'ALIVE' and time.monotonic() < deadline:
            time.sleep(0.02)
        assert process_state(started['process']) == 'GONE'
        go.touch()
        wait_file(raw)
        result = inspect(out, logs)
        assert result['state'] == 'INTERRUPTION_DETECTED_EXIT_UNKNOWN'
        assert result['exit'] is None
        assert not (launcher / 'process-collected.json').exists()
        observed, = result['observed']['public_launchers']
        assert observed['state'] == 'RAW_RESULT_WITHOUT_CONTROLLER_OBSERVATION'
        assert observed['raw_status'] == 'EXECUTION_PASS'
        assert not (out / 'delivery.json').exists()
    finally:
        terminate_fixture(p)
