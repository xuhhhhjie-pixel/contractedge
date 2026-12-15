"""Offline release tests. They must not call any method, container service or evaluator."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / 'tools'))
import ce3 as ce
from scorer.executor import safe_extract_archive, source_tree_sha256


def digest(content):
    return hashlib.sha256(content).hexdigest()


def add_file(arc, path, body):
    entry = tarfile.TarInfo(path)
    entry.size = len(body)
    entry.mode = 0o644
    arc.addfile(entry, io.BytesIO(body))


def tiny_release(directory):
    cid = 'TEST-123'
    root = 'R1/tasks/' + cid
    payload = directory / 'source.tar.gz'
    with tarfile.open(payload, 'w:gz') as a:
        add_file(a, 'source/a.yaml', b'color: red\n')
        add_file(a, 'source/protected.yaml', b'name: keep\n')
        add_file(a, 'source/.gitignore', b'ignored\n')
        add_file(a, 'source/ignored', b'untracked\n')
    body = {'source.tar.gz': payload.read_bytes(), 'task.yaml': b'requirement: test\n',
            'environment.json': ce.wire({'runtime_image': 'tiny-image'}).encode()}
    index = dict(case_id=cid, files=sorted(body), source_sha256=digest(body['source.tar.gz']),
                 file_sha256={n: digest(b) for n, b in body.items()})
    body['manifest.json'] = ce.wire(index).encode()
    cache = directory / 'cache'
    cache.mkdir()
    package = cache / 'tiny.tar'
    with tarfile.open(package, 'w') as arc:
        for name, b in body.items():
            add_file(arc, root + '/' + name, b)
    archive = dict(name=package.name, batch=1, sha256=ce.sha(package), bytes=package.stat().st_size)
    row = dict(case_id=cid, position=1, batch=1, batch_position=1, unit=1, seed=1,
               primary_class='R1', case_version='tiny', requirement='Change the color.',
               allowed_paths=['*.yaml'], forbidden_paths=['protected*'], runtime_image='tiny-image',
               runtime_config='environment.json', source_sha256=index['source_sha256'],
               task_manifest_sha256=digest(body['manifest.json']), task_path=root,
               public_route='unavailable', public_scenario=None, dedicated_runner=None,
               asset=package.name, files={n: dict(bytes=len(b), sha256=digest(b), mode=0o644)
                                        for n, b in body.items()})
    repo = safe_extract_archive(payload, directory / 'source', row['source_sha256'])
    row['normalized_tree_sha256'] = source_tree_sha256(repo)
    ce.git(repo, 'init', '-q')
    ce.git(repo, 'add', '--all')
    row['git_tree'] = ce.git(repo, 'write-tree').decode().strip()
    return {'archives': [archive], 'images': []}, [row], cache


class ReleaseTests(unittest.TestCase):
    def test_full_manifest(self):
        lock, rows = ce.catalog()
        self.assertEqual([r['position'] for r in rows], list(range(101, 151)))
        self.assertEqual([r['batch_position'] for r in rows], list(range(1, 51)))
        self.assertEqual([r['unit'] for r in rows], [u for u in range(51, 76) for _ in range(2)])
        self.assertEqual([r['seed'] for r in rows], [2026121200 + r['unit'] for r in rows])
        self.assertEqual((len(lock['archives']), len(lock['images'])), (18, 8))
        self.assertEqual(sum(len(r['files']) for r in rows), 471)
        self.assertEqual(rows[0]['case_id'], 'R4-EXTERNAL-SECRETS-6933')
        self.assertEqual(rows[-1]['case_id'], 'RW-HAPROXY-HASH-NUMERIC-001')
        self.assertEqual(ce.collections.Counter(r['public_route'] for r in rows),
                         {'published-build': 33, 'published-bridge': 9, 'published-dedicated': 8})
        self.assertEqual(ce.collections.Counter(ce.runner_kind(r) for r in rows),
                         {'shared': 42, 'contract': 3, 'haproxy': 3, 'otel': 1, 'openclaw': 1})
        self.assertEqual(len(ce.selected_images(lock, rows)), 8)
        changes = ce.read(HERE / 'index-differences.json')
        self.assertEqual(len(changes), 8)
        self.assertEqual({c for c, x in changes.items()
                          if x['effective_source_sha256'] != x['index_broken_source_sha256']},
                         {'RW-COREDNS-7562', 'RW-KYVERNO-17310'})
        self.assertEqual(sum(x['bytes'] for x in lock['images'] + lock['archives']), 8390513152)
        self.assertEqual(lock['batches'][0]['origin_round_sha256'],
                         'fdd44968285949f6f07996f65bccd356580e86ff95daed328698b53ea76d1a08')
        for r in rows:
            self.assertTrue({'task.yaml', 'manifest.json', 'source.tar.gz'} <= set(r['files']))
            for name in r['files']:
                self.assertFalse(set(Path(name).parts) & {'private', 'evaluation', 'gt.json', 'admin'})
                self.assertNotIn(Path(name).suffix, {'.patch', '.diff', '.key'})
            for k in ('source_sha256', 'task_manifest_sha256', 'normalized_tree_sha256'):
                self.assertRegex(r[k], r'^[a-f0-9]{64}$')
            self.assertEqual(r['source_sha256'], r['files']['source.tar.gz']['sha256'])
            self.assertEqual(r['task_manifest_sha256'], r['files']['manifest.json']['sha256'])
            if r['dedicated_runner']:
                runner = HERE / r['dedicated_runner']
                manifest = ce.read(runner.parent / 'manifest.json')
                self.assertEqual(manifest['case_id'], r['case_id'])
                self.assertFalse(manifest['private_materials_included'])
                self.assertEqual(ce.sha(runner), manifest['files_sha256'][runner.name])

    def test_public_commands_are_local(self):
        for p in (HERE / 'tools').rglob('*.py'):
            compile(p.read_bytes(), str(p), 'exec')
        self.assertEqual(ce.local_ref('contractedge/flb10720-builder@sha256:abc'), 'sha256:abc')
        self.assertEqual(ce.local_ref('golang@sha256:abc'), 'golang@sha256:abc')

    def test_cross_batch_membership(self):
        import json
        old = HERE.parent / 'baseline100'
        if not old.exists():
            self.skipTest('First two batches not checked out')
        _, rows = ce.catalog()
        first = [json.loads(line) for i in (1, 2)
                 for line in (old / f'batch-{i}.jsonl').read_text(encoding='utf-8').splitlines()]
        combined = first + rows
        self.assertEqual(len({r['case_id'] for r in combined}), 150)
        self.assertEqual([r['position'] for r in combined], list(range(1, 151)))
        self.assertEqual(ce.collections.Counter(r['primary_class'] for r in combined),
                         {f'R{i}': 30 for i in range(1, 6)})
        self.assertEqual(ce.read(old / 'release.json')['original_reference_profile'],
                         ce.read(HERE / 'release.json')['original_reference_profile'])

    def test_runner_protocols(self):
        _, rows = ce.catalog()
        for row in rows:
            kind = ce.runner_kind(row)
            with self.subTest(case=row['case_id'], kind=kind):
                plan = ce.observation_args(Path('inputs'), Path('tmp'), row, Path('out'))
                real = ce.observation_args(Path('inputs'), Path('tmp'), row, Path('out'),
                                           execute=True, lock_root=Path('lock'))
                self.assertNotIn('--execute', plan)
                self.assertEqual('--execute' in real, kind in {'contract', 'otel'})
                self.assertEqual('--lock-root' in real, kind in {'contract', 'haproxy'})
                self.assertEqual('--public-root' in real, kind in {'contract', 'otel'})
                self.assertEqual('--tools-root' in real, kind in {'contract', 'otel'})
                self.assertNotIn('--help', real)
                if kind in {'openclaw', 'haproxy'}:
                    self.assertEqual(plan[3:], ['--help'])
                if kind in {'contract', 'haproxy'}:
                    with self.assertRaisesRegex(ValueError, 'lock'):
                        ce.observation_args(Path('in'), Path('tmp'), row, Path('out'), execute=True)

    def test_unknown_runner_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unknown runner'):
            ce.runner_kind({'dedicated_runner': 'tools/not-registered.py',
                            'public_route': 'published-dedicated'})
        with self.assertRaisesRegex(ValueError, 'Missing'):
            ce.runner_kind({'dedicated_runner': None, 'public_route': 'published-dedicated'})

    def test_no_execute_during_smoke(self):
        import subprocess
        _, rows = ce.catalog()
        for r in rows:
            if not r['dedicated_runner']:
                continue
            path = HERE / r['dedicated_runner']
            result = subprocess.run([sys.executable, '-B', str(path), '--help'],
                                    text=True, capture_output=True, check=True, timeout=15)
            args = ce.observation_args(Path('data'), Path('temp'), r, Path('out'),
                                       execute=True, lock_root=Path('lock'))
            for opt in (x for x in args if x.startswith('--')):
                self.assertIn(opt, result.stdout)

    def test_ready_job_table_and_csv(self):
        import csv
        _, rows = ce.catalog()
        self.assertEqual(ce.generated(rows)['jobs.jsonl'].encode(),
                         (HERE / 'batch-3.jobs.jsonl').read_bytes())
        with (HERE / 'cases.csv').open(encoding='utf-8', newline='') as src:
            reader = csv.DictReader(src)
            self.assertEqual(list(reader), [{k: str(r[k]) for k in reader.fieldnames} for r in rows])
        for r in rows:
            self.assertEqual(ce.job(r)['public_task'], 'public/' + r['task_path'])
            self.assertEqual(ce.job(r)['dataset_tag'], 'baseline-batch3-public-20261215')

    def test_exact_dedicated_runner_set(self):
        _, rows = ce.catalog()
        actual = {r['case_id']: ce.runner_kind(r) for r in rows if r['dedicated_runner']}
        self.assertEqual(actual, {
            'R4-FLINK-OPERATOR-1168': 'contract', 'RW-ALLOY-6818': 'contract',
            'RW-ISTIO-2944': 'contract', 'RW-OPENCLAW-111511': 'openclaw',
            'RW-OTEL-OPERATOR-2171': 'otel', 'RW-HAPROXY-0D540394': 'haproxy',
            'RW-HAPROXY-REDIRECT-QS-001': 'haproxy', 'RW-HAPROXY-HASH-NUMERIC-001': 'haproxy'})

    def test_catalog_tampering(self):
        with patch.object(ce, 'TREE_SHA256', '0' * 64), self.assertRaisesRegex(ValueError, 'SHA-256'):
            ce.catalog()

    def test_resume_from_range(self):
        class Response(io.BytesIO):
            def geturl(self):
                return 'https://example.invalid/test'
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / 'fixture.tar'
            (cache / 'fixture.tar.part').write_bytes(b'123')
            obj = dict(name=dest.name, bytes=6, sha256=digest(b'123456'))
            response = Response(b'456')
            response.status = 206
            response.headers = {'Content-Range': 'bytes 3-5/6'}
            with patch('urllib.request.urlopen', return_value=response) as op:
                self.assertEqual(ce.download(obj, cache).read_bytes(), b'123456')
                self.assertEqual(op.call_args[0][0].get_header('Range'), 'bytes=3-')
            self.assertEqual(ce.download(obj, cache, offline=True), dest)
            dest.write_bytes(b'654321')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                ce.download(obj, cache, offline=True)

    def test_archive_denies_missing_extra_duplicate_and_links(self):
        for kind in ['missing', 'extra', 'twice', 'link', 'escape', 'hardlink']:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                arc = tmp / 'x.tar'
                item = {'task_path': 'd', 'files': {'ok': dict(bytes=1, mode=0o644)}}
                with tarfile.open(arc, 'w') as a:
                    if kind in ('extra', 'twice'):
                        add_file(a, 'd/ok', b'x')
                        add_file(a, 'd/other' if kind == 'extra' else 'd/ok', b'y')
                    elif kind in ('link', 'hardlink'):
                        info = tarfile.TarInfo('d/ok')
                        info.type = tarfile.SYMTYPE if kind == 'link' else tarfile.LNKTYPE
                        info.linkname = '../not-allowed'
                        a.addfile(info)
                    elif kind == 'escape':
                        add_file(a, '../escape', b'x')
                with self.assertRaises(ValueError):
                    ce.expand(arc, tmp / 'target', [item])
                self.assertFalse((tmp / 'escape').exists())


class InstallAndReplay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'data'
        self.root.mkdir()
        self.lock, self.rows, self.cache = tiny_release(self.base)
        self.r = self.rows[0]
        self.method = ce.METHODS[0]
        self.folder = self.root / 'batch-1'
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.install()

    def install(self):
        ce.install(self.root, self.cache, self.rows, self.lock, True, True, False)

    def work(self, method=None):
        return ce.prepare(self.root, self.r, method or self.method)

    def test_reinstall_and_tampering(self):
        self.install()
        task = self.folder / 'public' / self.r['task_path']
        (task / 'task.yaml').write_text('requirement: different\n')
        with self.assertRaises(ValueError):
            self.install()
        with self.assertRaises(ValueError):
            self.work()

    def test_explicitly_reject_missing_and_linked_inputs(self):
        task = self.folder / 'public' / self.r['task_path']
        (task / 'task.yaml').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            self.work()
        (task / 'task.yaml').symlink_to(self.base / 'source.tar.gz')
        with self.assertRaisesRegex(ValueError, 'link'):
            self.work()

    def test_manifests_and_extra_material(self):
        (self.folder / 'bad.patch').write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.install()
        (self.folder / 'public' / 'manifest.jsonl').write_text('{}\n')
        with self.assertRaisesRegex(ValueError, 'manifest row'):
            self.work()

    def test_bad_archive_never_accepted(self):
        (self.cache / 'tiny.tar').write_bytes(b'corrupt')
        alternate = self.base / 'second'
        alternate.mkdir()
        with self.assertRaisesRegex(ValueError, 'Size mismatch'):
            ce.install(alternate, self.cache, self.rows, self.lock, True, True, False)
        self.assertFalse((alternate / 'batch-1').exists())

    def test_git_ignore_is_respected_and_local_config_is_ignored(self):
        ignore_all = self.base / 'ignore'
        ignore_all.write_text('*\n')
        with patch.dict(os.environ, {'GIT_DEFAULT_HASH': 'sha256', 'GIT_CONFIG_COUNT': '1',
                        'GIT_CONFIG_KEY_0': 'core.excludesFile', 'GIT_CONFIG_VALUE_0': str(ignore_all)}):
            ws = self.work()
            repo = Path(ce.read(ws / 'agent.json')['repo'])
            self.assertIn(b'a.yaml', ce.git(repo, 'ls-files'))
            self.assertNotIn(b'ignored', ce.git(repo, 'ls-files'))
            with self.assertRaisesRegex(ValueError, 'overwrite'):
                self.work()

    def test_pin_git_and_physical_tree(self):
        wrong = dict(self.r, git_tree='0' * 40)
        with self.assertRaisesRegex(ValueError, 'Git tree'):
            ce.init_case(self.folder / 'public', wrong, self.base / 'wrong', self.method)
        wrong = dict(self.r, normalized_tree_sha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'source archive tree'):
            ce.init_case(self.folder / 'public', wrong, self.base / 'failed', self.method)

    def test_two_methods_and_independent_replay(self):
        left, right = (self.work(m) for m in ce.METHODS)
        a, b = (ce.read(w / 'agent.json') for w in (left, right))
        self.assertEqual(a['base_commit'], b['base_commit'])
        self.assertNotEqual(a['repo'], b['repo'])
        (Path(a['repo']) / 'a.yaml').write_text('color: blue\n')
        self.assertEqual((Path(b['repo']) / 'a.yaml').read_bytes(), b'color: red\n')
        # Simulate a method committing its solution. Neither that commit nor its index is trusted.
        ce.git(Path(a['repo']), '-c', 'user.name=CI', '-c', 'user.email=ci@localhost',
               'commit', '--quiet', '-am', 'candidate')
        for method in ce.METHODS:
            ce.collect(self.root, self.r, method)
            ce.audit(self.root, self.rows, method)
            with self.assertRaisesRegex(ValueError, 'already exists'):
                ce.collect(self.root, self.r, method)
        self.assertEqual(ce.audit_one(self.root, self.r, self.method), 'PATCH')
        self.assertEqual(ce.audit_one(self.root, self.r, ce.METHODS[1]), 'EMPTY')
        delivery = self.root / 'handoff' / self.method / self.r['case_id']
        path = delivery / 'submission.json'
        record = ce.read(path)
        self.assertEqual(record['independent_behavior'], 'NOT_SCORED')
        path.write_text(ce.wire(dict(record, method=ce.METHODS[1])))
        with self.assertRaisesRegex(ValueError, 'Wrong case'):
            ce.audit(self.root, self.rows, self.method)

    def test_illegal_edit_and_tampered_input(self):
        ws = self.work()
        repo = Path(ce.read(ws / 'agent.json')['repo'])
        (repo / 'protected.yaml').write_text('name: bad\n')
        with self.assertRaisesRegex(ValueError, 'forbidden'):
            ce.collect(self.root, self.r, self.method)
        (ws / 'problem.md').write_text('different')
        with self.assertRaisesRegex(ValueError, 'statement changed'):
            ce.collect(self.root, self.r, self.method)

    def test_external_patch(self):
        p = self.base / 'answer.patch'
        p.write_bytes(b'diff --git a/a.yaml b/a.yaml\n--- a/a.yaml\n+++ b/a.yaml\n'
                      b'@@ -1 +1 @@\n-color: red\n+color: blue\n')
        ce.collect(self.root, self.r, self.method, p)
        self.assertEqual(ce.audit_one(self.root, self.r, self.method), 'PATCH')
        with self.assertRaisesRegex(ValueError, 'Incomplete handoff'):
            ce.audit(self.root, self.rows, ce.METHODS[1])

    def test_no_implicit_correction_or_paid_driver(self):
        bad = self.base / 'bad.patch'
        bad.write_bytes(b'diff --git a/a.yaml b/a.yaml\n--- a/a.yaml\n+++ b/a.yaml\n'
                        b'@@ -1 +1 @@\n-color: old\n+color: new\n')
        with self.assertRaises(ValueError):
            ce.collect(self.root, self.r, self.method, bad)
        self.assertEqual(ce.audit_one(self.root, self.r, self.method), 'MISSING')
        with self.assertRaisesRegex(ValueError, 'Expected executable'):
            ce.run_batch(self.root, self.rows, self.method, bad)

    def test_batch_only_calls_fresh_cases(self):
        driver = self.base / 'fake-driver'
        driver.write_text('#!/bin/sh\nexit 0\n')
        driver.chmod(0o700)
        rows = [dict(self.r, case_id=f'test-{n}') for n in range(50)]
        with patch.object(ce, 'check_batch'), patch.object(ce, 'prepare', return_value=self.base) as prep, \
                patch.object(ce, 'audit_one', side_effect=['PATCH'] * 49 + ['MISSING']), \
                patch.object(ce, 'checked_workspace'), patch.object(ce, 'collect') as collect, \
                patch.object(ce.subprocess, 'run') as run:
            ce.run_batch(self.root, rows, self.method, driver)
            prep.assert_called_once_with(self.root, rows[49], self.method)
            run.assert_called_once_with([str(driver), str(self.base / 'agent.json')], check=True)
            collect.assert_called_once_with(self.root, rows[49], self.method, None)
        driver.write_text('#!/bin/sh\nexit 1\n')
        with patch.object(ce, 'check_batch'), self.assertRaisesRegex(ValueError, 'changed'):
            ce.run_batch(self.root, rows, self.method, driver)


if __name__ == '__main__':
    unittest.main()
