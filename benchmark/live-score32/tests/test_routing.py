"""Routing metadata is read before adapter validation by score_case.py."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import live32 as api


# Per-case one-line routing files from the original administrator installation.
ROUTES = {
    'R3-CDK8S-327': 'd3810564dde9af08fa5fa2d6edd58206dd3a52d05805b14ea7b1c250e861aa13',
    'R3-FLINK-OPERATOR-1152': 'cc25b78a344921953cd30f9595f5d93d3d75ed467a2fe109d8d47c47d1aeb4a4',
    'R3-HELMFILE-2531': '91627ace92288569cabd10ebbe63829e3815f4534e54169242d5aec3085986de',
    'R3-KUBEBUILDER-5119': '28a81ad12e5ee71bb484e6ae5013a5c9c061b743291dbd089ed831292eff4b75',
    'R3-KUBEBUILDER-5708': '491f98e04557ad737b93fb2154df6b3f0a2db141387ea95eff4f9db1b0d7fc2d',
    'R3-KUBEVELA-7041': '58caaf35f3323db4f4b277b8c78dc0fd30002e97351602b058ca51b3ed77a07a',
    'R3-KUBEVELA-7383': 'ab0588ebf2feb7b24b3abda4a2c409b8d6adab8f1aed6a1e318a8c423f7ea399',
    'R3-PULUMI-KUBERNETES-4293': 'd05bcd13acf0fc646979ec329c61418bada2def2ee849d018b13591c54dc3165',
    'R4-AWS-LBC-4847': '07c52d9ad712c7c0f2eaf3cb707f8be36b528eba0ecdb27ea93601b18d76fb89',
    'R4-CAPA-5111': '5c8ed54b0c32c852f719edc068fb23b002ba627504d9925e1555d759814b4dd2',
    'R4-CLUSTER-API-OPENSTACK-3393': '626db616ed65ab9f421003260902b66295012c48326f92b8548f6c7c107a2929',
    'R4-EXTERNAL-DNS-6082': '5f8fb645dcf63d813c02109d49697124c7d239005058e0e673f0adec4e028f5e',
    'R4-EXTERNAL-DNS-6661': 'e71c502902eec2203066ec3f94fe5754db73ebeeb002b2d781607a30ea0dfd97',
    'R4-PROVIDER-SQL-240-421': '3aa79b7a3f10dcafc4e44c99980f7ca315672300caa5642b2bed5e4c0d541dee',
    'R4-PROVIDER-SQL-459': 'b44932d2d7c064b5bf6e9a58ad70d0dc389ed3045a6c4e62d2d2527f1c35d5a5',
    'RW-OTEL-COLLECTOR-10795': '7fb3b5463e7a4909fd4ccae3545a50725f4d45bae35a45687fb1f64de49e896d',
    'RW-OTEL-COLLECTOR-15572': '96e63b68031d0c307133b1e1c93d2b912f8bb4ff7ba3786cd760a1a4a453209f',
    'RW-OTEL-COLLECTOR-15868': 'b47610571977ae380d872ad827684131204bc5fb8c3415fbb6ec1c1c174825dd',
    'RW-PROMETHEUS-17807': '29e874957976f5e34eb5c7ca4e83540b3953d7361d0edc0be8b2ee9dd037a6b1'
}


class ScoreRouting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.doc = api.manifest()
        self.cases = self.doc['cases']
        self.cid = 'R3-KUBEBUILDER-5708'
        self.locked = 'RW-OTEL-COLLECTOR-10795'
        self.path = self.root / self.cid / 'evaluation/manifest.jsonl'
        for cid in self.cases:
            (self.root / cid / 'evaluation').mkdir(parents=True)
        self.original = self.root / self.locked / 'evaluation/manifest.jsonl'
        self.original.write_bytes(api.routing_bytes(self.locked, self.cases[self.locked]))

    def test_all_19_original_digests_and_13_other_routes(self):
        self.assertEqual(set(ROUTES), {c for c, v in self.cases.items() if v['entry'] == 'score_case.py'})
        original_stamp = self.original.stat()
        self.assertEqual(api.stage_routing(self.doc, self.root), 18)
        self.assertEqual(original_stamp, self.original.stat())
        self.assertEqual(self.original.stat().st_mtime_ns, original_stamp.st_mtime_ns)
        for cid, spec in self.cases.items():
            manifest = self.root / cid / 'evaluation/manifest.jsonl'
            if cid not in ROUTES:
                self.assertFalse(manifest.exists())
                continue
            data = manifest.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), ROUTES[cid])
            self.assertEqual(len(data.splitlines()), 1)
            row = json.loads(data)
            self.assertEqual((row['case_id'], row['primary_class'], row['adapter_sha256']),
                             (cid, spec['track'], spec['adapter']))
            self.assertEqual(api.locked(spec)['evaluation/' + row['adapter']], spec['adapter'])
            api.check_routing(self.root / cid, cid, spec)

    def test_missing_corrupt_duplicate_and_redirected_registry(self):
        api.stage_routing(self.doc, self.root)
        expected = self.path.read_bytes()
        self.path.unlink()
        def verify():
            api.check_routing(self.root / self.cid, self.cid, self.cases[self.cid])
        self.assertRaises(ValueError, verify)
        for blob in (b'', expected + expected, expected.replace(b'5708', b'9999'),
                     self.original.read_bytes(), expected.replace(b'adapter-v2', b'wrong-path')):
            self.path.write_bytes(blob)
            self.assertRaises(ValueError, verify)
        target = self.root / 'other'
        target.write_bytes(expected)
        self.path.unlink()
        self.path.symlink_to(target)
        self.assertRaises(ValueError, verify)

    def test_no_overwrite_or_forged_existing_lock(self):
        self.path.write_bytes(b'prior')
        with self.assertRaises((ValueError, FileExistsError)):
            api.stage_routing(self.doc, self.root)
        self.assertEqual(self.path.read_bytes(), b'prior')
        self.original.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            api.check_routing(self.root / self.locked, self.locked, self.cases[self.locked])

    def test_missing_or_ambiguous_adapter(self):
        case = self.cases[self.cid]
        alias = next(k for k, v in case['files'].items() if v['sha256'] == case['adapter'])
        case['files']['evaluation/other'] = case['files'][alias]
        self.assertRaises(ValueError, api.routing_bytes, self.cid, case)
        del case['files']['evaluation/other']
        case['files'][alias]['lock'] = False
        self.assertRaises(ValueError, api.routing_bytes, self.cid, case)

    def test_existing_118_generic_route_must_point_to_frozen_adapter(self):
        case = self.cases[self.cid]
        raw = api.routing_bytes(self.cid, case)
        rec = json.loads(raw)
        self.path.write_bytes(raw)
        fields = {p[len('evaluation/'):]: h for p, h in api.locked(case).items()
                  if p.startswith('evaluation/')}
        def check():
            api.check_previous_route(self.path.parent, self.cid, fields, case['adapter'])
        check()
        for item in [dict(rec, adapter='../a'), dict(rec, adapter_sha256='0' * 64),
                     dict(rec, runner_entry='evil'), dict(rec, case_id='other')]:
            self.path.write_text(json.dumps(item))
            self.assertRaises(ValueError, check)
        self.path.write_bytes(raw + raw)
        self.assertRaises(ValueError, check)
        self.path.unlink()
        self.assertRaises(ValueError, check)

    def test_existing_r2_runner_binding_is_required(self):
        raw = json.loads(api.routing_bytes(self.cid, self.cases[self.cid]))
        config = {raw['adapter']: raw['adapter_sha256'], 'test/runner-entry-v1.json': 'a' * 64}
        def check():
            api.check_previous_route(self.path.parent, self.cid, config, raw['adapter_sha256'])
        self.path.write_text(json.dumps(raw))
        self.assertRaises(ValueError, check)
        raw['runner_entry'] = 'test/runner-entry-v1.json'
        raw['runner_entry_sha256'] = 'a' * 64
        self.path.write_text(json.dumps(raw))
        check()
        raw['runner_entry_sha256'] = '0' * 64
        self.path.write_text(json.dumps(raw))
        self.assertRaises(ValueError, check)

    def test_generic_indirect_archives(self):
        folder = self.path.parent
        adapter = 'adapter.json'
        payload = b'evaluator'
        sha = hashlib.sha256(payload).hexdigest()
        data = {'evaluator_archive': 'oracle.bin', 'evaluator_sha256': sha,
                'public_mounts': [{'archive': 'mount.bin', 'sha256': sha}]}
        (folder / adapter).write_text(json.dumps(data))
        files = {adapter: hashlib.sha256((folder / adapter).read_bytes()).hexdigest()}
        for name in ('oracle.bin', 'mount.bin'):
            self.assertRaises(ValueError, api.check_generic_inputs, folder, adapter, files)
            (folder / name).write_bytes(payload)
        api.check_generic_inputs(folder, adapter, files)
        (folder / 'mount.bin').write_bytes(b'tampered')
        self.assertRaises(ValueError, api.check_generic_inputs, folder, adapter, files)
        files['mount.bin'] = 'b' * 64
        self.assertRaises(ValueError, api.check_generic_inputs, folder, adapter, files)

    def test_native_dict_and_list_dependency_binding(self):
        root = self.path.parent
        route = 'native-release-routes/' + self.cid + '.json'
        (root / route).parent.mkdir()
        directory = root / 'native'
        directory.mkdir()
        sha = hashlib.sha256(b'input').hexdigest()
        for files in ({'runner': sha}, [{'path': 'runner', 'sha256': sha}]):
            binding = 'native/NATIVE.json'
            (root / binding).write_text(json.dumps({'case_id': self.cid, 'files': files}))
            h = hashlib.sha256((root / binding).read_bytes()).hexdigest()
            (root / route).write_text(json.dumps({'case_id': self.cid,
                'runner_binding': {'path': binding, 'sha256': h}}))
            digest = hashlib.sha256((root / route).read_bytes()).hexdigest()
            locked = {route: digest, binding: h}
            def test():
                api.check_previous_native(root, self.cid, locked, digest)
            self.assertRaises(ValueError, test)
            (directory / 'runner').write_bytes(b'input')
            test()
            (directory / 'runner').unlink()
            (directory / 'runner').symlink_to(root / binding)
            self.assertRaises(ValueError, test)
            (directory / 'runner').unlink()

    def test_module_tree_matches_driver(self):
        cache = self.root / 'modules'
        cache.mkdir()
        blob = cache / 'source'
        blob.write_bytes(b'code')
        h = hashlib.sha256(b'source\0F\0' + hashlib.sha256(b'code').digest() + b'\n').hexdigest()
        api.check_native_cache(cache, h)
        blob.write_bytes(b'edit')
        self.assertRaises(ValueError, api.check_native_cache, cache, h)
        blob.unlink()
        self.assertRaises(ValueError, api.check_native_cache, cache, h)
        blob.symlink_to(self.original)
        self.assertRaises(ValueError, api.check_native_cache, cache, h)
