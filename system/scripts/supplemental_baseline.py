"""Compare a scored source tree to its signed archive and sealed delivery."""
from hashlib import sha256
import os
from pathlib import PurePosixPath
import stat
import tarfile

from supplemental_score_launch import digest


def archive_inventory(archive):
    """Project the scorer's documented archive permission normalization."""
    entries = {}
    with tarfile.open(archive, 'r:*') as tar:
        records = [(PurePosixPath(item.name), item) for item in tar]
        roots = {name.parts[0] for name, _ in records if name.parts}
        # The scorer extracts parent directories even when their tar headers
        # are absent. A sole implicit directory is normalized just like an
        # explicitly recorded one.
        unwrap = len(roots) == 1 and any(
            len(name.parts) > 1 or (len(name.parts) == 1 and item.isdir())
            for name, item in records
        )
        seen = set()
        for name, item in records:
            if name.is_absolute() or '..' in name.parts:
                raise ValueError(f'Unsafe archive path: {name}')
            parts = name.parts[1:] if unwrap else name.parts
            if not parts or parts[0] == '.git':
                continue
            rel = '/'.join(parts)
            if rel in seen:
                raise ValueError(f'Duplicate archive path: {rel}')
            seen.add(rel)
            for parent in PurePosixPath(rel).parents:
                if parent.parts:
                    entries.setdefault(parent.as_posix(), dict(type='directory', content=None, mode=0o755))
            if item.isfile():
                with tar.extractfile(item) as stream:
                    body = sha256(stream.read()).hexdigest()
                kind, mode = 'file', 0o755 if item.mode & 0o111 else 0o644
            elif item.isdir():
                kind, body, mode = 'directory', None, 0o755
            elif item.issym():
                kind, body, mode = 'symlink', item.linkname, 0o777
            else:
                raise ValueError(f'Unsupported archive entry: {rel}')
            entries[rel] = dict(type=kind, content=body, mode=mode)
    return entries


def inventory(root):
    entries = {}
    for path in root.rglob('*'):
        rel = path.relative_to(root)
        if rel.parts[0] == '.git':
            continue
        state = path.lstat()
        if stat.S_ISLNK(state.st_mode):
            kind, content = 'symlink', os.readlink(path)
        elif stat.S_ISREG(state.st_mode):
            kind, content = 'file', digest(path)
        elif stat.S_ISDIR(state.st_mode):
            kind, content = 'directory', None
        else:
            raise ValueError(f'Unsupported source path: {rel}')
        entries[rel.as_posix()] = dict(type=kind, content=content, mode=stat.S_IMODE(state.st_mode))
    return entries


def require_identity(expected, observed, label):
    missing = sorted(expected.keys() - observed.keys())
    extra = sorted(observed.keys() - expected.keys())
    mismatches = {key: {field: {'expected': expected[key][field], 'actual': observed[key][field]}
                         for field in ('type', 'content', 'mode')
                         if expected[key][field] != observed[key][field]}
                  for key in sorted(expected.keys() & observed.keys()) if expected[key] != observed[key]}
    if missing or extra or mismatches:
        raise ValueError(f'{label}: missing={missing}, extra={extra}, mismatches={mismatches}')
