"""Recreate the downloadable archive from already verified reference patches."""
from __future__ import annotations

import argparse
import gzip
import io
from pathlib import Path
import tarfile
import tempfile

from similarity import HERE, RELEASE, SHIPPED, catalog, child, digest, read_file, verify

ROOT = "contractedge-r3r5-gt"


def collect(reference_root):
    sources = {name: read_file(child(HERE, name)) for name in SHIPPED}
    for row in catalog(sources["index.json"]):
        name = row["reference"]
        sources[name] = read_file(child(reference_root, name))
    sources["SHA256SUMS"] = "".join(
        f"{digest(data)}  {name}\n" for name, data in sorted(sources.items())
    ).encode("ascii")
    with tempfile.TemporaryDirectory() as tmp:
        check = Path(tmp)
        for name, data in sources.items():
            destination = check / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        verify(check)
    return sources


def build(sources):
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        with tarfile.open(mode="w", fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
            for name, data in sorted(sources.items()):
                info = tarfile.TarInfo(f"{ROOT}/{name}")
                info.size = len(data)
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dir", type=Path, required=True, help="Directory containing references/")
    parser.add_argument("--out", type=Path, required=True, help="New tar.gz path")
    args = parser.parse_args()
    archive = build(collect(args.from_dir))
    with args.out.open("xb") as stream:
        stream.write(archive)
    print(RELEASE, digest(archive), args.out.name)


if __name__ == "__main__":
    main()
