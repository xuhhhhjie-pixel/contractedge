"""Whole-panel admission, without private inputs, dispatches or score invocations."""
import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))

from contractedge.graph_repair.harness import ordinary_batch, rerun_standard
from contractedge.graph_repair.harness import post_edit_public_pair as post
import benchmark_index
import research_selection


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def test_new_phase_rows_do_not_change_the_comparison_contract():
    # Normalized registrations at ac9939f, excluding only the 40 new phase rows.
    locks = research_selection.read(benchmark_index.SCORE_LOCK)
    special = research_selection.read(ROOT / 'release/cases.json')
    assert digest(special) == '91ac9fc6e449cef25659f4a0b5b89cf98eb40aafc3d801476c370d6e0e7dd044'
    assert set(locks).isdisjoint(special)
    assert set(locks) | set(special) == set(benchmark_index.case_index())
    new = []
    for cid, lock in locks.items():
        phases = lock['resource_floors']
        assert set(phases) == {'BASELINE', 'RESEARCH'}, cid
        b, r = phases['BASELINE'], phases['RESEARCH']
        assert r['score_required_free'] == b['score_required_free']
        assert r['score_start_margin'] == b['score_start_margin']
        assert all(r[stage][field] >= b[stage][field] for stage in b for field in ('bytes', 'inodes'))
        if r['live_required_free']['bytes'] - b['live_required_free']['bytes'] == 2 * 1024**3:
            for stage, extra in post.EXTRA_FLOORS.items():
                assert r[stage] == ordinary_batch.add(b[stage], extra)
            new.append(cid)
            del phases['RESEARCH']
    assert len(new) == 40
    assert digest(sorted(new)) == '761a9a3a866de1e537cb663506ca47ed1b8eba46b82b0ebc88992aa89d6c2aa2'
    assert digest(locks) == '3b7dc4ae84bbb258818e1ac85fb668b104ec19bf14618ecc491c0dfe939f5bb1'


def test_panel_has_one_policy_per_public_route():
    import research150 as panel
    data = panel.load()
    assert data['rerun_standard'] == rerun_standard.VERSION
    assert rerun_standard.selection_enabled(data)
    assert data['research_investigation'] == 'investigation-window-v3'
    assert data['research_public_feedback'] == 'public-feedback-v3'
    rows = research_selection.validate(data)
    assert len(rows) == 150
    assert Counter(benchmark_index.case_index()[c]['track'] for c in rows) == {
        f'R{n}': 30 for n in range(1, 6)}
    assert Counter(r.get(post.OPTION) for r in rows.values()) == {
        post.HELM_INPUT_POLICY: 30, post.POLICY: 9, None: 111}
    assert sum(post.LOCATOR_FIELD in r for r in rows.values()) == 36
    assert all(set(row) <= {post.OPTION, post.LOCATOR_FIELD} for row in rows.values())
    assert all(row.get(post.OPTION) == post.HELM_INPUT_POLICY
               for cid, row in rows.items() if benchmark_index.case_index()[cid]['track'] == 'R1')


@pytest.mark.parametrize('mutate', ['role', 'method', 'seed', 'order', 'duplicate', 'unknown',
                                     'limit', 'legacy', 'outcome', 'bool', 'missing'])
def test_no_substitution_in_the_fixed_panel(mutate):
    import research150 as panel
    data = deepcopy(panel.load())
    unit = data['units'][0]
    cid = unit['case_order'][0]
    if mutate == 'role':
        unit['arm_order'][0]['arm'] = 'BASELINE'
    elif mutate == 'method':
        data['research_case_options'][cid] = {post.OPTION: post.HELM_RECHECK_POLICY}
    elif mutate == 'seed':
        unit['planning_seed_only'] += 1
    elif mutate == 'order':
        unit['case_order'].reverse()
        unit['arm_order'].reverse()
    elif mutate == 'duplicate':
        data['units'][2]['case_order'] = unit['case_order']
    elif mutate == 'unknown':
        data['rerun_standard'] = 'unregistered'
    elif mutate == 'limit':
        data['calls_per_arm'] = 24
    elif mutate == 'legacy':
        data.pop('rerun_standard')
    elif mutate == 'outcome':
        data['prior_pass'] = [cid]
    elif mutate == 'bool':
        unit['planning_unit'] = True
    else:
        data['research_case_options'].pop(cid)
    with pytest.raises(ValueError):
        panel.validate(data)


def test_exported_selections_form_one_read_only_partition(tmp_path):
    import research150 as panel
    location = tmp_path / 'selections'
    panel.write(location)
    panel.check(location)
    expected = panel.load()
    ids = []
    seeds = []
    parts = sorted(location.glob('*.selection.json'))
    assert len(parts) == 39
    for path in parts:
        data = research_selection.read(path)
        policies = research_selection.validate(data)
        assert len(data['units']) in (1, 2)
        for number, unit in enumerate(data['units'], 1):
            assert unit['planning_unit'] == number
            seeds.append(unit['planning_seed_only'])
            for cid in unit['case_order']:
                assert policies[cid] == expected['research_case_options'][cid]
                ids.append(cid)
        assert rerun_standard.selection_enabled(data)
    assert ids == [cid for u in expected['units'] for cid in u['case_order']]
    assert seeds == [u['planning_seed_only'] for u in expected['units']]
    with pytest.raises(FileExistsError):
        panel.write(location)
    extra = location / 'extra.selection.json'
    extra.write_bytes(parts[0].read_bytes())
    with pytest.raises(ValueError):
        panel.check(location)
    extra.unlink()
    parts[0].write_bytes(parts[1].read_bytes())
    with pytest.raises(ValueError):
        panel.check(location)



@pytest.mark.parametrize('bad', [{'rerun_standard': 'unknown'},
                                 {'rerun_standard': None},
                                 {'calls_per_arm': 24}])
def test_research_method_validator_refuses_downgraded_standard(bad):
    import research150 as panel
    data = panel.load()
    with pytest.raises(ValueError):
        research_selection.validate({**data, **bad})


def test_no_partial_upgrade_of_the_ordered_budget():
    import round_guard
    import research150 as panel
    selection = panel.load()
    selection['units'] = selection['units'][:2]
    limits = rerun_standard.round_limits(True, 4)
    index = dict(mode='research', rerun_standard=rerun_standard.VERSION,
                 units=[{'slots': [{}, {}]}, {'slots': [{}, {}]}], limits=limits)
    plan = dict(mode='research', rerun_standard=rerun_standard.VERSION)
    round_guard.verify_standard(selection, index, plan)
    for key in limits:
        with pytest.raises(ValueError):
            round_guard.verify_standard(selection, {**index, 'limits': {**limits, key: limits[key] + 1}}, plan)
    for record in (index, plan, selection):
        version = record.pop('rerun_standard')
        with pytest.raises(ValueError):
            round_guard.verify_standard(selection, index, plan)
        record['rerun_standard'] = version
    with pytest.raises(ValueError):
        round_guard.verify_standard(selection, index, {**plan, 'mode': 'baseline'})
    round_guard.verify_standard({'mode': 'pairs'}, {}, {})
