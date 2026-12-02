from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_entry, common_paid, rollover


def test_rollover_requires_closed_parent_order_and_single_allocation(tmp_path):
    def write(file, data):
        common_paid.durable_json(file, data)
        return {'path': str(file), 'sha256': file_sha(file)}

    reports = tmp_path/'reports'
    parent = reports/'old/run'
    pair = reports/'pair'
    parent.mkdir(parents=True)
    pair.mkdir()
    source = Path(__file__).resolve().parents[1]/'configs'
    config = tmp_path/'registration.json'
    fake_key = tmp_path/'fake-key'
    fake_key.touch(mode=0o600)
    root = str(reports)
    write(config, {'base_url': common_paid.OFFICIAL_ENDPOINT, 'model': 'deepseek-flash',
                   'benchmark_dispatch_paused': False, 'automatic_retry': False, 'api_key_file': str(fake_key)})
    parent_auth = write(parent.parent/'AUTHORIZATION.json', {
        'schema': 'contractedge.common_live_paid.independent.v1', 'status': 'AUTHORIZED',
        'funding_cap_micro_cny': 5_000_000, 'cap_micro_cny': 5_000_000,
        'out': str(parent), 'ledger_root': root, 'run_id': 'finished'})
    parent_claim = write(parent/'paid_claim.json', {'run_id':'finished', 'authorization_sha256': parent_auth['sha256']})
    parent_closed = write(parent/'generation_closed.json', {'closed':True,'transport_entries':1})
    parent_ledger = write(parent/'money.json', {'settings': {'limit_micro_cny': 5_000_000},
        'calls':[{'status':'SETTLED','charged_micro_cny':202_762}]})
    legacy = write(reports/'legacy.json', {'calls':[]})
    arms = {}
    args = {}
    profiles = {}
    for arm in rollover.ARMS:
        profile = common_entry.load_profile(source/f'common-live-m2-{arm}-loopback.json')
        profile['pricing'].update(usage_kind='PROVIDER_REPORTED', limit_cny='2.00')
        profile_path = pair/f'{arm}-profile.json'
        profile_sha = write(profile_path, profile)['sha256']
        out = pair/'run'/arm
        arms[arm] = {'out':str(out), 'run_id':arm, 'profile_sha256':profile_sha, 'cap_micro_cny':2_000_000}
        profiles[arm] = common_entry.load_profile(profile_path)
        args[arm] = SimpleNamespace(profile=profile_path, provider_config=config, authorization=pair/f'{arm}.json',
                                    endpoint=common_paid.OFFICIAL_ENDPOINT)
    plan = {'parent': dict(authorization=parent_auth, ledger=parent_ledger, closed=parent_closed, claim=parent_claim),
            'order':['off','on'],'arms':arms,'cap_micro_cny':4_000_000}
    ref = write(pair/'plan.json', plan)
    frozen = {}
    for arm in rollover.ARMS:
        frozen[arm] = dict(arms[arm], schema=rollover.SCHEMA, status='AUTHORIZED', arm=arm, source='fixture',
            endpoint=common_paid.OFFICIAL_ENDPOINT, provider_config_sha256=file_sha(config), case_id='R3-KUSTOMIZE-5940',
            max_calls=24, assets={}, files={ref['path']: ref['sha256']}, ledger_root=root,
            separate_prior_ledgers={parent_ledger['path']:parent_ledger['sha256']},
            prior_ledgers={legacy['path']:legacy['sha256']}, ledger_patterns=['*/run/*/money.json'],
            independent_cap_micro_cny=3_000_000,historical_totals={'known':0,'unknown':0},rollover_plan=ref)
        write(args[arm].authorization, frozen[arm])

    def bind(arm):
        return common_paid.bind(args[arm], profiles[arm], Path(arms[arm]['out']), {})

    shortage = deepcopy(plan)
    shortage['parent']['ledger'] = write(parent/'shortfall.json', {'settings': {'limit_micro_cny':5_000_000}, 'calls':[]})
    bad = dict(frozen['off'], rollover_plan=write(pair/'altered.json', shortage))
    write(args['off'].authorization, bad)
    with pytest.raises(ValueError, match='confirmed closed'):
        bind('off')
    write(args['off'].authorization, frozen['off'])
    off, on = bind('off'), bind('on')
    assert off.rollover_funding['parent_available_micro_cny'] == 4_797_238
    with pytest.raises(ValueError, match='OFF arm must claim'):
        common_paid.claim_run(Path(arms['on']['out']), on)
    off_out = Path(arms['off']['out'])
    common_paid.claim_run(off_out, off)
    with pytest.raises(FileExistsError):
        common_paid.claim_run(off_out, off)
    other = dict(off.rollover_funding, plan_sha256='different')
    with pytest.raises(ValueError, match='already allocated'):
        rollover.claim(other)
    write(off_out/'generation_closed.json', {'closed':True})
    write(off_out/'result.json', {'run_status':'ProviderStop','delivery':{'status':'EMPTY_PATCH'}})
    with pytest.raises(ValueError, match='safely close'):
        common_paid.claim_run(Path(arms['on']['out']), on)
    write(off_out/'result.json', {'run_status':'BudgetStop','delivery':{'status':'EMPTY_PATCH'}})
    write(off_out/'money.json', {'calls':[]})
    common_paid.claim_run(Path(arms['on']['out']), bind('on'))
    assert file_sha(parent/'money.json') == parent_ledger['sha256']

    # Residual funding must reserve the original pair's full allocation.
    usage = deepcopy(profiles['on'])
    usage['m2_usage_task'] = {'file': 'task.json', 'sha256': 'a'*64}
    usage['budget'].update(calls=4, wall_seconds=900)
    usage['pricing']['limit_cny'] = '0.60'
    usage['request_capacity'] = dict(context_limit=102400, wire_limit_bytes=262144, fee_limit_micro_cny=300000)
    usage_path = pair/'usage.json'
    write(usage_path, usage)
    assert common_entry.load_profile(usage_path) == usage

    on_out = Path(arms['on']['out'])
    on_ledger = write(on_out/'money.json', {'calls': []})
    on_closed = write(on_out/'generation_closed.json', {'closed': True, 'transport_entries': 0})
    off_ledger = write(off_out/'money.json', {'calls': []})
    off_closed = write(off_out/'generation_closed.json', {'closed': True, 'transport_entries': 0})
    scope = reports/'diagnostic'
    scope.mkdir()
    out = scope/'future-paid-m2-explicit-a1'
    auth = scope/'auth.json'
    first_request = write(scope/'request.body', {'messages': []})
    prior_registry = Path(off.rollover_funding['registry'])
    approval = dict(frozen['off'], schema=rollover.USAGE_SCHEMA, out=str(out), run_id=out.name,
                    profile_sha256=file_sha(usage_path), cap_micro_cny=600_000, max_calls=4,
                    initial_request_sha256=first_request['sha256'], initial_request=first_request,
                    prior_pair_registry={'path':str(prior_registry), 'sha256':file_sha(prior_registry)},
                    prior_pair_closed={'off':off_closed,'on':on_closed},
                    files={ref['path']:ref['sha256'],first_request['path']:first_request['sha256']},
                    separate_prior_ledgers={parent_ledger['path']:parent_ledger['sha256'],
                                            on_ledger['path']:on_ledger['sha256'],
                                            off_ledger['path']:off_ledger['sha256']})
    write(auth, approval)
    usage_args = SimpleNamespace(profile=usage_path, provider_config=config, authorization=auth,
                                 endpoint=common_paid.OFFICIAL_ENDPOINT)
    for altered, message in [
        (dict(approval, initial_request_sha256='b'*64), 'frozen M2 usage limits'),
        (dict(approval, schema=rollover.SCHEMA), 'dedicated residual funding'),
    ]:
        write(auth, altered)
        with pytest.raises(ValueError, match=message):
            common_paid.bind(usage_args, usage, out, {})
    write(auth, approval)
    usage_binding = common_paid.bind(usage_args, usage, out, {})
    assert usage_binding.rollover_funding['unallocated_before_micro_cny'] == 797_238
    assert usage_binding.rollover_funding['unallocated_after_micro_cny'] == 197_238
    common_paid.claim_run(out, usage_binding)
    with pytest.raises(FileExistsError):
        common_paid.claim_run(out, usage_binding)
    # The receipt blocks another claim independently of the run directory.
    with pytest.raises(ValueError, match='already been allocated'):
        rollover.claim(usage_binding.rollover_funding)
    with pytest.raises(ValueError, match='different output'):
        common_paid.claim_run(out.with_name('other'), usage_binding)
    assert file_sha(prior_registry) == approval['prior_pair_registry']['sha256']


