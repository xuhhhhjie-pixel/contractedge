"""Operator driver for one independent baseline-rerun round (standard v3).

Per round: prepare (prepare_round.py, no model access), write the round
approval, then for each unit in order write HISTORY.json, APPROVAL_SOURCE.txt
and EXECUTION_LOCK.json and run the release supervisor run_pair.py. After each
unit, every slot's status, calls and settled cost are appended to the
cross-round spend ledger. The driver stops (never skips) when a unit does not
COMPLETE, and before a unit when the STOP file exists, free disk is below the
unit's frozen suffix plus margin, or cumulative spend reaches the stop.

Usage: rerun_driver.py ROUND_NUMBER [--spend-stop-cny 150] [--margin-gib 4]
Exit: 0 round completed, 3 stopped (see the printed reason), 1 error.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

R = Path('/home/zyw/ce-rerun-v3-20261216')
SYSTEM = R / 'release-d0db952' / 'system'
RELEASE = SYSTEM / 'release'
PLAN = R / 'rounds-v1'
RUNS = R / 'rounds-run'
ASSETS, ADMIN = R / 'assets', R / 'admin'
PROVIDER = R / 'provider.json'
BASE_HISTORY = R / 'history-01.json'
SPEND = R / 'rerun-spend.jsonl'
STOP = R / 'STOP'
COMMIT = 'd0db9526570e0a11bfa2add5f6f0b4a0d9d36132'
DOCKER_HOST = 'unix:///run/user/1009/docker.sock'
GIB = 1024 ** 3

sys.path[:0] = [str(SYSTEM / 'src'), str(RELEASE)]
from contractedge.dataset.benchmark import file_sha  # noqa: E402
import round_guard  # noqa: E402

SOURCE = ('User instruction in the Claude Code session on 2026-12-16 (Shanghai), after reviewing the '
          'eight-round split: "the server can free some space, then you can start running". Baseline rerun '
          'standard baseline-rerun-v3-20261216 at commit d0db952 (cache redirect after the voided 9fecbbf attempt), independent round {n:02d} of rounds-v1 '
          '(ready cases only), one fresh Live per case and one independent score per sealed patch.')


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def log(*parts):
    print(now(), *parts, flush=True)


def read(path):
    return json.loads(Path(path).read_bytes())


def write_new(path, data):
    body = data if isinstance(data, bytes) else (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    if path.exists():
        if path.read_bytes() != body:
            raise SystemExit(f'Refusing to replace differing {path}')
        return
    with path.open('xb') as stream:
        stream.write(body)


def base_env():
    env = {k: v for k, v in os.environ.items() if k not in ('TMPDIR', 'TMP', 'TEMP')}
    env.update(PYTHONPATH=f'{SYSTEM / "src"}:{RELEASE}', PYTHONDONTWRITEBYTECODE='1',
               MSWEA_SILENT_STARTUP='1', DOCKER_HOST=DOCKER_HOST)
    return env


def spent_micro():
    if not SPEND.exists():
        return 0
    return sum(json.loads(line)['charged_micro_cny'] + json.loads(line)['unsettled_reserved_micro_cny']
               for line in SPEND.read_text().splitlines() if line.strip())


def slot_summary(round_no, unit_no, plan, slot, state):
    row = plan['slots'][slot]['slot']
    live, score = Path(row['live_out']), Path(row['score_out'])
    out = {'utc': now(), 'round': round_no, 'unit': unit_no, 'slot': slot, 'case': row['id'],
           'unit_state': state.get('status'), 'live_id': live.name, 'score_id': score.name}
    money = live / 'money.json'
    calls = read(money)['calls'] if money.exists() else []
    out['charged_micro_cny'] = sum(c.get('charged_micro_cny', 0) for c in calls if c['status'] == 'SETTLED')
    out['unsettled_reserved_micro_cny'] = sum(c['reserved_micro_cny'] for c in calls if c['status'] != 'SETTLED')
    out['calls'] = len(calls)
    for name, keys in (('result.json', ('run_status',)), ('generation_closed.json', ('model_calls',))):
        if (live / name).exists():
            data = read(live / name)
            out.update({k: data.get(k) for k in keys})
            if name == 'result.json':
                out['delivery'] = data.get('delivery', {}).get('status')
                out['elapsed_seconds'] = round(data.get('elapsed_seconds') or 0)
    audit = live / 'request_audit.jsonl'
    if audit.exists():
        rows = [json.loads(x) for x in audit.read_text().splitlines() if x.strip()]
        out['fingerprints'] = sorted({r.get('system_fingerprint') for r in rows if r.get('system_fingerprint')})
        out['finish_length'] = sum(1 for r in rows if r.get('finish_reason') == 'length')
    if (score / 'RESULT.json').exists():
        result = read(score / 'RESULT.json')
        out['score_status'], out['score_reason'] = result.get('status'), result.get('reason')
    return out


def prepare(n, selection, root):
    if (root / 'ROUND.json').exists():
        return
    RUNS.mkdir(mode=0o700, exist_ok=True)
    log(f'round {n:02d} prepare')
    result = subprocess.run([sys.executable, str(RELEASE / 'prepare_round.py'), '--selection', str(selection),
                             '--output', str(root), '--root', str(ASSETS), '--admin', str(ADMIN)],
                            cwd=RELEASE, env=base_env(), capture_output=True, text=True, timeout=3600)
    (RUNS / f'round-{n:02d}.prepare.log').write_text(result.stdout + result.stderr)
    if result.returncode:
        raise SystemExit(f'prepare_round failed for round {n:02d}; see the prepare log')


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('round', type=int)
    cli.add_argument('--spend-stop-cny', type=Decimal, default=Decimal('150'))
    cli.add_argument('--margin-gib', type=float, default=4.0)
    cli.add_argument('--max-units', type=int, default=None, help='run at most this many new units, then exit 0')
    args = cli.parse_args()
    started = 0
    n = args.round
    if subprocess.check_output(['git', '-C', str(SYSTEM), 'rev-parse', 'HEAD'], text=True).strip() != COMMIT:
        raise SystemExit('Release checkout is not the committed rerun standard')
    plan_index = read(PLAN / 'ROUNDS.json')
    entry = plan_index['rounds'][n - 1]
    selection = PLAN / entry['selection']
    if entry['round'] != n or file_sha(selection) != entry['selection_sha256']:
        raise SystemExit('Round selection differs from ROUNDS.json')
    root = RUNS / f'round-{n:02d}'
    prepare(n, selection, root)
    index = read(root / 'ROUND.json')
    round_sha = file_sha(root / 'ROUND.json')
    entries = read(root / 'ENTRIES.json')
    if (entries['round_sha256'] != round_sha or index['system_commit'] != COMMIT
            or index.get('rerun_standard') != 'baseline-rerun-v3-20261216'):
        raise SystemExit('Prepared round identity differs')
    source = SOURCE.format(n=n)
    write_new(root / round_guard.APPROVAL, round_guard.approval(index, round_sha, source))
    stop_micro = int(args.spend_stop_cny * 1_000_000)
    log(f'round {n:02d} sha={round_sha[:12]} units={len(index["units"])} spent_so_far={spent_micro() / 1e6:.2f}')

    for unit, item in zip(index['units'], entries['units']):
        number = unit['number']
        unit_dir = root / f'unit-{number:02d}'
        terminal = unit_dir / 'logs' / 'BATCH_TERMINAL.json'
        if terminal.exists():
            state = read(terminal)['state']
            if state == 'COMPLETED':
                continue
            log(f'STOP round {n:02d} unit {number:02d} already terminal {state}')
            return 3
        if (unit_dir / round_guard.CLAIM).exists():
            log(f'STOP round {n:02d} unit {number:02d} has a claim but no terminal state (interrupted?)')
            return 3
        if args.max_units is not None and started >= args.max_units:
            log(f'PAUSE round {n:02d} after {started} new unit(s) (--max-units)')
            return 0
        if STOP.exists():
            log(f'STOP file present before round {n:02d} unit {number:02d}')
            return 3
        spent = spent_micro()
        if spent >= stop_micro:
            log(f'STOP cumulative spend {spent / 1e6:.2f} CNY reached the {args.spend_stop_cny} CNY stop')
            return 3
        needed = max(sum(v['bytes'] for v in slot.values()) for slot in unit['required_suffix_by_slot'].values())
        free = shutil.disk_usage(root).free
        if free < needed + args.margin_gib * GIB:
            log(f'STOP free {free / GIB:.1f} GiB < suffix {needed / GIB:.1f} + margin {args.margin_gib} GiB')
            return 3

        history = read(BASE_HISTORY)
        history['ledger_root'] = str(root)
        history['separate_prior_ledgers'] = {
            str(p): file_sha(p) for p in sorted(root.glob('unit-*/batch/live-*/money.json'))
            if int(p.parts[len(root.parts)][5:]) < number}
        write_new(unit_dir / 'HISTORY.json', history)
        write_new(unit_dir / 'APPROVAL_SOURCE.txt', (source + '\n').encode())
        batch = unit_dir / 'batch'
        files = [unit_dir / 'APPROVAL_SOURCE.txt', RELEASE / 'run_pair.py', batch / 'freeze.json',
                 unit_dir / 'HISTORY.json', PROVIDER, RELEASE / 'live.py', RELEASE / 'score_admin.py',
                 SYSTEM / 'scripts' / 'supplemental_score_launch.py', RELEASE / 'score_permission_probe.py',
                 RELEASE / 'score_permission_tools.py', SYSTEM / 'scripts' / 'supplemental_score_preflight.py',
                 SYSTEM / 'scripts' / 'supplemental_baseline.py', root / 'ROUND.json',
                 root / round_guard.APPROVAL, root / 'SELECTION.json']
        lock = {'system_commit': COMMIT, 'implementation_sha256': index['implementation_sha256'],
                'batch_freeze_sha256': unit['freeze_sha256'], 'order': item['order'],
                'round_sha256': round_sha, 'files': {str(p): file_sha(p) for p in files}}
        lock_path = unit_dir / 'EXECUTION_LOCK.json'
        write_new(lock_path, lock)
        env = base_env()
        env.update(item['scratch_environment'])
        cases = ','.join(s.split('.')[0] for s in item['order'])
        log(f'round {n:02d} unit {number:02d} start {cases} free={free / GIB:.1f}GiB spent={spent / 1e6:.2f}')
        started += 1
        with (unit_dir / 'driver-run.log').open('ab') as stream:
            code = subprocess.run([sys.executable, str(RELEASE / 'run_pair.py'), '--lock', str(lock_path),
                                   '--lock-sha256', file_sha(lock_path), '--provider', str(PROVIDER)],
                                  cwd=SYSTEM, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode
        plan = read(batch / 'freeze.json')
        states = read(terminal)['slots'] if terminal.exists() else {}
        with SPEND.open('a') as stream:
            for slot in item['order']:
                summary = slot_summary(n, number, plan, slot, states.get(slot, {}))
                stream.write(json.dumps(summary, ensure_ascii=False) + '\n')
                log(f'  {summary["case"]} {summary.get("run_status")} delivery={summary.get("delivery")} '
                    f'calls={summary["calls"]} cny={summary["charged_micro_cny"] / 1e6:.3f} '
                    f'score={summary.get("score_status")}/{summary.get("score_reason")}')
        state = read(terminal)['state'] if terminal.exists() else 'NO_TERMINAL'
        if code != 0 or state != 'COMPLETED':
            log(f'STOP round {n:02d} unit {number:02d} run_pair exit={code} state={state}; see driver-run.log')
            return 3
    log(f'ROUND {n:02d} COMPLETED spent_total={spent_micro() / 1e6:.2f}')
    return 0


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
