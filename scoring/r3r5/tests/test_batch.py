"""All tests here are synthetic. They require neither a token nor Docker nor the release tar."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import ce90_assets as assets
import ce90_engine as eng
import ce90_run as batches
import ce90_pack as packing
import score


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.catalog = score.catalog()
        self.r = self.catalog['cases'][6]
        self.k = self.r['case_id']
        self.name = 'swe-agent'
        self.dst = self.root / 'handoff' / self.name / self.k
        self.dst.mkdir(parents=True)
        self.patch = self.dst / 'candidate.patch'
        self.patch.write_bytes(b'')
        self.md = eng.submission(self.r, self.name, b'')
        self.label = self.dst / 'submission.json'
        self.label.write_bytes(eng.encoded(self.md))

    def test_select(self):
        for options, n in [
            (['--all'], 90),
            (['--batch', '2'], 40),
            (['--batch', '3'], 50),
            (['--track', 'R5'], 30),
            (['--case', self.k, '--case', '150'], 2),
        ]:
            selected = score.selected(self.catalog, score.parser().parse_args(['list'] + options))
            self.assertEqual(len(selected), n)
        for args in [['--case', '60'], ['--case', '67', '--case', self.k], ['--case', 'BAD']]:
            with self.assertRaises(ValueError):
                score.selected(self.catalog, score.parser().parse_args(['list'] + args))

    def test_public_export(self):
        import csv
        from collections import Counter

        with (HERE / 'CASES.csv').open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 90)
        self.assertEqual(
            Counter((r['primary_class'], int(r['batch'])) for r in rows),
            {('R3', 2): 30, ('R4', 2): 10, ('R4', 3): 20, ('R5', 3): 30},
        )
        renamed = {
            'score_release': 'release',
            'packaged_adapter_sha256': 'adapter_sha256',
            'reference_timeout_seconds': 'timeout',
        }
        for record, raw in zip(rows, self.catalog['cases']):
            self.assertTrue(
                {
                    'position',
                    'case_id',
                    'case_version',
                    'score_release',
                    'packaged_adapter_sha256',
                    'source_adapter_sha256',
                    'source_sha256',
                    'task_manifest_sha256',
                }
                <= set(record)
            )
            for key, value in record.items():
                self.assertEqual(value, str(raw[renamed.get(key, key)]))
        self.assertEqual(rows[124 - 61]['score_release'], 'v1-ce-v3.3-20261124')
        self.assertEqual(rows[124 - 61]['case_id'], 'CRI-O-7954')

    def test_compare_keeps_unknown_and_checks_same_selection(self):
        def report(method, statuses):
            rows = []
            for r, state in zip(self.catalog['cases'], statuses):
                rows.append(
                    dict(
                        position=r['position'],
                        case_id=r['case_id'],
                        primary_class=r['primary_class'],
                        status=state,
                        behavior=state if state in eng.PAIR else 'UNKNOWN',
                        patch_sha256='0' * 64 if state != 'MISSING' else None,
                    )
                )
            return batches.build_summary(
                dict(method=method, manifest_sha256=score.MANIFEST_SHA256), rows
            )

        left = report('baseline', ['SEMANTIC_FAIL', 'BUILD_FAIL', 'MISSING'])
        right = report('research', ['PASS', 'PASS', 'SEMANTIC_FAIL'])
        matching = batches.comparison(left, right, self.root / 'pairs')
        self.assertEqual((matching['planned'], matching['comparable']), (3, 1))
        self.assertEqual(
            matching['outcomes'],
            {'SEMANTIC_FAIL/PASS': 1, 'UNKNOWN/PASS': 1, 'UNKNOWN/SEMANTIC_FAIL': 1},
        )
        self.assertFalse(matching['cases'][2]['same_patch'])
        for mismatched in (
            dict(right, manifest_sha256='1' * 64),
            dict(right, cases=right['cases'][:-1]),
        ):
            with self.assertRaises(ValueError):
                batches.comparison(left, mismatched, self.root / 'mismatched')
        self.assertFalse((self.root / 'mismatched').exists())

    def test_adapter_dependencies(self):
        row = self.catalog['cases'][137 - 61]
        prefix = 'evaluation/' + str(Path(row['adapter']).parent) + '/'
        spec = dict(
            case_id=row['case_id'],
            broken_archive='broken-source.tar.gz',
            evaluator_archive='isolated-oracle-v2.tar.gz',
            public_mounts=[{'archive': 'behavior-bridge-v2.tar.gz'}],
        )
        files = row['files']
        spec['broken_sha256'] = files[prefix + spec['broken_archive']][0]
        spec['evaluator_sha256'] = files[prefix + spec['evaluator_archive']][0]
        spec['public_mounts'][0]['sha256'] = files[prefix + 'behavior-bridge-v2.tar.gz'][0]
        spec['image_digest'] = spec['evaluator_image_digest'] = next(iter(row['images'].values()))
        score.verify_adapter_inputs(row, spec)
        for name in ('broken-source.tar.gz', 'isolated-oracle-v2.tar.gz', 'behavior-bridge-v2.tar.gz'):
            with self.subTest(name=name):
                altered = files.copy()
                del altered[prefix + name]
                with self.assertRaises(ValueError):
                    score.verify_adapter_inputs(dict(row, files=altered), spec)
                altered[prefix + name] = ['0' * 64, 80]
                with self.assertRaises(ValueError):
                    score.verify_adapter_inputs(dict(row, files=altered), spec)
        for bad in (
            dict(spec, case_id='not-this-case'),
            dict(spec, evaluator_image_digest='0' * 64),
            dict(spec, broken_archive='../broken-source.tar.gz'),
        ):
            with self.assertRaises(ValueError):
                score.verify_adapter_inputs(row, bad)

    def test_manifest_includes_late_bound_legacy_inputs(self):
        for n in (133, 137, 144, 146):
            r = self.catalog['cases'][n - 61]
            prefix = 'evaluation/' + str(Path(r['adapter']).parent) + '/'
            for suffix in ('behavior-bridge-v2.tar.gz', 'isolated-oracle-v2.tar.gz'):
                self.assertIn(prefix + suffix, r['files'])

    def test_full_version_binding(self):
        m = self.catalog
        public, attached, refs = score.requirements(m, m['cases'])
        self.assertEqual(public, m['objects'])
        self.assertEqual(attached, m['kit'])
        self.assertEqual(set(refs.values()), set(m['images']))
        self.assertEqual(len(m['images']), 13)
        self.assertEqual(len(set(r['entry'] for r in m['cases'])), 3)
        self.assertEqual(len({r['task_manifest_sha256'] for r in m['cases']}), 90)
        for row in m['cases']:
            files = row['files']
            self.assertIn('tools/' + row['entry'], files)
            self.assertEqual(files['evaluation/' + row['adapter']][0], row['adapter_sha256'])
            self.assertIn(row['source_sha256'], [t[0] for t in files.values()])
            objects, contents, refs = score.requirements(m, [row])
            for name, (h, size) in files.items():
                self.assertFalse(name.endswith(('.patch', '.pyc', '.fixed', 'fixed-source.tar.gz')))
                if h in objects:
                    self.assertEqual(objects[h]['bytes'], size)
                elif h in contents:
                    self.assertEqual(contents[h], size)
                else:
                    self.assertEqual(h, row['public_pack']['sha256'])
                    self.assertEqual(size, row['public_pack']['bytes'])

    def test_folder_options_and_missing(self):
        for directory in [self.root, self.root / 'handoff', self.root / 'handoff' / self.name]:
            p, md = batches.incoming(self.r, self.name, [directory])
            self.assertEqual((p, md), (b'', self.md))
        self.assertIsNone(batches.incoming(self.r, 'openhands-codeact', [self.root]))
        self.label.unlink()
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root])

    def test_changed_patch_or_version_rejected(self):
        self.patch.write_bytes(b'x')
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root])
        self.patch.write_bytes(b'')
        self.label.write_bytes(eng.encoded({**self.md, 'git_tree': '0' * 40}))
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root])
        self.label.write_text('null')
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root])

    def test_redirect_and_duplicate_rejected(self):
        redirected = self.root / 'alt'
        redirected.write_bytes(self.label.read_bytes())
        self.label.unlink()
        self.label.symlink_to(redirected)
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root])
        for name in ['../../other', '.', 'a/../b', '/abs', '*', 'crazy spaces']:
            with self.assertRaises(ValueError):
                batches.incoming(self.r, name, [self.root])
        for data in [b'{"case_id":1,"case_id":2}', b'{"x":NaN}', b'Infinity']:
            with self.assertRaises(ValueError):
                eng.parse(data)

    def test_two_root_duplicates(self):
        second = self.root / 'unrelated' / self.name / self.k
        second.mkdir(parents=True)
        with self.assertRaises(ValueError):
            batches.incoming(self.r, self.name, [self.root, self.root / 'unrelated'])

    def test_snapshot_is_copy_and_changed_object_is_rejected(self):
        public = self.root / 'store'
        pack = self.root / 'payload'
        public.mkdir()
        pack.mkdir()
        h = hashlib.sha256(b'input').hexdigest()
        (public / h).write_bytes(b'input')
        row = dict(adapter='adapter', adapter_sha256=h, files={'evaluation/adapter': [h, 5]})
        with eng.stage(row, public, pack, self.root) as scratch:
            (scratch / 'evaluation/adapter').write_bytes(b'other')
        self.assertEqual((public / h).read_bytes(), b'input')
        (public / h).write_bytes(b'other')
        with self.assertRaises(ValueError), eng.stage(row, public, pack, self.root):
            pass

    def test_tar_pinning_and_no_path_extraction(self):
        member = dict(name='measurement/data', bytes=3, mode=0o644)
        data = packing.package([member], lambda r: b'abc')
        self.assertEqual(data, packing.package([member], lambda r: b'abc'))
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as t:
            self.assertEqual(t.extractfile(member['name']).read(), b'abc')
        tar = self.root / 'test.tar'
        with tarfile.open(tar, mode='w:') as t:
            mi = tarfile.TarInfo('../../escape')
            mi.size = 3
            t.addfile(mi, io.BytesIO(b'abc'))
        with self.assertRaises(ValueError):
            assets.unpack_members(tar, {'expected': ('1' * 64, 3)}, self.root)
        self.assertFalse((self.root / 'escape').exists())
        bad = dict(tag='baseline100-public-20261214', name='../../evil.tar', bytes=3, sha256='0' * 64)
        with self.assertRaises(ValueError):
            assets.download(bad, self.root, True)

    def test_offline_has_no_network(self):
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('network')):
            spec = next(iter(self.catalog['sources'].values()))
            with self.assertRaises(ValueError):
                assets.download(spec, self.root, True)
            with self.assertRaises(ValueError):
                assets.download({**spec, 'tag': 'latest'}, self.root, False)

    def test_result_aggregation_and_recheck(self):
        out = self.root / 'run'
        out.mkdir()
        rows = [self.r, self.catalog['cases'][7]]
        inputs = batches.batch_inputs(rows, self.name, [self.root])
        plan = batches.make_plan(rows, self.name, inputs, score.MANIFEST_SHA256)
        (out / 'PLAN.json').write_bytes(eng.encoded(plan))

        def call(argv, cwd, base, timeout):
            (base / 'STARTED.json').write_bytes(b'{}')
            p = base / 'independent-score'
            p.mkdir()
            raw = dict(
                case_id=self.k,
                status='PASS',
                reason_code='ALL_EXPECTED_CELLS_MATCH',
                patch_sha256=self.md['patch_sha256'],
                adapter_sha256=self.r['adapter_sha256'],
            )
            (p / 'score.json').write_bytes(eng.encoded(raw))
            return 0

        with mock.patch.object(eng, 'supervise', call):
            result = eng.evaluate(self.r, out / self.k, self.root, self.md, b'')
        self.assertEqual(result['status'], 'PASS')
        plan0, details = batches.load_run(out, self.catalog, score.MANIFEST_SHA256)
        summary = batches.aggregate(plan0, details, out)
        self.assertEqual(summary['totals']['counts'], {'PASS': 1, 'MISSING': 1})
        self.assertEqual(summary['totals']['pass_per_planned'], 0.5)
        self.assertEqual(summary['totals']['pass_per_decided'], 1)
        self.assertTrue((out / 'results.csv').is_file())
        with mock.patch.object(eng, 'supervise', side_effect=AssertionError('repeat')):
            n = batches.execute(
                self.catalog,
                score.MANIFEST_SHA256,
                rows,
                plan,
                inputs,
                out,
                self.root,
                self.root,
                self.root,
                True,
            )
            self.assertEqual(n, summary)
        result = out / self.k / 'independent-score/score.json'
        result.write_bytes(result.read_bytes() + b'\n')
        with self.assertRaises(ValueError):
            batches.load_run(out, self.catalog, score.MANIFEST_SHA256)

    def test_time_policy_retains_each_explicit_limit(self):
        rows = self.catalog['cases']
        self.assertEqual(sum(eng.process_limit(r) is None for r in rows), 71)
        for r in rows:
            if r['entry'] != 'score_case.py':
                self.assertEqual(eng.process_limit(r), r['timeout'])
        self.assertIsNone(eng.process_limit(rows[84 - 61]))
        self.assertEqual(eng.process_limit(rows[79 - 61]), 6540)
        data = eng.ledger(
            [
                {'status': 'PASS', 'above_reference_time': True},
                {'status': 'PASS', 'above_reference_time': False},
            ]
        )
        self.assertEqual(data['above_reference_time'], 1)
        self.assertEqual(data['pass_within_reference_time'], 1)
        with self.assertRaises(ValueError):
            eng.process_limit(dict(rows[0], timeout=1))

    def test_timeout_is_not_failure(self):
        with mock.patch.object(eng, 'supervise', side_effect=subprocess.TimeoutExpired('scorer', 1)):
            rec = eng.evaluate(self.r, self.root / 'timeout', self.root, self.md, b'')
        self.assertEqual((rec['status'], rec['behavior']), ('NOT_SCORED', 'UNKNOWN'))
        self.assertEqual(rec['reason'], 'SCORER_TIMEOUT')

    def test_no_misleading_aggregate(self):
        rec = dict(
            case_id=self.k,
            position=67,
            primary_class='R3',
            behavior='PASS',
            patch_sha256=self.md['patch_sha256'],
            status='PASS',
        )
        left = batches.build_summary(dict(method=self.name, manifest_sha256='x'), [rec])
        right = batches.build_summary(
            dict(method='alternate', manifest_sha256='x'),
            [dict(rec, behavior='UNKNOWN', status='BUILD_FAIL')],
        )
        summary = batches.comparison(left, right, self.root / 'compare')
        self.assertEqual(summary['comparable'], 0)
        self.assertEqual(summary['outcomes'], {'PASS/UNKNOWN': 1})
        with self.assertRaises(ValueError):
            batches.comparison(left, {**right, 'manifest_sha256': 'y'}, self.root / 'bad')


if __name__ == '__main__':
    unittest.main()