def test_preferred_repair_uses_only_the_separate_closed_parent(tmp_path):
    def record(path, data):
        common_paid.durable_json(path, data)
        return {'path': str(path), 'sha256': file_sha(path)}

    parent = tmp_path/'prior'
    parent.mkdir()
    out = tmp_path/'single-repair'
    old = record(parent/'authorization.json', {
        'schema': 'contractedge.common_live_paid.independent.v1', 'status': 'AUTHORIZED',
        'funding_cap_micro_cny': 2_000_000, 'cap_micro_cny': 2_000_000,
        'ledger_root': str(tmp_path), 'out': str(parent), 'run_id': 'original'})
    claim = record(parent/'paid_claim.json', {
        'authorization_sha256': old['sha256'], 'run_id': 'original'})
    closed = record(parent/'generation_closed.json', {'closed': True, 'transport_entries': 1})
    ledger = record(parent/'money.json', {
        'settings': {'limit_micro_cny': 2_000_000},
        'calls': [{'status': 'SETTLED', 'charged_micro_cny': 141876}]})
    first = record(tmp_path/'first.body', {'messages': []})
    approval = {'parent': dict(authorization=old, ledger=ledger, closed=closed, claim=claim),
                'ledger_root': str(tmp_path), 'separate_prior_ledgers': {ledger['path']: ledger['sha256']},
                'run_id': out.name, 'initial_request': first, 'initial_request_sha256': first['sha256'],
                'files': {first['path']: first['sha256']}}
    profile = {'m2_prefer': True, 'm2': {'m2_retrieval': True},
               'budget': {'calls': 24, 'tokens': 1_600_000, 'wall_seconds': 3600, 'finalization_seconds': 180},
               'request_capacity': {'context_limit': 102400, 'wire_limit_bytes': 262144,
                                    'fee_limit_micro_cny': 300000}}
    expected = {'out': str(out), 'cap_micro_cny': 1_200_000}
    with pytest.raises(ValueError, match='frozen limits'):
        rollover.validate_repair(dict(approval, initial_request_sha256='invalid'), expected, profile)
    with pytest.raises(ValueError, match='frozen limits'):
        rollover.validate_repair(approval, dict(expected, cap_micro_cny=1_200_001), profile)
    funding = rollover.validate_repair(approval, expected, profile)
    assert funding['unallocated_after_micro_cny'] == 658124
    assert not Path(funding['registry']).exists()
    rollover.claim(funding)
    with pytest.raises(ValueError, match='already has an allocation'):
        rollover.claim(funding)
    with pytest.raises(ValueError, match='free parent balance'):
        rollover.validate_repair(approval, expected, profile)
    assert file_sha(parent/'money.json') == ledger['sha256']
