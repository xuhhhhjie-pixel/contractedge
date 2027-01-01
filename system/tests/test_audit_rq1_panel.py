import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts import audit_rq1_panel as audit


def h(word):
    return hashlib.sha256(word.encode()).hexdigest()


class AuditTest(unittest.TestCase):
    def setUp(self):
        case = dict(case='EXAMPLE-1', position=1, task=h('published'), source=h('source'),
                    adapter=h('candidate'), minimum=1, positive=h('T'),
                    controls=[dict(kind=k, patch=h(k)) for k in 'AUWX'])
        self.panel = {'schema': 'rq1.panel.v1', 'cases': [case]}
        self.case = case
        self.runs = []
        self.data = {'schema': 'rq1.receipts.v1', 'panel': h('scope'), 'runs': self.runs}
        for role in 'BTUA':
            self.add(role)
        self.add('W', level='linked')
        self.add('X', result='PASS')

    def add(self, kind, result=None, level='exact'):
        row = {key: self.case[key] for key in ('case', 'position', 'task', 'source', 'adapter')}
        row.update(patch=h('' if kind == 'B' else kind), receipt=h(f'event{len(self.runs)}'),
                   verdict=result or ('PASS' if kind in 'TA' else 'SEMANTIC_FAIL'), level=level,
                   closed=True)
        if level == 'linked':
            row['adapter'] = None
        self.runs.append(row)
        return row

    def run_audit(self):
        return audit.summarize(self.panel, self.data, h('scope'))

    def one(self):
        return self.run_audit()['cases'][0]

    def test_linked_never_counts_as_exact(self):
        row = self.one()
        self.assertTrue(row['endpoints'])
        self.assertTrue(row['controls_supported'])
        self.assertFalse(row['controls_exact'])
        self.assertEqual(row['excluded_controls'], 1)
        self.assertEqual(row['failures'], [])
        self.assertFalse(self.run_audit()['counts']['controls_exact'])
        self.assertEqual(self.run_audit()['counts']['planned'], 1)

    def test_technical_does_not_count_as_rejection(self):
        for result in ('BUILD_FAIL', 'TIMEOUT', 'INFRA_ERROR', 'UNKNOWN'):
            self.runs[0]['verdict'] = result
            self.assertFalse(self.one()['endpoints'])
            self.assertFalse(self.one()['failures'])
            self.assertIn(h('event0'), self.one()['unresolved'])

    def test_unclosed(self):
        self.runs[1]['closed'] = False
        self.assertFalse(self.one()['endpoints'])
        self.assertEqual(self.one()['unresolved'], [h('event1')])

    def test_repeat_minimum_applies_on_both_sides(self):
        self.case['minimum'] = 3
        for kind in 'BBT':
            self.add(kind)
        self.assertFalse(self.one()['endpoints'])
        self.add('T')
        self.assertTrue(self.one()['endpoints'])
        self.add('T', 'SEMANTIC_FAIL')
        self.assertFalse(self.one()['endpoints'])
        self.assertTrue(self.one()['failures'])

    def test_bad_challenge_cannot_be_hidden_by_extra_challenge(self):
        self.case['controls'].append(dict(kind='W', patch=h('other')))
        r = self.add('W', 'PASS')
        r['patch'] = h('other')
        row = self.one()
        self.assertFalse(row['controls_supported'])
        self.assertEqual(row['failures'], [r['receipt']])
        self.assertTrue(row['endpoints'])

    def test_missing_keeps_denominator(self):
        self.runs.clear()
        out = self.run_audit()
        self.assertEqual(out['counts']['planned'], 1)
        self.assertFalse(out['cases'][0]['endpoints'])
        self.assertFalse(out['cases'][0]['controls_supported'])
        self.assertEqual(len(out['cases'][0]['missing']), 5)

    def test_distinct_control_and_target(self):
        for patch in (h('T'), h(''), h('W')):
            self.case['controls'][0]['patch'] = patch
            with self.assertRaises(ValueError):
                self.one()

    def test_missing_control_kind(self):
        del self.case['controls'][0]
        self.runs.pop(3)
        self.assertFalse(self.one()['controls_supported'])
        self.assertFalse(self.one()['controls_exact'])

    def test_reject_duplicate_or_mismatched_scope(self):
        self.panel['cases'].append(copy.deepcopy(self.case))
        with self.assertRaises(ValueError):
            self.one()
        self.panel['cases'][1]['position'] = 2
        with self.assertRaises(ValueError):
            self.one()
        self.panel['cases'].pop()
        self.data['panel'] = h('other')
        with self.assertRaises(ValueError):
            self.one()

    def test_wrong_identity(self):
        for field, value in [('case', 'OTHER'), ('position', True), ('position', 2),
                             ('source', h('other')), ('task', h('other')), ('adapter', h('other')),
                             ('patch', h('unknown')), ('receipt', h('event4')), ('verdict', 'OK'),
                             ('level', 'linked'), ('closed', 1), ('password', 'must not be retained')]:
            with self.subTest(field=field):
                original = self.runs[0]
                self.runs[0] = {**original, field: value}
                with self.assertRaises(ValueError):
                    self.one()
                self.runs[0] = original

    def test_no_linked_endpoint(self):
        self.runs[0].update(level='linked', adapter=None)
        with self.assertRaises(ValueError):
            self.one()

    def test_linked_data_must_not_claim_an_adapter(self):
        self.runs[4].update(adapter=self.case['adapter'])
        with self.assertRaises(ValueError):
            self.one()

    def test_duplicate_and_metadata_types(self):
        for field, value in [('position', False), ('position', 2), ('task', 'a'), ('case', ''),
                             ('adapter', 'ABC'), ('minimum', True), ('minimum', 2)]:
            original = self.case[field]
            self.case[field] = value
            with self.assertRaises(ValueError):
                self.one()
            self.case[field] = original
        self.runs.append(copy.deepcopy(self.runs[-1]))
        with self.assertRaises(ValueError):
            self.one()

    def test_pins_duplicate_fields_and_nonfinite(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / 'index.json'
            for invalid in ['{"items":null,"items":[]}', '{"x":NaN}', '[]']:
                file.write_text(invalid)
                with self.assertRaises(ValueError):
                    audit.read(file, h(invalid))
            text = json.dumps(self.panel)
            file.write_text(text)
            with self.assertRaises(ValueError):
                audit.read(file, h('unrelated'))
            self.assertEqual(audit.read(file, h(text)), self.panel)
