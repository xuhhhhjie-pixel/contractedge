"""Fetch and check the selected public cases and pinned Linux tools."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
TOOLS = 'research-linux-amd64-tools.tar.gz'
PARSER = 'm2-go-parser-linux-amd64'


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open('rb') as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def check_file(path, record):
    if not path.is_file() or path.is_symlink() or path.stat().st_size != record['bytes'] or sha(path) != record['sha256']:
        raise ValueError(f'Downloaded artifact differs: {path.name}')


def extract(archive, output, record):
    expected = record['files']
    visited = set()
    with tarfile.open(archive,'r:gz') as bundle:
        for member in bundle:
            name = PurePosixPath(member.name)
            module_file = 'module_tree_sha256' in record and name.parts[:1] == ('5940-modules',)
            if (not name.parts or name.is_absolute() or '..' in name.parts or member.name != name.as_posix()
                    or member.name in visited or not (member.isreg() or member.isdir())
                    or (member.name not in expected and not module_file)):
                raise ValueError(f'Unregistered archive entry: {member.name}')
            visited.add(member.name)
            target = output / name
            if member.isdir():
                target.mkdir(parents=True,exist_ok=True)
                continue
            target.parent.mkdir(parents=True,exist_ok=True)
            with bundle.extractfile(member) as stream, target.open('xb') as dest:
                shutil.copyfileobj(stream,dest)
            os.chmod(target,member.mode & 0o777)
            if member.name in expected and sha(target) != expected[member.name]:
                raise ValueError(f'Unpacked asset hash differs: {member.name}')
        if not set(expected).issubset(visited):
            raise ValueError('Asset entries are missing')
        # Apply directory modes after children are installed, including
        # read-only Go module directories.
        for member in sorted((m for m in bundle.getmembers() if m.isdir()),
                             key=lambda m: m.name.count('/'),reverse=True):
            os.chmod(output / member.name,member.mode & 0o777)


def checked_archive(root, name, record, *, download, cache=None):
    cache = cache or root/'downloads'
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    archive = cache/name
    if not archive.exists():
        if not download:
            raise FileNotFoundError(archive)
        with tempfile.TemporaryDirectory(prefix='contractedge-asset-',dir=cache) as scratch:
            incoming = Path(scratch)/name
            subprocess.run(['curl','--fail','--location','--silent','--show-error','--proto','=https',
                            '--proto-redir','=https','--max-time','1200','--output',str(incoming),
                            record['url']],check=True,timeout=1210)
            check_file(incoming,record)
            os.link(incoming,archive)
    check_file(archive,record)
    return archive



def prepare_parser(root, *, download, cache=None):
    record = read(HERE/'assets.json')[PARSER]
    destination = root/'bin'/PARSER
    destination.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not destination.exists():
        archive = checked_archive(root,PARSER,record,download=download,cache=cache)
        with tempfile.TemporaryDirectory(prefix='contractedge-parser-',dir=destination.parent) as scratch:
            temporary = Path(scratch)/PARSER
            shutil.copyfile(archive,temporary)
            os.chmod(temporary,0o755)
            os.link(temporary,destination)
    check_file(destination,record)
    if not os.access(destination,os.X_OK):
        raise ValueError('The host Go parser must be executable')
    return destination


def prepare(root, name, *, download, cache=None):
    record = read(HERE/'assets.json')[name]
    path = root/'packages'/name.removesuffix('.tar.gz')
    if path.exists():
        verify(path,record)
        return path
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    archive = checked_archive(root,name,record,download=download,cache=cache)
    # A failed extraction remains in its separate directory for diagnosis.
    staging = Path(tempfile.mkdtemp(prefix='asset-unpack-',dir=path.parent))
    extract(archive,staging,record)
    verify(staging,record)
    staging.rename(path)
    print(f'{name}: {record["sha256"]}')
    return path


def verify(path, record):
    for name,digest in record['files'].items():
        file = path/name
        if file.is_symlink() or not file.is_file() or sha(file)!=digest:
            raise ValueError(f'Installed asset differs: {name}')
    if 'module_tree_sha256' in record:
        from contractedge.experiments.krusty_runtime import tree_sha
        if tree_sha(path/'5940-modules') != record['module_tree_sha256']:
            raise ValueError('The installed Krusty module tree differs')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root',type=Path,required=True)
    cli.add_argument('--cache',type=Path)
    cli.add_argument('--case',choices=read(HERE/'cases.json'),action='append',required=True)
    cli.add_argument('--with-research-tools',action='store_true')
    args=cli.parse_args()
    for case in dict.fromkeys(args.case):
        prepare(args.root.resolve(),read(HERE/'cases.json')[case]['public_asset'],download=True,cache=args.cache)
    if args.with_research_tools:
        prepare_parser(args.root.resolve(),download=True,cache=args.cache)
        if 'R3-KUSTOMIZE-5940' in args.case:
            prepare(args.root.resolve(),TOOLS,download=True,cache=args.cache)


if __name__ == '__main__':
    main()
