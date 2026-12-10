"""live.score_binding pins the Broken archive by digest, not by file name; other pinned files keep name and digest."""
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

system = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(system/'release'), str(system/'scripts')]
import live  # noqa: E402

CASE = 'RW-FIXTURE-1'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fixture(tmp_path, *, broken_name='broken-source.tar.gz', adapter_name='adapter.json',
            pinned_broken=None, declared_broken_path=None):
    """Write an admin binding and the release config it must match; return (admin, config)."""
    evaluation, tools, admin = (tmp_path/name for name in ('evaluation', 'tools', 'admin'))
    for directory in (evaluation, tools, admin):
        directory.mkdir()
    entry, adapter, broken = tools/'score_case.py', evaluation/adapter_name, evaluation/broken_name
    entry.write_text('entry')
    adapter.write_text('adapter')
    broken.write_text('broken source archive')
    files = {str(path): digest(path) for path in (entry, adapter, broken)}
    binding = {'case_id': CASE, 'release': 'r-test', 'files': files, 'images': {}, 'adapter_sha256': digest(adapter),
               'baseline_tree': 'tree', 'adapter_path': str(adapter),
               'broken': {'path': declared_broken_path or str(broken), 'sha256': digest(broken)},
               'argv_template': [sys.executable, str(entry), '--evaluation-root', str(evaluation), '--case-id', CASE,
                                 '--patch', '<patch>', '--output', '<output>']}
    (admin/f'{CASE}.json').write_text(json.dumps(binding))
    config = {'score_published_release': 'r-test', 'score_identity': {'adapter_sha256': digest(adapter),
                                                                       'baseline_tree': 'tree'},
              'score_images': {},
              'score_admin_lock': {'entry': 'score_case.py', 'tools': {'score_case.py': digest(entry)},
                                   'evaluation': {adapter_name: digest(adapter), broken_name: digest(broken)}},
              'score_public_identity': {'adapter.json': digest(adapter),
                                        'broken-source.tar.gz': pinned_broken or digest(broken)}}
    return admin, config


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    monkeypatch.setattr(live.ordinary_batch, 'verify_scoring_assets', lambda cases: None)


def test_existing_broken_source_name_still_passes(tmp_path):
    admin, config = fixture(tmp_path)
    assert live.score_binding(admin, CASE, config)[1]['case_id'] == CASE


@pytest.mark.parametrize('name', ['source.tar.gz', 'broken-source-v3.tar.gz'])
def test_broken_archive_stored_under_another_name_passes_by_digest(tmp_path, name):
    admin, config = fixture(tmp_path, broken_name=name)
    assert live.score_binding(admin, CASE, config)[1]['broken']['path'].endswith(name)


def test_renamed_broken_archive_with_a_wrong_pinned_digest_fails(tmp_path):
    admin, config = fixture(tmp_path, broken_name='source.tar.gz', pinned_broken='0' * 64)
    with pytest.raises(ValueError, match='Missing pinned admin file: broken-source.tar.gz'):
        live.score_binding(admin, CASE, config)


def test_declared_broken_path_must_be_a_bound_file_with_the_digest(tmp_path):
    admin, config = fixture(tmp_path, broken_name='source.tar.gz', declared_broken_path=str(tmp_path/'unbound.tar.gz'))
    with pytest.raises(ValueError, match='Missing pinned admin file: broken-source.tar.gz'):
        live.score_binding(admin, CASE, config)


@pytest.mark.parametrize('broken_name', ['broken-source.tar.gz', 'source.tar.gz'])
def test_renamed_adapter_still_fails(tmp_path, broken_name):
    admin, config = fixture(tmp_path, broken_name=broken_name, adapter_name='adapter-renamed.json')
    with pytest.raises(ValueError, match='Missing pinned admin file: adapter.json'):
        live.score_binding(admin, CASE, config)


def test_missing_adapter_still_fails(tmp_path):
    admin, config = fixture(tmp_path, broken_name='source.tar.gz')
    path = admin/f'{CASE}.json'
    binding = json.loads(path.read_text())
    adapter = next(name for name in binding['files'] if name.endswith('adapter.json'))
    del binding['files'][adapter]
    path.write_text(json.dumps(binding))
    with pytest.raises(ValueError, match='Missing current release score asset'):
        live.score_binding(admin, CASE, config)


def test_the_broken_archive_exemption_does_not_cover_other_names(tmp_path):
    admin, config = fixture(tmp_path, broken_name='source.tar.gz')
    # Pin another file whose digest equals the declared Broken archive: its own name must still be found.
    config['score_public_identity']['environment.json'] = digest(tmp_path/'evaluation/source.tar.gz')
    with pytest.raises(ValueError, match='Missing pinned admin file: environment.json'):
        live.score_binding(admin, CASE, config)
