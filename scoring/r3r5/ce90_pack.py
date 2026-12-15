"""Rebuild five publishers' public input archives from the matching dataset files."""
from __future__ import annotations

import binascii
import io
import struct
import tarfile
import tempfile
from pathlib import Path

from ce90_assets import checked, local, require


def package(members, read):
    """Portable uncompressed DEFLATE blocks avoid zlib-version-dependent gzip digests."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:', format=tarfile.USTAR_FORMAT) as out:
        for row in members:
            raw = read(row)
            require(len(raw) == row['bytes'], 'Wrong public source size')
            header = tarfile.TarInfo(row['name'])
            header.mode = row['mode']
            header.size = len(raw)
            out.addfile(header, io.BytesIO(raw))
    view = buf.getbuffer()
    out = io.BytesIO()
    out.write(b'\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff')
    for offset in range(0, len(view), 65535):
        block = view[offset : offset + 65535]
        n = len(block)
        out.write(struct.pack('<BHH', int(offset + n == len(view)), n, 65535 - n))
        out.write(block)
    out.write(struct.pack('<II', binascii.crc32(view), len(view)))
    return out.getvalue()


def materialize(store, spec, install):
    target = local(store, spec['sha256'])
    if not target.exists() and install:

        def read(row):
            return checked(local(store, row['sha256']), row['sha256'], row['bytes']).read_bytes()

        with tempfile.TemporaryDirectory(dir=store) as tmp:
            pending = Path(tmp) / 'archive'
            pending.write_bytes(package(spec['members'], read))
            checked(pending, spec['sha256'], spec['bytes'])
            pending.chmod(0o444)
            pending.rename(target)
    checked(target, spec['sha256'], spec['bytes'])
