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


# Allocated bytes and entry counts after a local fixture with both source
# copies present. These bound storage only; there is no model or score result.
SEALED_SAMPLES = {
    'CRI-O-7954': (364560384, 42878),
    'R3-GARDEN-6713': (423841792, 14568),
    'R3-PULUMI-KUBERNETES-4426': (1237069824, 56158),
    'R4-AWS-LBC-4876': (184897536, 5613),
    'R4-CERTMANAGER-9204': (509759488, 7306),
    'R4-EXTERNAL-DNS-6661': (594591744, 3619),
    'R4-EXTERNAL-SECRETS-6821': (416993280, 8838),
    'R4-FLINK-OPERATOR-1168': (1142472704, 6102),
    'R4-PROVIDER-UPJET-AZURE-1247': (746926080, 60667),
    'R4-PROVIDER-UPJET-AZURE-1260': (747290624, 60721),
    'R4-PROVIDER-UPJET-GCP-1015': (825745408, 35654),
    'R4-PROVIDER-UPJET-GCP-875': (553668608, 35339),
    'R4-UPJET-564': (112541696, 1584),
    'R4-UPJET-640': (114274304, 2110),
    'R4-UPJET-AWS-2137': (97931264, 329),
    'R4-UPJET-GCP-1027': (111845376, 283),
    'RW-ALERTMANAGER-4705': (97595392, 3331),
    'RW-ALERTMANAGER-5040': (110641152, 3571),
    'RW-ALLOY-6818': (1894776832, 21430),
    'RW-COREDNS-7562': (68288512, 4628),
    'RW-CROSSPLANE-7523': (214196224, 5435),
    'RW-CROSSPLANE-PROVIDER-AWS-2256': (258224128, 12045),
    'RW-DAPR-10220': (340754432, 22347),
    'RW-DAPR-9173': (234086400, 15393),
    'RW-DAPR-9612': (237547520, 18891),
    'RW-FLUENT-BIT-10720': (499675136, 46127),
    'RW-FLUENT-BIT-12495': (633966592, 56561),
    'RW-HAPROXY-0D540394': (81502208, 7114),
    'RW-HAPROXY-HASH-NUMERIC-001': (79060992, 7146),
    'RW-HAPROXY-REDIRECT-QS-001': (73220096, 6600),
    'RW-ISTIO-2944': (139063296, 8644),
    'RW-KUBE-STATE-METRICS-2918': (119054336, 1972),
    'RW-KYVERNO-17310': (978919424, 44738),
    'RW-NATS-SERVER-6609': (50929664, 2948),
    'RW-OPENCLAW-111511': (3569901568, 114996),
    'RW-OTEL-COLLECTOR-15572': (121798656, 12911),
    'RW-OTEL-COLLECTOR-15868': (72388608, 13155),
    'RW-OTEL-OPERATOR-2171': (803680256, 3619),
    'RW-PROMETHEUS-19838': (630038528, 8473),
    'RW-PROVIDER-AWS-2343': (258596864, 12057),
}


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
            sampled = dict(zip(('bytes', 'inodes'), SEALED_SAMPLES[cid]))
            assert r['live_required_free'] == ordinary_batch.add(
                b['live_required_free'], post.EXTRA_FLOORS['live_required_free'])
            for field, unit in (('bytes', 256 * 1024**2), ('inodes', 8192)):
                excess = max(0, sampled[field] - b['sealed_retained'][field])
                topup = (excess + unit - 1) // unit * unit
                for stage in ('sealed_retained', 'post_score_retained'):
                    assert r[stage][field] == b[stage][field] + post.EXTRA_FLOORS[stage][field] + topup
                assert r['sealed_retained'][field] >= sampled[field] + post.EXTRA_FLOORS['sealed_retained'][field]
                assert r['live_required_free'][field] >= r['post_score_retained'][field]
            new.append(cid)
            del phases['RESEARCH']
    assert len(new) == 40 and set(new) == set(SEALED_SAMPLES)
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


@pytest.mark.parametrize('arm', ['RESEARCH', 'BASELINE'])
@pytest.mark.parametrize('route', [None, {'kind': 'published-build'}])
def test_draft_next_slot_checks_the_bound_predecessor(tmp_path, monkeypatch, arm, route):
    import live
    from contractedge.dataset.benchmark import file_sha

    mode = arm.lower()
    first = 'R3-KUSTOMIZE-5940' if route is None else 'build-fixture'
    tag = first + '.' + arm
    other = 'next.' + arm
    previous = tmp_path / 'first'
    previous.mkdir()
    money = previous / 'money.json'
    freeze = tmp_path / 'fixture'
    resources = tmp_path / 'manifest'
    provider = tmp_path / 'fixture-provider'
    for item in (money, freeze, resources, provider):
        item.write_text('{}')
    profile = tmp_path / 'profile'
    profile.write_text(json.dumps({
        rerun_standard.FIELD: rerun_standard.VERSION, 'case': {'id': 'next', 'dataset_release': 'fixture'},
        'budget': {'calls': rerun_standard.CALLS}}))
    prior = {'id': first, 'arm': arm, 'shared_public': route, 'live_out': str(previous),
             'score_out': str(tmp_path / 'unused')}
    row = {'slot': {'id': 'next', 'arm': arm, 'profile': str(profile), 'live_out': str(tmp_path / 'next')},
           'quote': {'sha256': 'fixture'}, 'inputs': {}, 'files': {}, 'body': 'unused'}
    plan = {'mode': mode, 'order': [tag, other], 'slots': {tag: {'slot': prior}, other: row},
            'resources': str(resources), rerun_standard.FIELD: rerun_standard.VERSION}
    opening = {'prior_ledgers': {'fixture': 'test'}, 'separate_prior_ledgers': {},
               'ledger_root': 'unused', 'ledger_patterns': [], 'historical_totals': {},
               'independent_cap_micro_cny': 10_000_000}

    # Exercise the real refusal before substituting a closed case and a supervisor exit.
    with pytest.raises(ValueError, match='did not close cleanly'):
        live.draft(plan, row, freeze, provider, opening)
    observed = []

    def completed(slot, digest, *, bind_run, fusion):
        assert slot == prior and slot['shared_public'] == route
        assert digest == file_sha(resources) and bind_run and fusion
        observed.append('closed')

    def exited(path, journal, *, slot, freeze):
        assert path == previous and slot == tag and freeze == file_sha(tmp_path / 'fixture')
        observed.append('exited')

    monkeypatch.setattr(ordinary_batch, 'require_predecessor', completed)
    monkeypatch.setattr(live.live_supervision, 'require_successful_exit', exited)
    result = live.draft(plan, row, freeze, provider, opening)
    assert observed == ['closed', 'exited']
    assert result['status'] == 'DRAFT_NOT_AUTHORIZED'
    assert result['max_calls'] == 250 and result['cap_micro_cny'] == result['funding_cap_micro_cny'] == 10_000_000
    assert result['separate_prior_ledgers'] == {str(money): file_sha(money)}
    assert opening['separate_prior_ledgers'] == {} and not (tmp_path / 'next').exists()
