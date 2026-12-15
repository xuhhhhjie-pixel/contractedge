import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from ce90_engine import interpret, submission, expected, ledger
from ce90_assets import local


class ScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = json.loads((HERE / 'manifest.json').read_bytes())['cases']
        cls.regular = next(c for c in cls.records if c['entry'] == 'score_case.py')
        cls.native = next(c for c in cls.records if c['contract'])
        cls.sha = hashlib.sha256(b'').hexdigest()

    def test_record_count(self):
        self.assertEqual([x['position'] for x in self.records], list(range(61, 151)))

    def test_empty_is_real_submission(self):
        r = self.regular
        md = expected(r, 'swe-agent', b'', [])
        self.assertTrue(submission(r, 'swe-agent', b'', md))
        for name, bad in [
            ('patch_bytes', False),
            ('dataset_tag', 'old'),
            ('source_sha256', 'a' * 64),
            ('case_id', 'x'),
            ('method', 'other'),
            ('delivery', 'PATCH'),
            ('base_commit', 'x'),
            ('independent_behavior', 'PASS'),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                submission(r, 'swe-agent', b'', {**md, name: bad})

    def test_binding_bad(self):
        r = self.regular
        raw = dict(
            case_id=r['case_id'],
            patch_sha256=self.sha,
            adapter_sha256=r['adapter_sha256'],
            status='PASS',
            reason_code='ALL_EXPECTED_CELLS_MATCH',
        )
        self.assertEqual(interpret(r, self.sha, raw, 0)[0], 'PASS')
        for key, bad in [
            ('case_id', 'xx'),
            ('patch_sha256', 'a' * 64),
            ('adapter_sha256', 'b' * 64),
            ('reason_code', 'REQUIRED_BEHAVIOR_FAILED'),
            ('passed', False),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                interpret(r, self.sha, {**raw, key: bad}, 0)
        with self.assertRaises(ValueError):
            interpret(r, self.sha, raw, 1)

    def test_native_status(self):
        r = self.native
        raw = dict(
            schema_version=r['contract'],
            case_id=r['case_id'],
            patch_sha256=self.sha,
            submitted_patch_sha256=self.sha,
            protocol_binding={'adapter_sha256': r['adapter_sha256']},
            status='SEMANTIC_FAIL',
            native_outcome='SEMANTIC_FAIL',
            passed=False,
        )
        self.assertEqual(interpret(r, self.sha, raw, 1)[0], 'SEMANTIC_FAIL')
        for key, bad in [
            ('native_outcome', 'PASS'),
            ('submitted_patch_sha256', 'other'),
            ('passed', True),
        ]:
            with self.assertRaises(ValueError):
                interpret(r, self.sha, {**raw, key: bad}, 1)

    def test_denominator(self):
        result = ledger(
            [{'status': s} for s in ('PASS', 'SEMANTIC_FAIL', 'BUILD_FAIL', 'MISSING', 'NOT_SCORED')]
        )
        self.assertEqual(result['behavior_decided'], 2)
        self.assertEqual(result['pass_per_planned'], 0.2)
        self.assertEqual(result['pass_per_decided'], 0.5)

    def test_restore_pack(self):
        import gzip
        import io
        import tarfile
        from ce90_pack import materialize, package

        raw = b'fixture input'
        digest = hashlib.sha256(raw).hexdigest()
        members = [dict(name='sub/test.txt', sha256=digest, bytes=len(raw), mode=0o644)]
        data = package(members, lambda row: raw)
        spec = dict(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), members=members)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / digest).write_bytes(raw)
            with self.assertRaises(ValueError):
                materialize(folder, spec, False)
            materialize(folder, spec, True)
            materialize(folder, spec, False)
            result = folder / spec['sha256']
            self.assertEqual(result.read_bytes(), data)
            with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), mode='r:') as tar:
                self.assertEqual(tar.extractfile('sub/test.txt').read(), raw)
            result.unlink()
            (folder / digest).write_bytes(b'x' * len(raw))
            with self.assertRaises(ValueError):
                materialize(folder, spec, True)
            self.assertFalse(result.exists())

    def test_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'link').symlink_to(root / 'nonexistent')
            for name in ('/tmp/file', '../no', 'link/child', 'a//b', 'c/../d', 'a\\b'):
                with self.assertRaises(ValueError):
                    local(root, name)


if __name__ == '__main__':
    unittest.main()
