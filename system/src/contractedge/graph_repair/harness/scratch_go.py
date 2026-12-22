"""Let a Go run compile its own temporary test against the current candidate (investigation-window-v12).

Compile-only routes publish the complete offline module cache as an input archive, but the method
shell starts with an empty one. The controller places one helper script in the disposable per-run
cache directory. The model may use it; nothing runs by itself, the source stays read-only and no
result here is reported as a public or independent check.
"""
from pathlib import Path
import tarfile

SMALL = 262144
NAME = 'try.sh'
MOUNT = '/ce-cache'

SCRIPT = r'''#!/bin/sh
# try.sh deps                     unpack the published module cache only
# try.sh PACKAGE_DIR FILE_test.go  run one temporary test file inside a package of /testbed
set -eu
C=/ce-cache; D=$C/deps
export PATH="/usr/local/go/bin:$PATH" GOMODCACHE=$D/mod GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOWORK=off CGO_ENABLED=0 GOFLAGS=-buildvcs=false
if [ ! -f $D/.ready ]; then
  [ ! -d $D ] || { chmod -R u+w $D; rm -rf $D; }
  mkdir -p $D/mod
  for a in @ARCHIVES@; do tar xzf "/inputs/$a" --no-same-owner --strip-components=1 -C $D/mod; done
  chmod -R u+w $D
  touch $D/.ready
  echo "Dependency sources are in $D/mod"
fi
[ "$1" != deps ] || exit 0
pkg=${1#/testbed/}; pkg=${pkg#./}; pkg=${pkg%/}; file=$2; shift 2
[ -d "/testbed/$pkg" ] || { echo "No package directory $pkg"; exit 2; }
root=$pkg
while [ ! -f "/testbed/$root/go.mod" ]; do
  [ "$root" != . ] || { echo "No go.mod above $pkg"; exit 2; }
  root=$(dirname "$root")
done
{ printf '{"Replace":{'
  for f in "/testbed/$pkg"/*_test.go; do [ ! -e "$f" ] || printf '"%s":"",' "$f"; done
  printf '"/testbed/%s/zz_scratch_test.go":"%s"}}' "$pkg" "$(readlink -f "$file")"; } > $D/overlay.json
cd "/testbed/$root"
rel=${pkg#"$root"}; rel=./${rel#/}
[ "$root" != . ] || rel=./$pkg
if [ -d vendor ]; then
  exec go test -vet=off -count=1 -v -overlay=$D/overlay.json "$@" "$rel"
fi
cp go.mod $D/m.mod
cat go.sum $C/extra.sum 2>/dev/null | sort -u > $D/m.sum || true
exec go test -vet=off -count=1 -v -modfile=$D/m.mod -overlay=$D/overlay.json "$@" "$rel"
'''

GUIDE = (
    '\n\n## Temporary Go tests\n\nThe shell starts without any Go module, so plain go build, go doc and searches for dependency '
    'sources find nothing. The published modules are available through one helper:\n\n'
    '```bash\nsh /ce-cache/try.sh deps\n```\n\nThis unpacks them to /ce-cache/deps/mod, where you can read what a dependency really does '
    'instead of recalling it. To settle a doubt about behavior, write one in-package test outside the repository that covers the '
    'changed case, its control and the hardest input the task allows (repeated, mixed, nested, empty or removed values), and '
    'run it against the current candidate:\n\n'
    "```bash\ncat > /ce-cache/x_test.go <<'EOF'\npackage example\nimport \"testing\"\nfunc TestX(t *testing.T) { /* fictional */ }\nEOF\n"
    'sh /ce-cache/try.sh ./path/to/example /ce-cache/x_test.go\n```\n\n'
    "The package's own test files are left out, so use the standard library and modules the source already imports. The first compile "
    'can take minutes. If it times out, run the same command again; the cache is kept. This is optional and is not the public check.'
)
REVIEW = (' If the doubt is about runtime behavior, one temporary test with /ce-cache/try.sh that feeds exactly the inputs '
          'you named settles it.')


def _is_module_cache(path):
    try:
        with tarfile.open(path, 'r|gz') as stream:
            for count, item in enumerate(stream):
                if '/cache/download/' in item.name or '/@v/' in item.name:
                    return True
                if count >= 40:
                    return False
    except (tarfile.TarError, OSError, EOFError):
        pass
    return False


def plan(inputs):
    """Archives holding a Go module cache and any additional published go.sum lines, or None."""
    archives, sums = [], set()
    for path in sorted(Path(inputs).rglob('*.tar.gz')):
        if path.is_symlink() or not path.is_file():
            continue
        name = path.relative_to(inputs).as_posix()
        if not all(c.isalnum() or c in '._/-' for c in name):
            continue
        if path.stat().st_size > SMALL:
            if _is_module_cache(path):
                archives.append(name)
            continue
        try:
            with tarfile.open(path, 'r:gz') as stream:
                for item in stream:
                    if item.isfile() and item.name.rsplit('/', 1)[-1] == 'go.sum' and item.size <= 4 * SMALL:
                        sums.update(stream.extractfile(item).read().decode('utf-8', 'replace').splitlines())
        except (tarfile.TarError, OSError, EOFError):
            continue
    return {'archives': archives, 'sums': sorted(s for s in sums if s.strip())} if archives else None


def install(spec, cache_root):
    root = Path(cache_root)
    (root / 'extra.sum').write_text(''.join(line + '\n' for line in spec['sums']))
    (root / NAME).write_text(SCRIPT.replace('@ARCHIVES@', ' '.join(spec['archives'])))
    for name in ('extra.sum', NAME):
        (root / name).chmod(0o644)
