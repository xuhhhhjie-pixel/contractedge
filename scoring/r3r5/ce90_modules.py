"""Relocate the native Go module tree without changing any dependency contents."""
import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path

from ce90_assets import local, checked, BLOCK, require, sha


def verify_tree(root, spec):
    require(root.is_dir() and not root.is_symlink(), 'Offline Go modules missing. Run install.')
    checksum = hashlib.sha256()
    paths = sorted(root.rglob('*'), key=lambda p: p.relative_to(root).as_posix())
    require(len(paths) == spec['members'], 'Go module entry count changed')
    total = 0
    for p in paths:
        name = p.relative_to(root).as_posix().encode('utf-8')
        st = p.lstat()
        require(not p.is_symlink() and (p.is_dir() or p.is_file()), 'Unexpected Go module type')
        typ = b'D' if p.is_dir() else b'F'
        size = 0 if typ == b'D' else st.st_size
        checksum.update(
            typ
            + b'\0'
            + name
            + b'\0'
            + f'{st.st_mode&0o777:o}'.encode()
            + b'\0'
            + size.to_bytes(8, 'big')
        )
        if typ == b'F':
            total += size
            with p.open('rb') as src:
                for block in iter(lambda: src.read(BLOCK), b''):
                    checksum.update(block)
    require(
        total == spec['expanded_bytes'] and checksum.hexdigest() == spec['tree'],
        'Go module tree, modes or contents differ from the signed-off input',
    )


def install_tree(archive, root, spec):
    if root.exists():
        return verify_tree(root, spec)
    if 'archive' in spec:
        require(sha(archive) == spec['archive'], 'Module archive changed')
    else:
        checked(archive, spec['sha256'], spec['bytes'])
    dirs = []
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.gomod-') as tmp:
        pending = Path(tmp) / 'modules'
        pending.mkdir(mode=0o755)
        seen = set()
        try:
            with tarfile.open(archive, 'r:gz') as bundle:
                expanded = 0
                for m in bundle:
                    name = m.name.rstrip('/')
                    if 'prefix' in spec:
                        if name == spec['prefix'] and m.isdir():
                            continue
                        require(name.startswith(spec['prefix'] + '/'), 'Unexpected module prefix')
                        name = name[len(spec['prefix']) + 1 :]
                    # The fresh stage is private. Links are not accepted during extraction.
                    require(
                        not name.startswith('/')
                        and not {'..', '', '.'}.intersection(name.split('/'))
                        and '\\' not in name,
                        'Bad archive member',
                    )
                    p = pending / name
                    require(
                        p not in seen
                        and len(seen) < spec['members']
                        and not m.mode & ~0o777
                        and (m.isreg() or m.isdir()),
                        'Bad module member',
                    )
                    seen.add(p)
                    if m.isdir():
                        p.mkdir(parents=True, exist_ok=True)
                        dirs.append((p, spec.get('modes', {}).get('D', m.mode)))
                        continue
                    expanded += m.size
                    require(expanded <= spec['expanded_bytes'], 'Oversized module tree')
                    p.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.extractfile(m) as src, p.open('xb') as dst:
                        shutil.copyfileobj(src, dst, BLOCK)
                    p.chmod(spec.get('modes', {}).get('F', m.mode))
            for rel, mode in spec.get('extra_dirs', {}).items():
                d = local(pending, rel)
                require(d not in seen, 'Ambiguous directory mode')
                d.mkdir(parents=True, exist_ok=True)
                dirs.append((d, mode))
            for p, mode in reversed(dirs):
                p.chmod(mode)
            pending.chmod(0o755)
            verify_tree(pending, spec)
            pending.rename(root)
        finally:
            if pending.is_dir():
                for p, _ in dirs:
                    p.chmod(0o700)


def relocate(row, base, module_dir):
    """Rebind the six portable paths and recalculate only the two dependent digests."""
    root = local(base, 'evaluation/' + row['adapter'])
    route = json.loads(root.read_bytes())
    native_path = local(base / 'evaluation', route['runner_binding']['path'])
    native = json.loads(native_path.read_bytes())
    binding_path = local(native_path.parent, native['binding'])
    binding = json.loads(binding_path.read_bytes())
    require(
        sha(native_path) == route['runner_binding']['sha256']
        and sha(binding_path) == native['files_sha256'][native['binding']]
        and binding['case_id'] == row['case_id'],
        'Invalid portable binding',
    )
    require(
        binding['module_cache'] == dict(path='@CE90_CACHE@', tree_sha256=row['module_cache']['tree']),
        'Wrong module cache binding',
    )
    binding['module_cache']['path'] = str(module_dir)
    for asset in binding['inputs'].values():
        name = asset['path']
        require(name.startswith('@CE90_ROOT@/'), 'Unexpected host-specific path')
        path = local(base, name.removeprefix('@CE90_ROOT@/'))
        require(
            sha(path) == asset['sha256'] and path.is_relative_to(native_path.parent),
            'Wrong native asset',
        )
        asset['path'] = str(path)

    def replace(p, obj):
        p.write_text(json.dumps(obj, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
        return sha(p)

    native['files_sha256'][native['binding']] = replace(binding_path, binding)
    route['runner_binding']['sha256'] = replace(native_path, native)
    return dict(
        row, packaged_adapter_sha256=row['adapter_sha256'], adapter_sha256=replace(root, route)
    )


def prepare_runtime(row, base, store):
    if 'expanded_cache' in row:
        cfg = row['expanded_cache']
        dst = local(base, cfg['dest'])
        dst.parent.mkdir(parents=True, exist_ok=True)
        install_tree(local(store, cfg['archive']), dst, cfg)
    if 'module_cache' in row:
        return relocate(row, base, local(store.parent, 'gomod'))
    return row
