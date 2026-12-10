"""Generate main140_score_locks.json rows for R1 v4.2 / R2 v2(.1) from the frozen packages.

Read-only on packages. Never runs a scorer. Reuses the package's own scorer
(artifact_adapter loader, safe_extract_archive, source_tree_sha256) and replays
prepare_case.py --git (git init / add --all / write-tree) for baseline_tree.

usage: python3 gen_locks.py --spec spec.json --existing main140_score_locks.json --out OUT_DIR
spec: {"tracks": [{"track": "R1", "package": "...", "release": "r1-v4.2",
                    "case_version": "...", "cases": [...],
                    "runner_cases": [...],
                    "native_result_cases": {"CASE": "contractedge.case_score.v2"}}, ...]}
# runner_cases is optional: runner-entry cases to lock.
# native_result_cases is optional and only for runner_cases whose runner writes a native result record
# instead of the status/reason_code/adapter_sha256 contract; the lock then carries result_contract.
"""
import argparse
import collections
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import importlib.util

SYSTEM = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Same source files the launcher and the permission probe use for the opt-in native result contract.
score_permission_tools = _load('score_permission_tools', SYSTEM / 'release/score_permission_tools.py')
native_score_result = _load('native_score_result',
                            SYSTEM / 'src/contractedge/graph_repair/harness/native_score_result.py')

TOOL_FILES = ['case_runner.py', 'score_case.py'] + ['scorer/' + n for n in (
    '__init__.py', 'artifact_adapter.py', 'artifact_cli.py', 'artifact_scoring.py', 'cli.py',
    'executor.py', 'isolation.py', 'model.py', 'patches.py', 'scoring.py')]


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def git_tree(source):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
    run = lambda *a: subprocess.run(['git', '-C', str(source), *a], env=env, check=True,
                                    stdout=subprocess.PIPE, text=True).stdout.strip()
    run('init', '--quiet')
    run('config', '--local', 'gc.auto', '0')
    run('add', '--all')
    run('-c', 'user.name=Benchmark', '-c', 'user.email=benchmark@localhost',
        'commit', '--quiet', '-m', 'Public Broken snapshot')
    tree = run('rev-parse', 'HEAD^{tree}')
    shutil.rmtree(source / '.git')
    return tree


def pick_sample(source, adapter):
    files = sorted(p.relative_to(source).as_posix() for p in source.rglob('*')
                   if p.is_file() and not p.is_symlink() and '.git' not in p.relative_to(source).parts)
    allowed = [g for g in adapter.patchable_paths if g != '**']
    forbidden = list(adapter.forbidden_paths)
    ok = lambda f: not any(fnmatch.fnmatch(f, g) for g in forbidden)
    for glob in allowed:
        hits = [f for f in files if (f == glob or fnmatch.fnmatch(f, glob)) and ok(f)]
        if hits:
            return hits[0], 'first file matching patchable path ' + glob
    hits = [f for f in files if ok(f) and not f.startswith('.')]
    return hits[0], 'first sorted regular source file (no concrete patchable path)'


