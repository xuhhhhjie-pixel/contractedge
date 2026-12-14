"""A sealed, privately held manifest binds every delegate input."""
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
from r5_private_index import expand, published

CASE = 'RW-EXAMPLE-001'
BASE = 'R5/' + CASE + '/native/'
ROUTE = 'native-release-routes/' + CASE + '.json'


def write(root, name, data):
    path = root/name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256(data).hexdigest()


def build(root, dapr=False, amendment=None):
    table = {key: write(root, BASE+key, key.encode())
             for key in ('source.bin', 'adapter.bin', 'entry.py', 'helper.py', 'assets/01.bin')}
    total = {BASE+k: v for k, v in table.items()}
    inner = dict(schema_version='contractedge.r5_immutable_delegate.v1', case_id=CASE, files=table)
    if dapr:
        inner = dict(schema_version='contractedge.dapr_score_release_candidate.v1', files_sha256=table)
    if amendment:
        amendment(inner)
    total[BASE+'NATIVE.json'] = write(root, BASE+'NATIVE.json', json.dumps(inner).encode())
    route = dict(case_id=CASE, schema_version='contractedge.native_release_score_route.v1')
    for name, key in dict(runner_binding='NATIVE.json', broken='source.bin', runner='entry.py',
                          native_adapter='adapter.bin', managed_cleanup='entry.py').items():
        route[name] = dict(path=BASE+key, sha256=total[BASE+key])
    total[ROUTE] = write(root, ROUTE, json.dumps(route).encode())
    return total


@pytest.mark.parametrize('dapr', [False, True])
def test_roundtrip_private_inputs(tmp_path, dapr):
    table = build(tmp_path, dapr)
    public = published(tmp_path, CASE, table)
    assert set(public) == set(table) - {BASE+'assets/01.bin'}
    assert table[BASE+'assets/01.bin'] not in json.dumps(public)
    assert expand(tmp_path, CASE, public) == table
    with pytest.raises(ValueError):
        expand(tmp_path, CASE, table)
    with pytest.raises(ValueError):
        published(tmp_path, CASE, {**table, 'unlisted': '1'*64})


@pytest.mark.parametrize('victim', ['assets/01.bin', 'helper.py', 'NATIVE.json', 'source.bin'])
@pytest.mark.parametrize('change', ['missing', 'replace', 'symlink'])
def test_wrong_private_input(tmp_path, victim, change):
    table = build(tmp_path)
    public = published(tmp_path, CASE, table)
    path = tmp_path/BASE/victim
    previous = path.read_bytes()
    path.unlink()
    if change == 'replace':
        path.write_bytes(b'other')
    if change == 'symlink':
        (tmp_path/'other').write_bytes(previous)
        path.symlink_to(tmp_path/'other')
    with pytest.raises((ValueError, FileNotFoundError)):
        expand(tmp_path, CASE, public)


@pytest.mark.parametrize('key', ['../file', 'a/../../b', '/tmp/f', 'a//b', './x', '', 'NATIVE.json'])
def test_noncanonical_and_recursive_names(tmp_path, key):
    table = build(tmp_path, amendment=lambda inner: inner['files'].update({key: '0'*64}))
    with pytest.raises(ValueError):
        published(tmp_path, CASE, table)


@pytest.mark.parametrize('changes', [dict(case_id='RW-OTHER'), dict(schema_version='bad'),
                                     dict(files_sha256={}), dict(files={'other': 'x'})])
def test_misbound_manifest(tmp_path, changes):
    table = build(tmp_path, amendment=lambda inner: inner.update(changes))
    with pytest.raises(ValueError):
        published(tmp_path, CASE, table)


def test_wrong_outer_and_incomplete_top_level(tmp_path):
    full = build(tmp_path)
    lock = published(tmp_path, CASE, full)
    for key in lock:
        with pytest.raises(ValueError):
            expand(tmp_path, CASE, {**lock, key: '0'*64})
        with pytest.raises(ValueError):
            expand(tmp_path, CASE, {k:v for k,v in lock.items() if k != key})


def test_parent_directory_symlink(tmp_path):
    full = build(tmp_path)
    lock = published(tmp_path, CASE, full)
    path = tmp_path/BASE/'assets'
    path.rename(tmp_path/'elsewhere')
    path.symlink_to(tmp_path/'elsewhere')
    with pytest.raises(ValueError):
        expand(tmp_path, CASE, lock)
