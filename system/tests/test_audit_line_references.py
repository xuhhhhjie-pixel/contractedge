"""Synthetic-only offline reference eligibility and identity tests."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import audit_line_references as audit


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


PATCH = b'diff --git a/u b/u\n--- a/u\n+++ b/u\n@@ -1 +1 @@\n-old\n+new\n'
EMPTY = sha(b'')
SOURCE = sha(b'repository')
TASK = sha(b'task')
ADAPTER = sha(b'evaluator')
TREE = '4' * 40
SEAL = sha(b'candidate seal')


def encode(obj):
    return json.dumps(obj, ensure_ascii=True).encode()


class LineReferencesTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.store = self.root / 'objects'
        self.store.mkdir()
        self.ref = self.put(PATCH)
        self.put(b'')
        ref = dict(position=1, case='A', source_sha256=SOURCE, task_sha256=TASK,
                   old_task_sha256=TASK, score_adapter_sha256=ADAPTER,
                   line_reference_sha256=self.ref, eligible=True, disposition='retained',
                   result_tree=TREE, exploratory_sha256=None)
        arm = dict(position=1, case='A', source_sha256=SOURCE, task_sha256=TASK,
                   score_adapter_sha256=ADAPTER, candidate_sha256=self.ref,
                   seal_sha256=SEAL, line_reference_sha256=self.ref, result_tree=TREE)
        self.policy = dict(schema='contractedge.rq1.line_reference_policy.review.v1',
                           metric='patch_line_prf_v1', freeze='review_only', missing='null',
                           timing='after_seal_only',
                           preconditions=['position', 'case', 'source_sha256', 'task_sha256',
                                          'score_adapter_sha256', 'line_reference_sha256', 'result_tree'],
                           rows=[ref])
        self.cohort = dict(schema='contractedge.rq1.candidate_pool.review.v1',
                           arm='BASELINE', positions=[1], rows=[arm])

    def put(self, p):
        (self.store / sha(p)).write_bytes(p)
        return sha(p)

    def add_row(self, **kw):
        i = 1 + len(self.policy['rows'])
        self.policy['rows'].append(dict(self.policy['rows'][0], case=f'X{i}', position=i))
        new = dict(self.cohort['rows'][0], case=f'X{i}', position=i,
                   seal_sha256=sha(str(i).encode()))
        new.update(kw)
        self.cohort['positions'].append(i)
        self.cohort['rows'].append(new)

    def call(self):
        return audit.compare(self.policy, self.cohort, self.store)

    def row(self):
        return self.call()['rows'][0]

    def block(self, reason):
        self.policy['rows'][0].update(disposition=reason, eligible=False, result_tree=None,
                                      line_reference_sha256=None,
                                      exploratory_sha256=sha(b'unavailable') if
                                      reason == 'blocked_contradiction' else None)
        self.cohort['rows'][0].update(result_tree=None, line_reference_sha256=None)

    def test_complete(self):
        q = self.call()
        self.assertEqual((q['planned'], q['measured'], q['macro_f1']), (1, 1, 1.0))
        self.assertEqual(q['rows'][0]['matched_lines'], 2)
        self.assertEqual(q['rows'][0]['seal_sha256'], SEAL)
        self.assertFalse(q['formal'])

    def test_empty_patch_counts_as_zero_in_mean(self):
        self.add_row(candidate_sha256=EMPTY)
        self.add_row(candidate_sha256=None, seal_sha256=None)
        q = self.call()
        self.assertEqual((q['planned'], q['measured'], q['macro_f1']), (3, 2, 0.5))
        self.assertEqual(q['rows'][1]['candidate_lines'], 0)
        self.assertIsNone(q['rows'][2]['f1'])

    def test_unchanged_metric(self):
        self.cohort['rows'][0]['candidate_sha256'] = self.put(
            PATCH.replace(b'+new', b'+changed'))
        self.assertEqual(self.row()['f1'], 0.5)

    def test_wrong_direction_misses(self):
        self.cohort['rows'][0]['candidate_sha256'] = self.put(
            PATCH.replace(b'-old\n+new', b'-new\n+old'))
        self.assertEqual(self.row()['matched_lines'], 0)

    def test_missing_seal(self):
        self.cohort['rows'][0].update(candidate_sha256=None, seal_sha256=None)
        self.assertEqual(self.row()['reason'], 'NOT_SEALED')
        self.assertIsNone(self.call()['macro_f1'])

    def test_archived_task_and_adapter_mismatch(self):
        for key in ('task_sha256', 'score_adapter_sha256'):
            with self.subTest(key=key):
                self.cohort['rows'][0][key] = sha(b'another version')
                r = self.row()
                self.assertIsNone(r['f1'])
                self.assertIn(key, r['mismatch'])
                self.cohort['rows'][0][key] = self.policy['rows'][0][key]

    def test_source_or_result_tree_mismatch(self):
        self.cohort['rows'][0].update(source_sha256='3' * 64, result_tree='2' * 40)
        r = self.row()
        self.assertEqual(sorted(r['mismatch']), ['result_tree', 'source_sha256'])
        self.assertIsNone(r['precision'])

    def test_quarantine(self):
        for why in ('unresolved_origin', 'blocked_contradiction'):
            with self.subTest(why=why):
                self.block(why)
                self.assertIsNone(self.row()['recall'])
                self.assertEqual(self.row()['reason'], why.upper())

    def test_inactive_must_not_open_input(self):
        self.block('blocked_contradiction')
        (self.store / self.ref).unlink()
        self.assertEqual(self.row()['reason'], 'BLOCKED_CONTRADICTION')

    def test_no_fallback_to_alternate(self):
        self.block('blocked_contradiction')
        self.cohort['rows'][0].update(line_reference_sha256=sha(b'unavailable'), result_tree=TREE)
        with self.assertRaises(ValueError):
            self.call()

    def test_ineligible_does_not_hide_changed_adapter(self):
        self.block('unresolved_origin')
        self.cohort['rows'][0]['score_adapter_sha256'] = sha(b'old')
        self.assertEqual(self.row()['mismatch'], ['score_adapter_sha256'])
        self.assertEqual(self.call()['mismatched_rows'], 1)
        self.assertEqual(self.call()['policy_exclusions'], 1)
        self.assertIsNone(self.row()['f1'])

    def test_repeated_position_in_selection(self):
        self.add_row()
        self.cohort['positions'] = [1, 1]
        with self.assertRaises(ValueError):
            self.call()

    def test_no_reference_lines_in_metadata_only_diff(self):
        raw = b'diff --git a/u b/u\nold mode 100644\nnew mode 100755\n'
        new = self.put(raw)
        self.policy['rows'][0]['line_reference_sha256'] = new
        self.cohort['rows'][0]['line_reference_sha256'] = new
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_undeclared_policy_fields(self):
        self.policy['rows'][0]['change_after_scoring'] = 'x'
        with self.assertRaises(ValueError):
            self.call()

    def test_unset_summary_on_all_missing(self):
        self.block('blocked_contradiction')
        self.cohort['rows'][0]['candidate_sha256'] = None
        self.cohort['rows'][0]['seal_sha256'] = None
        q = self.call()
        self.assertEqual(q['missing'], {'BLOCKED_CONTRADICTION': 1})
        self.assertIsNone(q['rows'][0]['candidate_sha256'])
        self.assertIsNone(q['macro_f1'])

    def test_reject_recycled_seal(self):
        self.add_row(seal_sha256=SEAL)
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_unpaired_candidate(self):
        self.cohort['rows'][0]['seal_sha256'] = None
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_non_boolean(self):
        self.policy['rows'][0]['eligible'] = 1
        with self.assertRaises(ValueError):
            self.call()

    def test_disposition_contradicts_state(self):
        self.policy['rows'][0]['disposition'] = 'blocked_contradiction'
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_alias(self):
        self.policy['rows'][0]['line_reference_sha256'] = '../escaped'
        with self.assertRaises(ValueError):
            self.call()

    def test_candidate_tampering(self):
        (self.store / self.ref).write_bytes(b'different')
        with self.assertRaises(ValueError):
            self.call()

    def test_candidate_symlink(self):
        p = self.store / self.ref
        (self.root / 'side').write_bytes(p.read_bytes())
        p.unlink()
        try:
            p.symlink_to(self.root / 'side')
        except (NotImplementedError, OSError):
            self.skipTest('host does not support links')
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_empty_reference(self):
        self.policy['rows'][0]['line_reference_sha256'] = EMPTY
        self.cohort['rows'][0]['line_reference_sha256'] = EMPTY
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_truncated_reference(self):
        partial = self.put(PATCH[:-3])
        self.policy['rows'][0]['line_reference_sha256'] = partial
        self.cohort['rows'][0]['line_reference_sha256'] = partial
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_silent_roster_change(self):
        self.add_row()
        self.cohort['rows'].pop()
        with self.assertRaises(ValueError):
            self.call()

    def test_missing_object_fails_closed(self):
        (self.store / self.ref).unlink()
        with self.assertRaises(ValueError):
            self.call()

    def test_policy_has_no_arm_specific_overrides(self):
        self.policy['arm'] = 'RESEARCH'
        with self.assertRaises(ValueError):
            self.call()

    def test_reject_inconsistent_alt_reference(self):
        self.policy['rows'][0]['exploratory_sha256'] = sha(b'an alternative')
        with self.assertRaises(ValueError):
            self.call()

    def test_dual_missing_reasons(self):
        self.cohort['rows'][0].update(candidate_sha256=None, seal_sha256=None,
                                      task_sha256=sha(b'old'))
        out = self.call()
        self.assertEqual(out['mismatched_rows'], 1)
        self.assertEqual(out['missing'], {'NOT_SEALED': 1})
        self.assertEqual(out['rows'][0]['mismatch'], ['task_sha256'])

    def test_reject_wrong_case_or_ordinal(self):
        c = self.cohort['rows'][0]
        for kw in (dict(position=True), dict(position=0), dict(case='B'), dict(position=2)):
            original = c.copy()
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                c.update(kw)
                self.call()
            c.update(original)

    def test_single_arm_pinned_subset(self):
        self.add_row()
        self.cohort['arm'] = 'RESEARCH'
        self.cohort['positions'] = [2]
        self.cohort['rows'].pop(0)
        self.assertEqual(self.row()['position'], 2)

    def test_duplicate_case_and_reordering(self):
        self.add_row()
        self.policy['rows'].reverse()
        with self.assertRaises(ValueError):
            self.call()
        self.policy['rows'].reverse()
        self.policy['rows'][1]['case'] = 'A'
        with self.assertRaises(ValueError):
            self.call()

    def test_requirements_are_fixed(self):
        for key in ('metric', 'timing', 'freeze', 'missing', 'schema', 'preconditions'):
            original = copy.deepcopy(self.policy[key])
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.policy[key] = 'other'
                self.call()
            self.policy[key] = original

    def test_strict_decode(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":{"q":1,"q":1}}', b'{"a":NaN}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                audit.strict_json(raw)

    def test_wrong_supplied_reference(self):
        self.cohort['rows'][0]['line_reference_sha256'] = sha(b'wrong')
        self.assertEqual(self.row()['mismatch'], ['line_reference_sha256'])
        self.assertIsNone(self.row()['f1'])

    def test_absent_reference_pointer(self):
        self.cohort['rows'][0].update(line_reference_sha256=None, result_tree=None)
        self.assertEqual(self.row()['reason'], 'REFERENCE_MISSING')
        self.assertIsNone(self.row()['f1'])

    def test_cli_keeps_stdout_clean_on_wrong_pin(self):
        args = [sys.executable, '-IB', audit.__file__, '--objects', str(self.store)]
        for name, obj in [('policy', self.policy), ('cohort', self.cohort)]:
            raw = encode(obj)
            f = self.root / (name + '.json')
            f.write_bytes(raw)
            args.extend(['--'+name, str(f), '--'+name+'-sha256', sha(raw)])
        q = subprocess.run(args, check=True, capture_output=True)
        self.assertEqual(json.loads(q.stdout)['macro_f1'], 1.0)
        args[-1] = 'c' * 64
        q = subprocess.run(args, check=False, capture_output=True)
        self.assertEqual(q.returncode, 2)
        self.assertFalse(q.stdout)


if __name__ == '__main__':
    unittest.main()
