"""Run version-bound post-generation scorers without any provider or paid orchestration."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import threading

from ce90_assets import checked, local, require, sha
from native_score_result import interpret as v2_interpret
from scorer.model import Adapter
from scorer.patches import validate_submission

PAIR = {'PASS': ('ALL_EXPECTED_CELLS_MATCH', 0), 'SEMANTIC_FAIL': ('REQUIRED_BEHAVIOR_FAILED', 1)}
NON_BEHAVIOR = {
    'INVALID_PATCH',
    'INVALID_OBSERVATION',
    'BUILD_FAIL',
    'BUDGET_EXCEEDED',
    'INFRA_ERROR',
    'BYPASS_ATTEMPT',
    'PATCH_APPLY_FAIL',
    'EXECUTION_FAIL',
    'POLICY_VIOLATION',
    'OBSERVER_FAIL',
    'TOOL_ERROR',
    'INVALID_EXECUTION',
}


def parse(data):
    def unique(pairs):
        d = {}
        for k, v in pairs:
            require(k not in d, 'Duplicate JSON key')
            d[k] = v
        return d

    return json.loads(data, object_pairs_hook=unique, parse_constant=lambda _: invalid())


def invalid():
    raise ValueError('Non-finite JSON number')


def encoded(obj):
    return (
        json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))
        + '\n'
    ).encode()


def atomic(path, data, *, replace=False):
    """Write immutable receipts. Replace only regenerable aggregate files."""
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        p = Path(tmp) / 'complete'
        with p.open('xb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            p.replace(path)
        else:
            os.link(p, path)


def bounded(p, limit):
    require(p.is_file() and not p.is_symlink() and p.stat().st_size <= limit, f'Bad file: {p}')
    with p.open('rb') as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, f'File too large: {p}')
    return data


def expected(row, method, data, changes):
    public = {
        k: row[k]
        for k in (
            'dataset_tag',
            'dataset_sha256',
            'position',
            'case_id',
            'batch',
            'seed',
            'source_sha256',
            'task_manifest_sha256',
            'base_commit',
            'git_tree',
        )
    }
    return dict(
        **public,
        method=method,
        patch_sha256=hashlib.sha256(data).hexdigest(),
        patch_bytes=len(data),
        changed_paths=list(changes),
        delivery='PATCH' if data else 'EMPTY',
        independent_behavior='NOT_SCORED',
    )


def submission(row, method, data, metadata=None):
    adapter = Adapter(
        case_id=row['case_id'],
        patchable_paths=tuple(row['allowed_paths']),
        forbidden_paths=tuple(row['forbidden_paths']),
    )
    patch = validate_submission(data, adapter)
    result = expected(row, method, data, patch.changed_paths)
    if metadata is not None:
        require(
            encoded(metadata) == encoded(result),
            'Wrong handoff identity, base, method or patch: ' + row['case_id'],
        )
    return result


def interpret(row, digest, raw, code):
    require(isinstance(raw, dict), 'Missing result object')
    require(type(code) is int, 'Invalid score exit')
    if row['contract']:
        view = v2_interpret(
            raw,
            contract=row['contract'],
            case_id=row['case_id'],
            patch_sha256=digest,
            adapter_sha256=row['adapter_sha256'],
        )
        require(code == view['exit_code'], 'Inconsistent v2 exit')
        return view['status'], view['reason_code']
    require(
        raw.get('case_id') == row['case_id']
        and raw.get('patch_sha256') == digest
        and raw.get('adapter_sha256') == row['adapter_sha256'],
        'Score does not bind the staged submission',
    )
    status, reason = raw.get('status'), raw.get('reason_code')
    require(
        isinstance(status, str)
        and isinstance(reason, str)
        and re.fullmatch('[A-Z0-9_]{1,160}', reason),
        'Invalid result status or reason',
    )
    if status in PAIR:
        require(PAIR[status] == (reason, code), 'Inconsistent behavior reason or exit')
        require('passed' not in raw or raw['passed'] is (status == 'PASS'), 'Inconsistent pass flag')
    else:
        require(
            status in NON_BEHAVIOR and code in (1, 2) and raw.get('passed') is not True,
            'Unknown or inconsistent non-behavior result',
        )
    return status, reason


def ledger(records):
    count = Counter(r['status'] for r in records)
    n = len(records)
    decided = sum(count[t] for t in PAIR)
    over = sum(bool(r.get('above_reference_time')) for r in records)
    on_time = sum(r['status'] == 'PASS' and not r.get('above_reference_time') for r in records)
    return dict(
        planned=n,
        behavior_decided=decided,
        behavior_unknown=n - decided,
        above_reference_time=over,
        pass_within_reference_time=on_time,
        pass_per_planned=count['PASS'] / n if n else None,
        pass_per_decided=count['PASS'] / decided if decided else None,
        counts=dict(sorted(count.items())),
    )


def environment(tmp):
    env = {
        k: os.environ[k]
        for k in (
            'HOME',
            'PATH',
            'USER',
            'LOGNAME',
            'DOCKER_HOST',
            'XDG_RUNTIME_DIR',
            'LANG',
            'LC_ALL',
            'TZ',
        )
        if k in os.environ
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM='1',
        GIT_TERMINAL_PROMPT='0',
        GIT_ATTR_NOSYSTEM='1',
        PYTHONDONTWRITEBYTECODE='1',
        PYTHONNOUSERSITE='1',
        TMPDIR=str(tmp),
    )
    return env


@contextmanager
def stage(row, store, bundle, work):
    """A fresh copy for each score. No hardlinks to the generation tree or shared store."""
    with tempfile.TemporaryDirectory(dir=work, prefix='ce90-') as tmp:
        base = Path(tmp)
        for name, (digest, size) in row['files'].items():
            dst = local(base, name)
            dst.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            origin = local(bundle, digest)
            if not origin.exists():
                origin = local(store, digest)
            require(
                origin.is_file() and origin.stat().st_size == size, 'Missing score object: ' + digest
            )
            shutil.copyfile(origin, dst)
            checked(dst, digest, size)
            dst.chmod(0o644)
        require(
            sha(local(base / 'evaluation', row['adapter'])) == row['adapter_sha256'],
            'Mismatched evaluation manifest',
        )
        yield base


def collect(row, output, patch_sha, code):
    score = local(output, 'independent-score/score.json')
    data = bounded(score, 64 * 1024**2)
    status, reason = interpret(row, patch_sha, parse(data), code)
    return status, reason, hashlib.sha256(data).hexdigest()


def process_limit(row):
    # The 71 score_case adapters own their candidate, evaluator and cleanup limits.
    # 900s was the default of a *different*, formal batch supervisor, not a case override.
    # A second, shorter kill timer can orphan the writable mount before its cleanup.
    if row['entry'] == 'score_case.py':
        require(row['timeout'] == 900, 'Unexpected ordinary reference deadline')
        return None
    require(
        row['entry'] in ('category_release_score.py', 'native_release_score.py')
        and type(row['timeout']) is int
        and row['timeout'] >= 900,
        'Missing registered per-case time limit',
    )
    return row['timeout']


@contextmanager
def finish_current_score():
    # The child is in its own process group. A normal interruption stops the queue
    # after recording this result, letting the original scorer close its containers.
    request = []
    if threading.current_thread() is not threading.main_thread():
        yield request
        return

    def record(sig, frame):
        if not request:
            request.append(sig)
            print('Stop requested. Waiting for current scorer cleanup.', file=sys.stderr, flush=True)

    old = {s: signal.signal(s, record) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield request
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def supervise(argv, cwd, output, timeout):
    atomic(output / 'INVOCATION.json', encoded(dict(start_ns=time.time_ns(), timeout_seconds=timeout)))
    with (output / 'stdout.log').open('xb') as out, (output / 'stderr.log').open('xb') as err:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            env=environment(cwd),
            start_new_session=True,
            umask=0o022,
        )
        try:
            atomic(output / 'STARTED.json', encoded(dict(pid=proc.pid, start_ns=time.time_ns())))
            return proc.wait(timeout=timeout)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=75)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()


def evaluate(row, output, base, meta, data):
    """One local independent call. The outer directory is created exactly once."""
    output.mkdir(mode=0o700, exist_ok=False)
    atomic(output / 'submission.json', encoded(meta))
    patch = output / 'candidate.patch'
    atomic(patch, data)
    patch.chmod(0o444)
    digest = meta['patch_sha256']
    require(sha(patch) == digest, 'Changed local patch')
    rec = dict(
        case_id=row['case_id'],
        position=row['position'],
        batch=row['batch'],
        primary_class=row['primary_class'],
        method=meta['method'],
        patch_sha256=digest,
        patch_bytes=len(data),
        delivery=meta['delivery'],
        adapter_sha256=row['adapter_sha256'],
        packaged_adapter_sha256=row.get('packaged_adapter_sha256', row['adapter_sha256']),
        source_adapter_sha256=row['source_adapter_sha256'],
        source_sha256=row['source_sha256'],
        task_manifest_sha256=row['task_manifest_sha256'],
        scorer_entry=row['entry'],
        score_version=row['release'],
        scope='STANDALONE_POST_GENERATION',
        score_sha256=None,
        exit_code=None,
        status='NOT_SCORED',
        behavior='UNKNOWN',
    )
    argv = [
        sys.executable,
        '-B',
        str(base / 'tools' / row['entry']),
        '--evaluation-root',
        str(base / 'evaluation'),
        '--case-id',
        row['case_id'],
        '--patch',
        str(patch),
        '--output',
        str(output / 'independent-score'),
    ]
    rec['reference_timeout_seconds'] = row['timeout']
    rec['outer_timeout_seconds'] = process_limit(row)
    begin = time.monotonic()
    try:
        rc = supervise(argv, base, output, rec['outer_timeout_seconds'])
        rec['exit_code'] = rc
        require(sha(patch) == digest, 'Changed local patch')
        status, reason, score_digest = collect(row, output, digest, rc)
        rec.update(
            status=status,
            reason=reason,
            score_sha256=score_digest,
            behavior=status if status in PAIR else 'UNKNOWN',
        )
    except subprocess.TimeoutExpired:
        rec['reason'] = 'SCORER_TIMEOUT'
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as e:
        rec['reason'] = (
            'SCORE_OUTPUT_INVALID' if rec['exit_code'] is not None else 'SCORER_LAUNCH_ERROR'
        )
        atomic(output / 'wrapper-error.txt', (type(e).__name__ + ': ' + str(e) + '\n').encode())
    rec['seconds'] = round(time.monotonic() - begin, 3)
    rec['above_reference_time'] = rec['seconds'] > row['timeout']
    rec['scorer_starts'] = int((output / 'STARTED.json').is_file())
    atomic(output / 'RESULT.json', encoded(rec))
    return rec
