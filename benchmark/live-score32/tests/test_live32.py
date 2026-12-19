import csv
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from collections import Counter
from unittest.mock import patch

import live32 as api
import verify_prepare as vp


def spec(data):
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


class Response(io.BytesIO):
    def __init__(self, data, status=200, span=None):
        super().__init__(data)
        self.status = status
        self.headers = {'Content-Range': span}

    def geturl(self):
        return 'https://example.invalid/asset'


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.doc = api.manifest()

    def test_roster(self):
        cases = self.doc['cases']
        with (api.HERE / 'CASES.csv').open(encoding='utf-8') as src:
            table = list(csv.DictReader(src))
        self.assertEqual([r['case_id'] for r in table], list(cases))
        self.assertEqual(Counter(c['track'] for c in cases.values()), dict(R3=10, R4=9, R5=13))
        self.assertEqual(sum(c['paired50'] for c in cases.values()), 16)
        self.assertEqual(len(self.doc['rebuilt']), 5)
        self.assertEqual(len({c['n'] for c in cases.values()}), 32)
        self.assertEqual(sum(c['locked'] for c in cases.values()), 781)
        self.assertEqual(Counter(c['entry'] for c in cases.values()), {
            'score_case.py': 19, 'category_release_score.py': 5, 'native_release_score.py': 8})
        for line in table:
            c = cases[line['case_id']]
            self.assertEqual(c['n'], int(line['position']))
            self.assertEqual(c['locked'], int(line['locked']))
            self.assertEqual(c['source'], line['source_sha256'])
            self.assertEqual(c['task'], line['task_sha256'])
            for name in ('requested', 'extra'):
                self.assertEqual(int(line[name]), sum(
                    f['origin'] == ('support' if name == 'extra' else name)
                    for f in c['files'].values()))

    def test_release_sources(self):
        entries = [r for v in self.doc['cases'].values() for r in v['files'].values()]
        self.assertEqual(Counter(r['origin'] for r in entries),
                         dict(score=584, requested=119, support=39, object=130))
        self.assertEqual(sum(r['origin'] == 'requested' and r['bytes'] == 0 for r in entries), 5)
        self.assertEqual(len({r['sha256'] for r in entries if r['origin'] == 'object'}), 126)
        sources = self.doc['public_archives']
        self.assertEqual(len(sources), 23)
        for r in entries:
            self.assertRegex(r['sha256'], '^[0-9a-f]{64}$')
            if r['origin'] == 'object':
                for item in r['sources']:
                    self.assertEqual(sources[item['archive']]['name'], item['archive'])
                    api.relative(item['member'])
        for name, public in self.doc['rebuilt'].items():
            case = self.doc['cases'][name]
            group = self.doc['archives'][case['track']]
            self.assertEqual(group['members'][f'rebuilt/{name}/public-inputs.tar.gz']['sha256'],
                             case['files'][f'evaluation/publisher/{name}/public-inputs.tar.gz']['sha256'])
            self.assertEqual(public['task/source.tar.gz']['sha256'], case['source'])

    def test_no_transport_plan(self):
        path = api.HERE / 'check-32.selection.json'
        self.assertEqual(vp.sha(path), vp.SELECTION)
        plan = api.read(path)
        self.assertEqual(len(plan['units']), 23)
        self.assertEqual([c for u in plan['units'] for c in u['case_order']], list(self.doc['cases']))
        for n, unit in enumerate(plan['units'], 1):
            self.assertEqual(unit['planning_unit'], n)
            self.assertEqual(unit['arm_order'], [{'case': c, 'arm': 'BASELINE'}
                                                  for c in unit['case_order']])

    def test_paths(self):
        for value in ('', '.', '..', '/abs', 'a/b/../../c', 'a//b', 'a\\b', './a', 'a\0b'):
            with self.assertRaises(ValueError):
                api.relative(value)

    def test_no_overwrite(self):
        self.assertRaises(ValueError, api.new_tree, self.root)
        path = self.root / 'cache'
        path.write_bytes(b'old')
        self.assertRaises(FileExistsError, api.put, io.BytesIO(b'new'), path, spec(b'new'))
        self.assertEqual(path.read_bytes(), b'old')
        link = self.root / 'link'
        link.symlink_to(path)
        self.assertRaises(ValueError, api.check, link, spec(b'old'))
        self.assertRaises(ValueError, api.new_tree, link)

    def test_size_and_hash(self):
        path = self.root / 'item'
        path.write_bytes(b'abc')
        api.check(path, spec(b'abc'))
        self.assertRaises(ValueError, api.check, path, spec(b'abd'))
        self.assertRaises(ValueError, api.check, path, spec(b'abcd'))
        self.assertRaises(ValueError, api.record, io.BytesIO(b'abc'), 2)
        self.assertRaises(ValueError, api.record, io.BytesIO(b'ab'), 3)

    def test_resume(self):
        path = self.root / 'download'
        with patch.object(api.urllib.request, 'urlopen', side_effect=[
                Response(b'ab'), Response(b'cd', 206, 'bytes 2-3/4')]) as client, \
                patch.object(api.time, 'sleep'):
            api.download('https://example.invalid', path, spec(b'abcd'))
            self.assertEqual(client.call_args.args[0].get_header('Range'), 'bytes=2-')
            self.assertEqual(path.read_bytes(), b'abcd')

    def test_bad_range(self):
        path = self.root / 'download'
        path.write_bytes(b'ab')
        with patch.object(api.urllib.request, 'urlopen', return_value=Response(b'cd', 206, 'bytes 1-2/4')):
            self.assertRaises(ValueError, api.download, 'https://example.invalid', path, spec(b'abcd'))
        self.assertEqual(path.read_bytes(), b'ab')

    def test_bad_cache_never_bound(self):
        path = self.root / 'cache'
        path.write_bytes(b'bad')
        with patch.object(api.urllib.request, 'urlopen') as call:
            self.assertRaises(ValueError, api.fetch, self.root, dict(name='cache', **spec(b'new')))
            call.assert_not_called()

    def test_supplement_strict_members(self):
        name = 'cases/x/evaluation/one'
        content = b'fixture'
        sums = (spec(content)['sha256'] + '  ' + name + '\n').encode()
        def run(items):
            archive = self.root / 'test.tar.gz'
            with tarfile.open(archive, 'w:gz') as tf:
                for k, data in items:
                    member = tarfile.TarInfo(k)
                    if data is None:
                        member.type = tarfile.SYMTYPE
                        member.linkname = '../outside'
                        tf.addfile(member)
                    else:
                        member.size = len(data)
                        tf.addfile(member, io.BytesIO(data))
            with patch.object(api, 'supplement', return_value={name: spec(content)}):
                api.unpack({'archives': {'supplement': spec(archive.read_bytes())}}, archive)
        valid = [(name, content), ('SHA256SUMS', sums)]
        run(valid)
        for items in (valid * 2, valid[1:], [(name, None)], [(name, b'changed')],
                      [('../bad', b'')], valid + [('extra', b'')], [(name, content)]):
            self.assertRaises(ValueError, run, items)

    def test_native_binding_required(self):
        (self.root / 'index').write_text(json.dumps({'assets': {'one': 'bad'}}))
        row = {'files': {'base/one': spec(b'a')}, 'native': {
            'index': 'index', 'base': 'base', 'field': 'assets'}}
        (self.root / 'base').mkdir()
        (self.root / 'base/one').write_bytes(b'a')
        self.assertRaises(ValueError, api.verify_case, self.root, row)

    def test_assembly_paths_separate(self):
        keys = [k for k in api.supplement(self.doc) if k.endswith('publisher/CASES.private.json')]
        self.assertEqual(len(keys), 5)
        self.assertEqual(len({k.split('/')[1] for k in keys}), 5)
        for c, row in self.doc['cases'].items():
            if 'native' in row:
                self.assertTrue(row['files'][row['native']['index']]['lock'])

    def test_dapr_cache_refuses_symlinks(self):
        (self.root / 'link').symlink_to(self.root / 'outside')
        self.assertRaises(ValueError, api.check_modules, self.root, self.doc['dapr_modules'])

    def test_dapr_copy_requires_expanded_tree_and_keeps_existing_assets(self):
        base = self.root / 'cases' / api.DAPR
        cache = base / api.DAPR_MODULES
        (base / 'evaluation').mkdir(parents=True)
        module = self.root / 'gomod'
        value = b'module'
        checksum = hashlib.sha256(b'F\0file\0' + b'600\0' +
                                  len(value).to_bytes(8, 'big') + value).hexdigest()
        doc = dict(self.doc, dapr_modules=dict(members=1, expanded_bytes=len(value), tree=checksum))
        args = (doc, self.root / 'cases', 'install-dapr')
        with patch.object(api, 'dapr_paths', return_value=(base, cache)), \
                patch.object(api, 'verify_case') as verified:
            with self.assertRaisesRegex(ValueError, 'without --fetch-only'):
                api.runtime_dapr(*args, module)
            self.assertFalse(cache.exists())
            module.mkdir()
            (module / 'file').write_bytes(value)
            (module / 'file').chmod(0o600)
            self.assertEqual(api.runtime_dapr(*args, module), base / 'evaluation')
            self.assertEqual((cache / 'file').read_bytes(), value)
            inode = (cache / 'file').stat().st_ino
            api.runtime_dapr(*args)
            self.assertEqual((cache / 'file').stat().st_ino, inode)
            (cache / 'file').write_bytes(b'mismatch')
            with self.assertRaises(ValueError):
                api.runtime_dapr(*args, module)
            self.assertEqual((cache / 'file').read_bytes(), b'mismatch')
            self.assertTrue(all(c.args[:3] == (base, api.effective(doc)['cases'][api.DAPR], 'evaluation')
                                for c in verified.call_args_list))

    def test_dapr_portable_package(self):
        data = api.portable()
        case = self.doc['cases'][api.DAPR]
        live = api.effective(self.doc)['cases'][api.DAPR]
        native_dir = 'evaluation/R5/RW-DAPR-10220/native/'
        files = {p: (api.PORTABLE / api.relative(p)).read_bytes() for p in data['files']}
        for p, row in data['files'].items():
            self.assertEqual(spec(files[p]), row['portable'])
            self.assertEqual({k: case['files'][p][k] for k in ('sha256', 'bytes')}, row['original'])
            self.assertEqual(live['files'][p]['lock'], case['files'][p]['lock'])
        binding = json.loads(files[api.DAPR_BINDING])
        native = json.loads(files[native_dir + 'NATIVE.json'])
        route = json.loads(files['evaluation/native-release-routes/RW-DAPR-10220.json'])
        self.assertEqual(binding['module_cache'], {'path': api.DAPR_MODULES,
                                                   'tree_sha256': self.doc['dapr_modules']['tree']})
        self.assertNotIn(b'/home', files[api.DAPR_BINDING])
        for item in binding['inputs'].values():
            self.assertEqual(native['files_sha256'][item['path']], item['sha256'])
            self.assertEqual(live['files'][native_dir + item['path']]['sha256'], item['sha256'])
        for name, digest in native['files_sha256'].items():
            self.assertEqual(live['files'][native_dir + name]['sha256'], digest)
        runner = live['files'][native_dir + 'run_dapr_score_release.py']['sha256']
        self.assertEqual(route['runner']['sha256'], runner)
        self.assertEqual(route['managed_cleanup']['sha256'], runner)
        self.assertEqual(route['runner_binding']['sha256'],
                         live['files'][native_dir + 'NATIVE.json']['sha256'])
        self.assertEqual(live['adapter'], spec(files['evaluation/native-release-routes/RW-DAPR-10220.json'])['sha256'])
        self.assertNotEqual(live['adapter'], case['adapter'])
        unchanged = set(case['files']) - set(data['files'])
        self.assertEqual({p: live['files'][p] for p in unchanged}, {p: case['files'][p] for p in unchanged})

    def test_dapr_portable_replaces_only_verified_originals(self):
        cases = self.root / 'cases'
        data = api.portable()
        for p, row in data['files'].items():
            target = cases / api.DAPR / api.relative(p)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'not the publication')
            break
        with self.assertRaises(ValueError):
            api.apply_portable(self.doc, cases)
        self.assertEqual(target.read_bytes(), b'not the publication')

    def test_rebind_only_reads_locations(self):
        cid = 'example'
        cfg = dict(score_admin_lock={'entry': 'case.py', 'evaluation': {'file': 'one'},
                                     'tools': {'case.py': 'two'}}, score_published_release='r1',
                   score_identity={'adapter_sha256': 'adapter'},
                   score_public_identity={'broken-source.tar.gz': 'broken'})
        tools = self.root / 'tools'
        ev = self.root / 'evaluation'
        tools.mkdir()
        ev.mkdir()
        old = dict(case_id=cid, release='r1', adapter_sha256='adapter',
                   broken={'sha256': 'broken'}, score_timeout_seconds=900,
                   argv_template=['ignored', str(tools / 'case.py'), '--evaluation-root', str(ev),
                                  '--case-id', cid, '--patch', 'p', '--output', 'o'],
                   files={str(tools / 'case.py'): 'two', str(ev / 'file'): 'one'})
        fixture = self.root / (cid + '.json')
        fixture.write_text(json.dumps(old))
        with patch.object(api.subprocess, 'run') as proc:
            self.assertEqual(api.previous_roots(self.root, cid, cfg), (ev, tools))
            proc.assert_not_called()
        old['files'][str(ev / 'file')] = 'different'
        fixture.write_text(json.dumps(old))
        self.assertRaises(ValueError, api.previous_roots, self.root, cid, cfg)

    def test_ignore_unverified_existing_branch(self):
        release = self.root / 'release'
        release.mkdir()
        for name in ('main140_score_locks', 'cases'):
            (release / (name + '.json')).write_text('{}')
        (release / 'main140_cases.json').write_text('{"cases": {}}')
        self.assertRaises(ValueError, api.compare_locks, self.doc, self.root)

    def test_public_object_fetch_and_reuse(self):
        data = b'fixture'
        source = 'R5/tasks/test/data'
        target = self.root / 'test.tar'
        with tarfile.open(target, 'w') as tf:
            item = tarfile.TarInfo(source)
            item.size = len(data)
            tf.addfile(item, io.BytesIO(data))
        row = dict(origin='object', **spec(data), sources=[{'archive': target.name, 'member': source}])
        doc = {'cases': {'test': {'files': {'evaluation/one': row}}},
               'public_archives': {target.name: dict(name=target.name, **spec(target.read_bytes()))}}
        api.fetch_objects(doc, self.root)
        target.unlink()
        with patch.object(api.urllib.request, 'urlopen') as call:
            api.fetch_objects(doc, self.root)
            call.assert_not_called()
        obj = self.root / 'objects' / row['sha256']
        self.assertEqual(obj.read_bytes(), data)
        obj.write_bytes(b'changed')
        self.assertRaises(ValueError, api.fetch_objects, doc, self.root)

    def test_disabled_approval_on_claimed_round(self):
        (self.root / 'SELECTION.json').write_bytes((api.HERE / 'check-32.selection.json').read_bytes())
        (self.root / 'EXECUTION_LOCK.json').write_bytes(b'{}')
        plan = {'system_commit': self.doc['baseline_commit'], 'dataset': self.doc['dataset_commit'],
                'mode': 'baseline', 'rerun_standard': 'baseline-rerun-v3-20261216',
                'selection_sha256': vp.SELECTION}
        (self.root / 'ROUND.json').write_text(json.dumps(plan))
        (self.root / 'ENTRIES.json').write_text(json.dumps({'round_sha256': vp.sha(self.root / 'ROUND.json')}))
        with self.assertRaisesRegex(ValueError, 'unclaimed'):
            vp.verify(self.root)

    def test_real_archive_if_supplied(self):
        archive = os.getenv('LIVE32_ARCHIVE')
        if not archive:
            self.skipTest('Set LIVE32_ARCHIVE to check the published supplement')
        api.unpack(self.doc, Path(archive), self.root)
        cases = self.root / 'cases'
        data = api.portable()
        for p, row in data['files'].items():
            if self.doc['cases'][api.DAPR]['files'][p]['origin'] != 'score':
                api.check(cases / api.DAPR / api.relative(p), row['original'])
        self.assertEqual(self.doc['cases'][api.DAPR]['track'], 'R5')
        self.assertEqual(len(list(cases.iterdir())), 32)


if __name__ == '__main__':
    unittest.main()
