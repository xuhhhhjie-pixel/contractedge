"""Supervise one approved controller and observe interruptions without recovering Live."""
import json
import os
from pathlib import Path
import signal
import subprocess
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.execution.process_receipt import process_identity, process_state, write_receipt

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
FORMAL_RECEIPTS = ('generation_closed.json', 'writer_closure.json', 'delivery.json',
                   'result.json', 'candidate.patch')


def _read(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return None


def _last_lifecycle(path):
    try:
        lines = path.read_bytes().split(b'\n')
    except FileNotFoundError:
        return None
    # A controller interrupted during append can leave a partial last line.
    while lines:
        try:
            last = json.loads(lines.pop())
        except ValueError:
            continue
        command = last.get('command', [])
        return {'at_monotonic':last.get('at_monotonic'), 'docker_action':command[1] if len(command) > 1 else None,
                'exit_code':last.get('exit_code')}
    return None


def _public_status(root):
    for directory in sorted(root.glob('*/launcher')):
        parent = directory.parent
        started = _read(directory / 'process-started.json')
        collected = _read(directory / 'process-collected.json')
        raw_path = parent / 'raw/public_execution.json'
        raw_incomplete = False
        try:
            raw = _read(raw_path)
        except ValueError:
            raw = None
            raw_incomplete = True
        observed = (parent / 'observation.json').is_file()
        if observed:
            state = 'CONTROLLER_OBSERVATION_PRESENT'
        elif raw is not None:
            state = 'RAW_RESULT_WITHOUT_CONTROLLER_OBSERVATION'
        elif collected is not None:
            state = 'LAUNCHER_EXIT_COLLECTED_NO_OBSERVATION'
        elif raw_incomplete:
            state = 'RAW_RESULT_INCOMPLETE'
        else:
            state = 'NO_RESULTS_RECORDED'
        yield {'directory':str(parent), 'state':state,
               'process_state':process_state(started['process'] if started else None),
               'started':started, 'collected':collected, 'raw_status':raw.get('status') if raw else None,
               'raw_sha256':file_sha(raw_path) if raw is not None else None}


def _observed(out):
    money = _read(out / 'money.json')
    ledger = None
    if money is not None:
        calls = money['calls']
        settled = [c for c in calls if c['status'] == 'SETTLED']
        pending = [c for c in calls if c['status'] == 'RESERVED']
        ledger = {'settled_calls':len(settled), 'reserved_calls':len(pending),
                  'other_status_calls':len(calls)-len(settled)-len(pending),
                  'settled_micro_cny':sum(c['charged_micro_cny'] for c in settled),
                  'unknown_reserved_micro_cny':sum(c['reserved_micro_cny'] for c in pending)}
    files = ('paid_claim.json', 'm1_handoff.json', 'money.json', 'lifecycle.jsonl', 'requests.json',
             'tools.jsonl', 'candidate-checks/actions.jsonl', *FORMAL_RECEIPTS)
    existing = {name:(out / name).stat().st_mtime_ns for name in files if (out / name).is_file()}
    latest = max(existing, key=existing.get) if existing else None
    wire = out / 'provider-attempts'
    attempts = [int(p.name) for p in wire.iterdir()
                if p.name.isdecimal() and (p / 'transport_entry.json').is_file()] if wire.is_dir() else []
    writer = _read(out / 'writer_closure.json')
    container = _read(out / 'container.json')
    result = _read(out / 'result.json') or {}
    return {'claimed':(out / 'paid_claim.json').is_file(), 'ledger':ledger,
            'last_transport_attempt':max(attempts, default=None),
            'last_complete_lifecycle_event':_last_lifecycle(out / 'lifecycle.jsonl'),
            'latest_receipt_file_write':{'path':latest, 'mtime_ns':existing[latest]} if latest else None,
            'writer_receipt':writer, 'method_container_id':container['id'] if container else None,
            'run_status':result.get('run_status'), 'delivery_status':result.get('delivery', {}).get('status'),
            'missing_receipts':[name for name in FORMAL_RECEIPTS if name not in existing],
            'public_launchers':list(_public_status(out / 'candidate-checks'))+
                              list(_public_status(out / 'public-checks'))}


def inspect(out: Path, log: Path) -> dict:
    intent = _read(log / 'supervisor-started.json')
    started = _read(log / 'controller-started.json')
    terminal = _read(log / 'controller-exit.json')
    # A missing start receipt may mean death just after spawn. Never infer
    # that no child was started, or record a signal for an unobserved exit.
    controller = process_state(started['process'] if started else None)
    supervisor = process_state(intent['process'] if intent else None)
    if terminal is not None:
        if terminal['signal'] is not None or terminal['supervisor_received_signal'] is not None:
            state = 'CONTROLLER_INTERRUPTED'
        elif terminal['launch_error'] is not None:
            state = 'CONTROLLER_LAUNCH_FAILED'
        else:
            state = 'CONTROLLER_EXITED' if terminal['exit_code'] == 0 else 'CONTROLLER_FAILED'
    elif supervisor == 'ALIVE':
        state = 'SUPERVISION_ACTIVE'
    elif controller == 'ALIVE' and supervisor == 'GONE':
        state = 'CONTROLLER_RUNNING_SUPERVISOR_LOST'
    elif controller == 'GONE' and supervisor == 'GONE':
        state = 'INTERRUPTION_DETECTED_EXIT_UNKNOWN'
    else:
        state = 'EXECUTION_STATUS_UNCONFIRMED'
    return {'state':state, 'run_path':str(out), 'intent':intent, 'controller_started':started, 'exit':terminal,
            'controller_process_state':controller, 'supervisor_process_state':supervisor, 'observed':_observed(out)}


def require_successful_exit(out: Path, log: Path, *, slot: str, freeze: str) -> None:
    """Additional release gate. The official close and replay remain separately required."""
    intent = _read(log / 'supervisor-started.json')
    started = _read(log / 'controller-started.json')
    terminal = _read(log / 'controller-exit.json')
    if (not intent or intent['run_path'] != str(out) or intent['binding']['slot'] != slot
            or intent['binding']['freeze_sha256'] != freeze or not started or not terminal
            or terminal['exit_code'] != 0 or terminal['signal'] is not None
            or terminal['supervisor_received_signal'] is not None or terminal['launch_error'] is not None):
        raise ValueError('Live controller exit is unconfirmed or abnormal; inspect the supervision receipts')


def supervise(argv, *, cwd: Path, env, out: Path, log: Path, binding: dict) -> int:
    """The release entry calls this only after its existing authorization check."""
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    log.mkdir(mode=0o700)
    start = time.monotonic()
    child = None
    received = None

    def forward(signum, _frame):
        nonlocal received
        if received is None:
            received = signum
        if child is not None:
            child.send_signal(signum)

    handlers = {sig:signal.signal(sig, forward) for sig in STOP_SIGNALS}
    try:
        write_receipt(log / 'supervisor-started.json', {'run_path':str(out), 'binding':binding,
            'stage':'LIVE_CONTROLLER', 'process':process_identity(os.getpid()), 'argv':argv, 'cwd':str(cwd),
            'stdout':'controller.stdout', 'stderr':'controller.stderr', 'started_monotonic':start})
        launch_error = None
        code = None
        with (log / 'controller.stdout').open('xb') as stdout, (log / 'controller.stderr').open('xb') as stderr:
            if received is None:
                try:
                    child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                                             stderr=stderr, umask=0o022)
                except OSError as exc:
                    launch_error = {'type':type(exc).__name__, 'errno':exc.errno}
                if child is not None:
                    if received is not None:
                        child.send_signal(received)
                    try:
                        write_receipt(log / 'controller-started.json',
                                      {'process':process_identity(child.pid), 'stage':'LIVE_CONTROLLER'})
                    except OSError:
                        # Without a child-start receipt, do not leave a live
                        # dispatcher running beyond this supervisor's return.
                        child.kill()
                        child.wait()
                        raise
                    code = child.wait()
        write_receipt(log / 'controller-exit.json',
                      {'returncode':code,'exit_code':code if code is not None and code >= 0 else None,
                       'signal':-code if code is not None and code < 0 else None,
                       'supervisor_received_signal':received,'launch_error':launch_error,
                       'elapsed_seconds':time.monotonic()-start})
    finally:
        for sig,previous in handlers.items():
            signal.signal(sig,previous)
    if received is not None:
        return 128+received
    if code is None:
        return 126
    return code if code >= 0 else 128-code
