from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/plan_live_score_resources.py'


def load():
    spec = spec_from_file_location('live_score_resources', SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def amount(byte_count, inode_count):
    return {'bytes': byte_count, 'inodes': inode_count}


def test_tempo_single_device_accounts_for_sealed_delivery_at_score_start():
    plan = load().plan(
        live_required_free={'2050': amount(3914240908, 100000)},
        sealed_retained={'2050': amount(600526848, 66533)},
        score_required_free={'2050': amount(3902701568, 100000)},
        score_start_margin={'2050': amount(134217728, 0)},
    )
    assert plan['2050']['score_phase_against_pre_live_free'] == amount(4637446144, 166533)
    assert plan['2050']['minimum_at_live_start'] == amount(4637446144, 166533)
    assert 3997171712 < plan['2050']['minimum_at_live_start']['bytes']


def test_device_specific_overlaps_and_higher_live_peak():
    plan = load().plan(
        live_required_free={'live': amount(900, 30), 'shared': amount(440, 100)},
        sealed_retained={'live': amount(50, 3), 'shared': amount(200, 3)},
        score_required_free={'score': amount(700, 50), 'shared': amount(350, 5)},
        score_start_margin={'score': amount(25, 1)},
    )
    assert plan['live']['minimum_at_live_start'] == amount(900, 30)
    assert plan['score']['minimum_at_live_start'] == amount(725, 51)
    assert plan['shared']['minimum_at_live_start'] == amount(550, 100)


@pytest.mark.parametrize('invalid', [-1, True, float('inf'), '600'])
def test_reject_unaccountable_measurement(invalid):
    with pytest.raises(ValueError):
        load().plan({}, {'shared': amount(invalid, 1)}, {})
