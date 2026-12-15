"""The extended independent scoring budget must see the frozen file registry."""
from pathlib import Path
import json
import sys

import pytest

SYSTEM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYSTEM/'release'))

import score_admin
from score_time_envelope import CASE
from supplemental_score_launch import score_timeout
from tests.test_score_time_envelope import route, checksum, ASSETS


@pytest.fixture
def launch_input(route, tmp_path):
    target = tmp_path / 'routes'
    target.mkdir()
    adapter = target / 'adapter.json'
    adapter.write_text(json.dumps(route))
    helper = SYSTEM / 'release' / 'score_time_envelope.py'
    files = {str(tmp_path / route[k]['path']): route[k]['sha256'] for k in ASSETS}
    files.update({str(adapter):checksum(adapter), str(helper):checksum(helper)})
    images = dict.fromkeys(route['score_time_envelope']['runtime_images'].values(), 'sha256:'+'c'*64)
    plan = dict(case_id=CASE, score_timeout_seconds=5550, adapter_path=str(adapter),
                adapter_sha256=checksum(adapter), images=images)
    return plan, files


def test_binding_order_keeps_files_and_envelope_before_writing(tmp_path, launch_input, monkeypatch):
    plan, files = launch_input
    stage = tmp_path / 'prepared'
    delivery = {'replay_tree':'a'*40}
    # Reproduce the historical call with no actual Docker, score or claim.
    with pytest.raises(KeyError, match='files'):
        score_timeout(plan)
    seen = []
    def require_resources(candidate):
        assert not stage.exists()
        seen.append(score_timeout(candidate))
    monkeypatch.setattr(score_admin, 'verify_resources', require_resources)
    score_admin.write_binding(stage, plan, files, delivery, 'b'*64)
    assert seen == [5550]
    receipt = stage / 'DELIVERY_RECEIPT.json'
    saved = json.loads((stage / 'FREEZE.json').read_text())
    assert saved['files'] == {**files, str(receipt):checksum(receipt)}
    assert score_timeout(saved) == 5550
    assert str(receipt) not in files
    with pytest.raises(FileExistsError):
        monkeypatch.setattr(score_admin, 'verify_resources', score_timeout)
        score_admin.write_binding(stage, plan, files, delivery, 'b'*64)


@pytest.mark.parametrize('invalid', ['adapter', 'shim', 'helper', 'timeout', 'images', 'case', 'digest'])
def test_rejected_route_leaves_no_binding(tmp_path, launch_input, monkeypatch, invalid):
    plan, files = launch_input
    stage = tmp_path / 'prepared'
    if invalid == 'adapter':
        files.pop(plan['adapter_path'])
    elif invalid == 'shim':
        files.pop(str(tmp_path/'transport_shim'))
    elif invalid == 'helper':
        files.pop(str(SYSTEM/'release'/'score_time_envelope.py'))
    elif invalid == 'timeout':
        plan['score_timeout_seconds'] += 1
    elif invalid == 'images':
        plan['images'].popitem()
    elif invalid == 'case':
        plan['case_id'] = 'another-case'
    elif invalid == 'digest':
        Path(plan['adapter_path']).write_bytes(b'{}')
    monkeypatch.setattr(score_admin, 'verify_resources', score_timeout)
    with pytest.raises(ValueError):
        score_admin.write_binding(stage, plan, files, {'replay_tree':'a'*40}, 'b'*64)
    assert not stage.exists()


def test_default_timeout_unchanged(tmp_path, monkeypatch):
    stage = tmp_path / 'prepared'
    seen = []
    monkeypatch.setattr(score_admin, 'verify_resources', lambda p:seen.append(score_timeout(p)))
    score_admin.write_binding(stage, {}, {}, {'replay_tree':'a'*40}, 'b'*64)
    assert seen == [900]
    assert list(json.loads((stage/'FREEZE.json').read_text())['files']) == [str(stage/'DELIVERY_RECEIPT.json')]
