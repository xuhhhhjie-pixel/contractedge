"""Immutable process receipts and Linux PID-instance checks for host execution."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile


def write_receipt(path: Path, payload: dict) -> None:
    record = {'utc': datetime.now(timezone.utc).isoformat(), **payload}
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink()
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _proc_stat(pid: int) -> list[str]:
    # comm can contain spaces and parentheses. The suffix begins at field 3.
    return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()


def _boot_id() -> str:
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def process_identity(pid: int) -> dict:
    try:
        # A fast child can already be gone when it is first recorded.
        fields = _proc_stat(pid)
        return {'pid': pid, 'ppid': int(fields[1]), 'pgid': int(fields[2]), 'sid': int(fields[3]),
                'boot_id': _boot_id(), 'start_ticks': int(fields[19])}
    except OSError:
        return {'pid': pid, 'boot_id': None, 'start_ticks': None}


def process_state(identity: dict | None) -> str:
    """Report the same PID instance, a proven absence, or insufficient evidence."""
    if identity is None or identity['start_ticks'] is None:
        return 'UNKNOWN'
    try:
        if identity['boot_id'] != _boot_id():
            return 'GONE'
        fields = _proc_stat(identity['pid'])
    except FileNotFoundError:
        return 'GONE'
    except OSError:
        return 'UNKNOWN'
    return ('ALIVE' if int(fields[19]) == identity['start_ticks']
            and fields[0] not in {'Z', 'X'} else 'GONE')
