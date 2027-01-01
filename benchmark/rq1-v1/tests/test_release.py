"""Offline tests on immutable source catalogs and in-memory mutations."""

import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import audit_release as audit
import ce_rq1 as ce
import stage_evaluation as admin
import stage_public as stage


class ReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release, cls.batches = ce.catalog()
        cls.tasks = [json.loads(s) for s in (HERE / 'cases.jsonl').read_bytes().splitlines()]
        cls.meta, cls.rows, cls.report = audit.public_audit()

    def test_plan(self):
        with patch.object(sys, 'argv', ['ce_rq1', 'plan']), contextlib.redirect_stdout(io.StringIO()) as out:
            ce.main()
        r = [json.loads(s) for s in out.getvalue().splitlines()]
        self.assertEqual([s['cases'] for s in r], [50, 50, 50])
        self.assertEqual([s['files'] for s in r], [342, 443, 471])
        self.assertEqual([s['amended'] for s in r], [[48], [58, 81], [103, 127]])
        self.assertEqual(sum(s['by_track'].get('R4', 0) for s in r), 30)
        self.assertEqual(len({v['case_id'] for v in self.tasks} & stage.LEGACY), 5)

    def test_old_and_new_jobs(self):
        _, batches = ce.catalog()
        changed = []
        for tool, lock, old, new in batches.values():
            before = tool.generated(old)
            self.assertEqual(tool.RELEASE, lock['tag'])
            ce.for_release(tool)
            after = tool.generated(new)
            jobs = [json.loads(s) for s in after['jobs.jsonl'].splitlines()]
            self.assertNotIn(ce.TAG, before['jobs.jsonl'])
            for a, b, j in zip(old, new, jobs, strict=True):
                self.assertEqual({k: a[k] for k in ce.IDS}, {k: b[k] for k in ce.IDS})
                self.assertEqual(j['problem_statement'], b['requirement'])
                self.assertEqual(j['dataset_tag'], ce.TAG)
                self.assertEqual(j['task_manifest_sha256'], b['task_manifest_sha256'])
                diff = {name for name in b['files'] if a['files'][name] != b['files'][name]}
                if diff:
                    changed.append(a['position'])
                    delta = self.release['changes'][a['case_id']]
                    self.assertEqual(diff, {'manifest.json', delta['file']})
                    self.assertEqual(b['requirement'].count(delta['addendum']), 1)
                    self.assertNotIn(delta['addendum'], a['requirement'])
                else:
                    self.assertEqual(a, b)
        self.assertEqual(changed, audit.REVISED)

    def test_reject_wrong_base_or_reapplying(self):
        for _, _, old, new in self.batches.values():
            for before, after in zip(old, new):
                if before['case_id'] not in self.release['changes']:
                    continue
                delta = self.release['changes'][before['case_id']]
                for bad in (after, dict(before, source_sha256='0' * 64)):
                    with self.assertRaises(ValueError):
                        ce.revise(bad, delta)
                for key in ('addendum', 'revised_manifest_sha256', 'field_sha256', 'file'):
                    with self.assertRaises(ValueError):
                        ce.revise(before, dict(delta, **{key: 'unexpected'}))

    def test_catalog_rejects_wrong_module(self):
        spec = self.release['sources'][0].copy()
        for k in ('module_sha256', 'index_sha256', 'tag', 'batches'):
            with self.assertRaises(ValueError):
                ce.read_base(dict(spec, **{k: 'invalid'}))

    def test_wrong_root_cannot_alter_old_tree(self):
        tool, lock, old, new = self.batches[1]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for left, right in ((base, base), (base, base/'sub'), (base/'sub', base)):
                with self.assertRaises(ValueError):
                    ce.install(tool, lock, old, new, {}, left, None, right, True)
            self.assertEqual(list(base.iterdir()), [])
            (base/'batch-1').mkdir()
            with self.assertRaises(ValueError):
                ce.install(tool, lock, old, new, {}, base, None, None, True)

    def test_never_write_into_or_lock_the_install_as_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp)
            root = top / 'root'
            for bad in (root, root/'.install', root/'batch-1', top):
                with self.assertRaises(ValueError):
                    ce.cache_location(root, bad)
            ce.cache_location(root, root / 'cache')
            ce.cache_location(root, top / 'independent')

    def test_offline_install_failure_removes_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(sys, 'argv', ['ce_rq1', 'fetch', '--root', tmp, '--batch', '3',
                                            '--offline']):
                with self.assertRaisesRegex(ValueError, 'Missing from offline cache'):
                    ce.main()
            self.assertFalse((root / 'batch-3').exists())
            self.assertFalse(list(root.glob('.install-rq1-*')))

    def test_offline_images_are_independent_of_installed_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            for b in ce.BATCHES:
                with patch.object(sys, 'argv', ['ce_rq1', 'fetch-images', '--batch', str(b),
                                                '--offline', '--root', tmp]):
                    with self.assertRaisesRegex(ValueError, 'Missing from offline cache'):
                        ce.main()
            self.assertFalse(list(Path(tmp).glob('batch-*')))

    def test_reject_links_and_dotdot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'real').write_bytes(b'xyz')
            (root/'linked').symlink_to('real')
            pin = ce.digest(b'xyz')
            self.assertEqual(audit.checked(root, 'real', pin), b'xyz')
            for rel in ('linked', 'linked/file', '../real', '/tmp/real'):
                with self.assertRaises(ValueError):
                    audit.checked(root, rel, pin)
            with self.assertRaises(ValueError):
                admin.copy_file(root/'linked', root/'copy', pin)
            with self.assertRaises(ValueError):
                admin.copy_file(root/'real', root/'bad', '0' * 64)
            admin.copy_file(root/'real', root/'copy', pin)
            with self.assertRaises(FileExistsError):
                admin.copy_file(root/'real', root/'copy', pin)

    def test_actions_and_denominators(self):
        self.assertEqual(self.report['actions'], {'regenerate_and_score': 5, 'rescore_sealed': 10,
                                                  'check_deployment': 1, 'no_release_change': 134})
        c = self.report['coverage']
        self.assertEqual((c['cases'], c['projects'], c['reference_eligible']), (150, 87, 146))
        self.assertEqual(c['control_samples'], 453)
        self.assertEqual(c['boundary_samples'], 3)
        self.assertEqual(c['calibration_receipts'], 945)
        self.assertEqual(c['samples'], dict(A=151, B=150, T=150, U=150, W=152, X=3))
        self.assertEqual((c['minimum_one'], c['minimum_three']), (109, 41))
        self.assertNotEqual(self.rows[123]['score_revision'], self.rows[123]['data_revision'])
        self.assertEqual(self.rows[24]['action'], 'rescore_sealed')
        self.assertEqual(self.rows[24]['line_reference'], 'unresolved_origin')

    def test_exclude_missing_diagnostic_results_from_pairs(self):
        data = json.loads((HERE / 'diagnostics.json').read_bytes())
        self.assertEqual(audit.audit_diagnostics(data, self.rows)['previously_inconclusive'], 4)
        for label, count in [('all', 91), ('amended_task', 25), ('unchanged_task', 66)]:
            corrupted = copy.deepcopy(data)
            corrupted['determinate_comparisons'][label]['paired'] = count
            with self.assertRaises(ValueError):
                audit.audit_diagnostics(corrupted, self.rows)

    def test_legacy_output_checks_unchanged(self):
        for number, (_, _, _, rows) in self.batches.items():
            self.assertEqual([r['position'] for r in rows if r['case_id'] in stage.LEGACY],
                             {1: [], 2: [62, 63], 3: [133, 137, 144]}[number])
        # Batch labels must not leak into a distinct batch in this interpreter.
        _, groups = ce.catalog()
        ce.for_release(groups[1][0])
        self.assertNotEqual(groups[2][0].RELEASE, ce.TAG)

    def test_private_arguments_require_complete_authorized_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                audit.verify_deployment(Path(tmp), self.rows, self.meta)
            with self.assertRaises(ValueError):
                audit.verify_supplement(Path(tmp), self.rows, self.meta)

    def test_stage_public_rejects_missing_batch_without_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = Path(tmp)/'source', Path(tmp)/'destination'
            root.mkdir()
            with patch.object(sys, 'argv', ['stage_public', '--root', str(root),
                                           '--output', str(out)]), self.assertRaises(ValueError):
                stage.main()
            self.assertFalse(out.exists())

    def test_no_ids_or_private_material_for_generation(self):
        for task in self.tasks:
            self.assertEqual(set(task), set(ce.IDS) | {'base_task_sha256', 'task_manifest_sha256',
                                                       'requirement_sha256'})
        for row in self.rows:
            self.assertNotIn('patch', row)
            self.assertNotIn('line_reference_sha256', row)
            self.assertNotIn('positive', row)
        for f in (HERE / 'changes').rglob('*'):
            if f.is_file():
                self.assertIn(f.name, {'task.yaml', 'requirement.md', 'manifest.json'})

    def test_reject_case_drift(self):
        for i, key, value in [(25, 'line_reference', 'retained'), (126, 'action', 'no_release_change'),
                              (48, 'calibration_input_manifest_sha256', self.tasks[47]['task_manifest_sha256']),
                              (71, 'source_sha256', 'f' * 64), (150, 'case_id', self.tasks[0]['case_id']),
                              (2, 'position', 17), (58, 'adapter_sha256', self.rows[57]['base_adapter_sha256'])]:
            rows = copy.deepcopy(self.rows)
            rows[i - 1][key] = value
            with self.assertRaises(ValueError):
                audit.audit_rows(self.tasks, rows, self.meta)

    def test_reject_missing_endpoint_and_control(self):
        for group, keys in [('samples', 'BTAUW'), ('receipts', 'BTAUW')]:
            for key in keys:
                rows = copy.deepcopy(self.rows)
                rows[0][group][key] = 0
                with self.assertRaises(ValueError):
                    audit.audit_rows(self.tasks, rows, self.meta)

    def test_exclusions_cannot_be_reassigned(self):
        for position in (66, 82, 116):
            rows = copy.deepcopy(self.rows)
            rows[position - 1]['samples']['X'] = 0
            rows[0]['samples']['X'] = 1
            with self.assertRaises(ValueError):
                audit.audit_rows(self.tasks, rows, self.meta)

    def test_invalid_operations_stop_before_loading_assets(self):
        for params in (['fetch'], ['apply', '--batch', '1'], ['plan', '--method', 'swe-agent'],
                       ['verify', '--case', 'a', '--batch', '2'], ['plan', '--images'],
                       ['verify', '--offline', '--batch', '1'], ['public', '--batch', '2']):
            with patch.object(sys, 'argv', ['ce_rq1'] + params), self.assertRaises(ValueError):
                ce.main()


if __name__ == '__main__':
    unittest.main()
