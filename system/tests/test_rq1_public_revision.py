import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts import rq1_public_revision as revision


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(body):
    return (json.dumps(body, sort_keys=True, separators=(',', ':')) + '\n').encode()


class PublicRevisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = self.root / 'assets'
        self.output = self.root / 'new'
        self.index = {'dataset_commit': 'a' * 40, 'cases': {}, 'git_member_file_sha256': {}}
        self.spec = {'schema': revision.SCHEMA, 'dataset_commit': 'a' * 40, 'changes': {}}
        self.add('C-1', False)
        self.add('C-2', True)
        self.index['cases']['OTHER'] = {'release': 'keep'}

    def add(self, case, external):
        text = 'Use the declared name.'
        data = ('requirement_file: requirement.md\n' if external else 'requirement: Use the\n  declared name.\n')
        task = ('schema_version: contractedge.method_task.v1\n' + data + 'source_archive: source.tar.gz\n'
                'observation_limit: local only\n')
        files = {'task.yaml': task.encode(), 'input/raw.txt': b'fixture', 'source.tar.gz': b'source'}
        if external:
            files['requirement.md'] = (text + '\n').encode()
        folder = self.public / 'benchmarks' / case
        for name, buf in files.items():
            path = folder / 'task' / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(buf)
        source = sha(files['source.tar.gz'])
        manifest = {'case_id': case, 'file_sha256': {k: sha(d) for k, d in files.items()},
                    'files': sorted(files), 'source_sha256': source,
                    'schema_version': 'contractedge.method_task_manifest.v1'}
        raw = encode(manifest)
        (folder / 'task' / 'manifest.json').write_bytes(raw)
        change = self.spec['changes'][case] = {
            'source_sha256': source, 'task_manifest_sha256': sha(raw), 'addendum': 'Keep "x": unchanged.',
            'file': 'requirement.md' if external else 'task.yaml'}
        entry = self.index['cases'][case] = {
            'track': 'R1', 'release': 'fixture', 'task_manifest_sha256': sha(raw), 'source_sha256': source}
        row = dict(entry, case_id=case, task_path='task', primary_class='R1')
        del row['release'], row['track']
        (folder / 'manifest.jsonl').write_bytes(encode(row))
        if external:
            entry['overlay_files'] = {'manifest.json': sha(raw),
                                      'requirement.md': sha(files['requirement.md'])}
            updated = b'Use the declared name.\n\nKeep "x": unchanged.\n'
        else:
            updated = task.replace(data, 'requirement: "Use the declared name.\\n\\nKeep \\"x\\": unchanged."\n').encode()
        manifest['file_sha256'][change['file']] = sha(updated)
        change['revised_manifest_sha256'] = sha(encode(manifest))

    def apply(self):
        return revision.build(self.public, self.output, self.index, self.spec)

    def assert_rejected(self):
        with self.assertRaises((ValueError, OSError)):
            self.apply()
        self.assertFalse(self.output.exists())

    def test_both_formats_and_immutability(self):
        original = {p: sha(p.read_bytes()) for p in self.public.rglob('*') if p.is_file()}
        previous = encode(self.index)
        result = self.apply()
        self.assertFalse(result['formal_ready'])
        self.assertEqual(len(result['changes']), 2)
        self.assertEqual(previous, encode(self.index))
        projected = json.loads((self.output / 'main140_cases.json').read_bytes())
        self.assertEqual(projected['cases']['OTHER'], {'release': 'keep'})
        for key, spec in self.spec['changes'].items():
            sub = self.output / 'benchmarks' / key
            row = json.loads((sub / 'manifest.jsonl').read_bytes())
            entry = projected['cases'][key]
            self.assertEqual(entry['task_manifest_sha256'], spec['revised_manifest_sha256'])
            self.assertEqual(row['task_manifest_sha256'], entry['task_manifest_sha256'])
            self.assertEqual(row['source_sha256'], spec['source_sha256'])
            manifest = (sub / 'task/manifest.json').read_bytes()
            self.assertEqual(sha(manifest), entry['task_manifest_sha256'])
            for name, digest in json.loads(manifest)['file_sha256'].items():
                new = sub / 'task' / name
                self.assertEqual(sha(new.read_bytes()), digest)
                self.assertFalse(new.samefile(self.public / 'benchmarks' / key / 'task' / name))
            task = yaml.safe_load((sub / 'task/task.yaml').read_bytes())
            if spec['file'] == 'task.yaml':
                actual = task['requirement']
                self.assertEqual(task['observation_limit'], 'local only')
            else:
                actual = (sub / 'task/requirement.md').read_text().strip()
                self.assertEqual(entry['overlay_files']['manifest.json'], sha(manifest))
                self.assertEqual(entry['overlay_files']['requirement.md'],
                                 sha((sub / 'task/requirement.md').read_bytes()))
            self.assertEqual(actual, 'Use the declared name.' + '\n\n' + spec['addendum'])
        self.assertTrue(all(sha(p.read_bytes()) == d for p, d in original.items()))
        self.assertEqual(result, json.loads((self.output / 'revision.json').read_bytes()))
        self.output = self.root / 'another'
        self.assertEqual(result, self.apply())

    def test_declared_targets_match_pinned_dataset(self):
        index, spec = revision.read_inputs()
        self.assertEqual(len(spec['changes']), 5)
        self.assertEqual(spec['dataset_commit'], index['dataset_commit'])
        for key, pin in spec['changes'].items():
            entry = index['cases'][key]
            for field in ('task_manifest_sha256', 'source_sha256'):
                self.assertEqual(pin[field], entry[field])
            self.assertNotEqual(pin['revised_manifest_sha256'], pin['task_manifest_sha256'])
            self.assertRegex(pin['revised_manifest_sha256'], r'^[0-9a-f]{64}$')

    def test_refuses_reuse(self):
        self.apply()
        receipt = (self.output / 'revision.json').read_bytes()
        with self.assertRaises((ValueError, OSError)):
            self.apply()
        self.assertEqual(receipt, (self.output / 'revision.json').read_bytes())

    def test_inside_source_forbidden(self):
        self.output = self.public / 'another'
        self.assert_rejected()

    def test_wrong_batch(self):
        self.index['dataset_commit'] = 'b' * 40
        self.assert_rejected()

    def test_tampered_addendum(self):
        self.spec['changes']['C-2']['addendum'] += ' Extra.'
        self.assert_rejected()

    def test_wrong_source(self):
        self.index['cases']['C-1']['source_sha256'] = '0' * 64
        self.assert_rejected()

    def test_tampered_member(self):
        (self.public / 'benchmarks/C-2/manifest.jsonl').write_text('{}')
        self.assert_rejected()

    def test_tampered_leaf(self):
        (self.public / 'benchmarks/C-2/task/input/raw.txt').write_bytes(b'changed')
        self.assert_rejected()

    def test_wrong_manifest(self):
        (self.public / 'benchmarks/C-1/task/manifest.json').write_bytes(b'{}')
        self.assert_rejected()

    def test_symlink_parent(self):
        source = self.public / 'benchmarks/C-1/task/input'
        source.rename(self.root / 'moved')
        source.symlink_to(self.root / 'moved', target_is_directory=True)
        self.assert_rejected()

    def test_not_an_editable_file(self):
        self.spec['changes']['C-1']['file'] = 'source.tar.gz'
        self.assert_rejected()

    def test_no_unlisted_material_is_copied(self):
        (self.public / 'benchmarks/C-2/task/unlisted.txt').write_bytes(b'do not copy')
        self.apply()
        self.assertFalse((self.output / 'benchmarks/C-2/task/unlisted.txt').exists())

    def test_unsafe_path_rejected(self):
        for field in ['..', '.', '', '../file', '/a', 'a/..', 'a//b', 'a\\b', 'a/./b', 'C:/a']:
            with self.subTest(field=field), self.assertRaises(ValueError):
                revision.parts(field)

    def test_no_ambiguous_identity(self):
        with self.assertRaises(ValueError):
            revision.parse(b'{"cases":{"one":true,"one":false}}')
