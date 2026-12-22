"""Bounded opt-in concurrency. The default stays one holder on the published lock."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import host_admission as host


@pytest.fixture(autouse=True)
def gate(tmp_path, monkeypatch):
    monkeypatch.setattr(host, 'work_gate_path', lambda: tmp_path / 'gate.lock')


def test_default_allows_one_holder():
    with host.exclusive_heavy_slot() as first:
        assert first == 1
        with pytest.raises(BlockingIOError):
            with host.exclusive_heavy_slot():
                pass
    with host.exclusive_heavy_slot() as again:
        assert again == 1


def test_three_slots_count_a_default_holder_and_refuse_a_fourth():
    with host.exclusive_heavy_slot(), host.exclusive_heavy_slot(3) as b, host.exclusive_heavy_slot(3) as c:
        assert (b, c) == (2, 3)
        with pytest.raises(BlockingIOError):
            with host.exclusive_heavy_slot(3):
                pass


def test_a_failure_inside_the_slot_is_not_hidden_and_frees_it():
    with pytest.raises(BlockingIOError, match='inner'):
        with host.exclusive_heavy_slot(3):
            raise BlockingIOError('inner')
    with host.exclusive_heavy_slot() as slot:
        assert slot == 1


@pytest.mark.parametrize('slots', [0, 9, True, '2'])
def test_other_values_are_refused(slots):
    with pytest.raises(ValueError):
        with host.exclusive_heavy_slot(slots):
            pass


def test_eight_slots_refuse_a_ninth():
    import contextlib
    with contextlib.ExitStack() as stack:
        held = [stack.enter_context(host.exclusive_heavy_slot(8)) for _ in range(8)]
        assert held == list(range(1, 9))
        with pytest.raises(BlockingIOError):
            with host.exclusive_heavy_slot(8):
                pass