def tree_size(root):
    n, b = 0, 0
    for p in root.rglob('*'):
        n += 1
        if p.is_file() and not p.is_symlink():
            b += p.stat().st_size
    return {'bytes': b, 'inodes': n}


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--spec', type=Path, required=True)
    cli.add_argument('--existing', type=Path, required=True)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--only', nargs='*')
    args = cli.parse_args()
    spec = json.loads(args.spec.read_text())
    existing = json.loads(args.existing.read_text())
    floors_count = collections.Counter(json.dumps(v['resource_floors'], sort_keys=True) for v in existing.values())
    default_floors = json.loads(floors_count.most_common(1)[0][0])
    ref_tools = collections.Counter(json.dumps(v['score_admin_lock']['tools'], sort_keys=True)
                                    for v in existing.values() if len(v['score_admin_lock']['tools']) == 12)
    ref_tools = json.loads(ref_tools.most_common(1)[0][0])
    args.out.mkdir(parents=True, exist_ok=True)
    rows, report = {}, {}
    for track in spec['tracks']:
        pkg = Path(track['package']).resolve(strict=True)
        tools_root = pkg / 'tools'
        sys.path.insert(0, str(tools_root))
        from scorer import artifact_adapter, executor  # noqa: E402  (package's own scorer)
        tools = {n: sha(tools_root / n) for n in TOOL_FILES}
        eval_root = pkg / 'evaluation'
        manifest = {}
        for line in (eval_root / 'manifest.jsonl').read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                if row['case_id'] in manifest:
                    raise ValueError(f"duplicate manifest row {row['case_id']}")
                manifest[row['case_id']] = row
        for case in track['cases']:
            if args.only and case not in args.only:
                continue
            mrow = manifest[case]  # same resolution as the package's score_case.py
            runner_deps = None
            if 'runner_entry' in mrow:
                # score_case.py dispatches these to case_runner. A runner-entry case can only be
                # locked when its adapter is an artifact adapter that score_permission_tools can
                # load; the lock then also has to list every file the runner entry pins.
                try:
                    if case not in track.get('runner_cases', []):
                        raise ValueError('runner-entry case not opted in by the spec')
                    if case not in track.get('native_result_cases', {}):
                        artifact_adapter.load_artifact_adapter(eval_root / mrow['adapter'])
                except Exception:  # noqa: BLE001  (not opted in, or not an artifact adapter v2/v3)
                    report[case] = {'track': track['track'], 'status': 'SKIPPED_RUNNER_ENTRY',
                                    'runner_entry': mrow['runner_entry'],
                                    'runner_entry_sha256': mrow['runner_entry_sha256'],
                                    'adapter': mrow['adapter'], 'adapter_sha256': mrow['adapter_sha256']}
                    print(case, 'SKIPPED_RUNNER_ENTRY', flush=True)
                    continue
                entry_path = eval_root / mrow['runner_entry']
                if sha(entry_path) != mrow['runner_entry_sha256']:
                    raise ValueError(f'{case}: runner entry differs from evaluation manifest')
                entry_prefix = Path(mrow['runner_entry']).parent.as_posix()
                runner_deps = {mrow['runner_entry']: mrow['runner_entry_sha256']}
                for dep, digest in sorted(json.loads(entry_path.read_text())['immutable_files_sha256'].items()):
                    if sha(entry_path.parent / dep) != digest:
                        raise ValueError(f'{case}: runner dependency {dep} differs from its pin')
                    runner_deps[f'{entry_prefix}/{dep}'] = digest
            adapter_rel = Path(mrow['adapter'])
            base = eval_root / adapter_rel.parent
            adapter_name = adapter_rel.name
            if sha(eval_root / adapter_rel) != mrow['adapter_sha256']:
                raise ValueError(f'{case}: adapter differs from evaluation manifest')
            contract = track.get('native_result_cases', {}).get(case)
            if contract is None:
                adapter = artifact_adapter.load_artifact_adapter(eval_root / adapter_rel)
            else:
                # Opt-in native result contract: the adapter is not an artifact adapter, so read the
                # same view the permission probe uses, and record the contract in the lock.
                if contract not in native_score_result.SUPPORTED_CONTRACTS:
                    raise ValueError(f'{case}: unsupported result contract {contract}')
                adapter = score_permission_tools.native_adapter(eval_root / adapter_rel)
            native = mrow.get('adapter_runtime_case_id', case)
            if adapter.case_id not in {case, native}:
                raise ValueError(f'{case}: adapter case_id {adapter.case_id}')
            rel = [adapter_name, adapter.broken_archive,
                   *([] if contract else [adapter.evaluator_archive]),
                   *[m['archive'] for m in adapter.public_mounts]]
            prefix = adapter_rel.parent.as_posix()
            evaluation = {f'{prefix}/{r}': sha(base / r) for r in rel}
            for name, digest in (runner_deps or {}).items():
                if evaluation.setdefault(name, digest) != digest:
                    raise ValueError(f'{case}: {name} has two different pins')
            broken = base / adapter.broken_archive
            if sha(broken) != adapter.broken_sha256:
                raise ValueError(f'{case}: broken archive digest differs from adapter')
            with tempfile.TemporaryDirectory(prefix='locks-') as tmp:
                tmp = Path(tmp)
                src = executor.safe_extract_archive(broken, tmp / 'a', adapter.broken_sha256)
                physical = executor.source_tree_sha256(src)
                size = tree_size(src)
                sample, sample_rule = pick_sample(src, adapter)
                src2 = executor.safe_extract_archive(broken, tmp / 'b', adapter.broken_sha256)
                baseline_tree = git_tree(src2)
            mounts = sum((base / m['archive']).stat().st_size for m in adapter.public_mounts)
            images = {adapter.image_digest: adapter.image_digest}
            if contract is None:
                images[adapter.evaluator_image_digest] = adapter.evaluator_image_digest
            rows[case] = {
                'case_version': track['case_version'],
                'resource_floors': default_floors,
                'score_admin_lock': {
                    'entry': 'score_case.py', 'evaluation': evaluation,
                    'runtime_resources': dict(adapter.resources), 'sample': sample,
                    'source_mount_mode': adapter.source_mount_mode, 'tools': tools,
                    **({'result_contract': contract} if contract else {})},
                'score_identity': {'adapter_sha256': evaluation[f'{prefix}/{adapter_name}'],
                                   'baseline_tree': baseline_tree,
                                   'broken_source_sha256_with_permissions': physical},
                'score_images': images,
                'score_public_identity': {adapter_name: evaluation[f'{prefix}/{adapter_name}'],
                                          'broken-source.tar.gz': adapter.broken_sha256},
                'score_published_release': track['release'],
            }
            report[case] = {'track': track['track'], 'status': 'GENERATED', 'sample_rule': sample_rule,
                            'adapter_native_case_id': adapter.case_id,
                            'tools_differ_from_r3_r5_locks': sorted(k for k in tools if tools[k] != ref_tools.get(k)),
                            'resource_floors': 'DEFAULT_COPIED_UNREVIEWED',
                            'broken_extracted': size, 'public_mount_archive_bytes': mounts,
                            'images': [adapter.image] if contract else [adapter.image, adapter.evaluator_image],
                            **({'result_contract': contract} if contract else {}),
                            **({'runner_entry': mrow['runner_entry'],
                                'runner_pinned_files_in_lock': len(runner_deps)} if runner_deps else {})}
            print(case, baseline_tree[:12], physical[:12], sample, flush=True)
        sys.path.remove(str(tools_root))
        for m in [m for m in sys.modules if m == 'scorer' or m.startswith('scorer.')]:
            del sys.modules[m]
    (args.out / 'r1r2_score_locks.json').write_text(json.dumps(rows, indent=2, sort_keys=True) + '\n')
    (args.out / 'r1r2_score_locks.report.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print('rows', len(rows))


if __name__ == '__main__':
    main()
