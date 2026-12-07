"""Opt-in, private host scratch for supervised release runs."""
import os
from pathlib import Path
import stat
import sys
import tempfile

VARIABLES = ('TMPDIR', 'TMP', 'TEMP')


def validate(value):
    path = Path(value)
    if not path.is_absolute() or path != path.resolve(strict=True) or any(x in str(path) for x in (',', '\n')):
        raise ValueError('Frozen scratch must be a canonical absolute path')
    info = path.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or not os.access(path, os.W_OK | os.X_OK)):
        raise ValueError('Frozen scratch must be a writable private directory owned by the launcher')
    return path


def environment(value, inherited):
    path = str(validate(value))
    if any(inherited.get(key) not in (None, '', path) for key in VARIABLES):
        raise ValueError('Host temporary environment conflicts with frozen scratch')
    return {**inherited, **dict.fromkeys(VARIABLES, path), 'PYTHONDONTWRITEBYTECODE':'1'}


def bind(value):
    env = environment(value, os.environ)
    os.environ.update({key: env[key] for key in (*VARIABLES,'PYTHONDONTWRITEBYTECODE')})
    sys.dont_write_bytecode = True
    # Python may have cached its selection before CLI option validation.
    tempfile.tempdir = env['TMPDIR']


class InsufficientCapacity(ValueError):
    # A registered topology with insufficient currently available capacity.
    pass


def backing_store(device, required_bytes):
    dev = int(device)
    endpoint = Path(f'/sys/dev/block/{os.major(dev)}:{os.minor(dev)}/loop/backing_file')
    if not endpoint.is_file():
        return None
    backing = Path(endpoint.read_text().rstrip('\n'))
    if not backing.is_absolute() or not backing.parent.is_dir():
        raise ValueError('Cannot establish the loop device backing filesystem')
    fs = os.statvfs(backing.parent)
    free = fs.f_bavail * fs.f_frsize
    if free < required_bytes:
        raise InsufficientCapacity(f'Loop backing filesystem has {free} available bytes, needs {required_bytes}')
    return {'image': str(backing), 'backing_device': str(backing.parent.stat().st_dev),
            'available_bytes': free, 'required_bytes': required_bytes}
