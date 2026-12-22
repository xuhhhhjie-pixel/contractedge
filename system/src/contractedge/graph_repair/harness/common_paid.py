"""Bind a single authorized real Live run to frozen inputs and prior spending."""
from dataclasses import dataclass
from decimal import Decimal
import json
import os
import re
from pathlib import Path
import stat

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import bridge_checks, post_edit_public_pair
from contractedge.graph_repair.state import write_json
from contractedge.graph_repair.harness import rollover

OFFICIAL_ENDPOINT = 'https://api.deepseek.com'
MODEL = {'id': 'deepseek-flash', 'temperature': 0, 'thinking': 'disabled',
         'max_output_tokens': 8192, 'request_seconds': 120}
RATES = {'input_cny_per_million': '2', 'output_cny_per_million': '8'}
SUPPLIED_SCHEMA = 'contractedge.common_live_paid.independent.supplied-source.v1'
INITIAL_RETRIEVAL_SCHEMA = 'contractedge.common_live_paid.independent.initial-retrieval.v1'
FUSION_SCHEMA = 'contractedge.common_live_paid.independent.research-fusion.v1'
FUSION_PAIR_SCHEMA = 'contractedge.common_live_paid.independent.research-fusion-pair.v1'
PUBLISHED_BUILD_SCHEMA = 'contractedge.common_live_paid.independent.published-build.v1'
ACTION_BUDGET_DIAGNOSTIC = 'published-build-24-v1'
PUBLISHED_BUILD_M2_PAIR = 'published-build-m2-pair-24-v1'
RESEARCH_CAPACITY = {'context_limit': 102400, 'wire_limit_bytes': 262144, 'fee_limit_micro_cny': 300000}


def published_build(profile):
    return profile.get('research', {}).get('m4', {}).get('kind') == 'published-build'


def read(path):
    return json.loads(path.read_text())


def durable_json(path, record):
    write_json(path, record)
    with path.open('rb') as stream:
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class PaidBinding:
    registration: Path
    registration_sha256: str
    key_file: Path
    authorization_sha256: str
    cap_micro_cny: int
    previous_known_micro_cny: int
    previous_unknown_micro_cny: int
    previous_available_micro_cny: int
    run_id: str
    funding_mode: str
    initial_request_sha256: str | None
    rollover_funding: dict | None = None

    def credential(self):
        # The key is read at the host transport boundary, never through env,
        # the method container, the frozen profile or the authorization.
        if file_sha(self.registration) != self.registration_sha256:
            raise ValueError('The official provider registration changed')
        info = self.key_file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError('The registered provider key requires private owner-only permissions')
        key = self.key_file.read_text().strip()
        if not key or any(ch.isspace() for ch in key):
            raise ValueError('The registered provider credential is invalid')
        return key

    def receipt(self):
        return {k: v for k, v in vars(self).items() if k not in {'registration','key_file'}}


def claim_run(out, binding=None):
    """Once claimed, even an interrupted directory permanently consumes the run."""
    if out.exists():
        raise FileExistsError(out)
    if binding is not None and binding.rollover_funding is not None:
        funding = binding.rollover_funding
        if 'out' in funding and funding['out'] != str(out):
            raise ValueError('The M2 allocation is bound to a different output')
        rollover.claim(funding)
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    if binding is not None:
        parent = os.open(out.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        durable_json(out / 'paid_claim.json', binding.receipt())


def validate_profile(profile):
    from contractedge.graph_repair.harness import rerun_standard
    if rerun_standard.enabled(profile):
        # The rerun standard replaces every December limit below. It covers
        # the funded single ordinary published-build route only.
        rerun_standard.validate(profile)
        if profile['pricing']['usage_kind'] != 'PROVIDER_REPORTED':
            raise ValueError('The rerun standard requires provider-reported usage')
        if 'fusion_pair' in profile:
            # Ordered serial rounds: the ordinary arm of a baseline round or the
            # research arm of a research round, on any registered route.
            marker = profile['fusion_pair']
            research = marker.get('arm') == 'RESEARCH'
            policy = post_edit_public_pair.policy_for(profile)
            if (set(marker) != {'arm', 'manifest', 'sha256', 'implementation_sha256'}
                    or marker['arm'] not in ('BASELINE', 'RESEARCH') or 'ordinary_batch' in profile
                    or ('research' in profile) != research or bool(profile.get('research_fusion')) != research
                    or any(not re.fullmatch('[a-f0-9]{64}', marker[k]) for k in ('sha256', 'implementation_sha256'))
                    or policy not in ((None, post_edit_public_pair.RESEARCH_OPT_IN) if research else (None,))):
                raise ValueError('The rerun standard covers only the arms of ordered baseline and research rounds')
        elif not profile.get('ordinary_batch') or not published_build(profile):
            raise ValueError('A standalone rerun slot requires the funded single published-build route')
        return
    if profile['model'] != MODEL:
        raise ValueError('The paid model profile differs from the admitted DeepSeek Flash settings')
    pricing = profile['pricing']
    if any(pricing.get(name) != rate for name, rate in RATES.items()):
        raise ValueError('The paid rate basis differs from the verified budget profile')
    limits = profile['budget']
    ceiling = Decimal(pricing['limit_cny'])
    diagnostic = profile.get('action_budget_diagnostic')
    max_calls = post_edit_public_pair.DEFAULT_CALLS
    if 'fusion_pair' in profile:
        max_calls = post_edit_public_pair.paired_call_limit(profile)
        marker = profile['fusion_pair']
        if (set(marker) != {'arm', 'manifest', 'sha256', 'implementation_sha256'}
                or marker['arm'] not in ('BASELINE', 'RESEARCH', *bridge_checks.ARMS)
                or any(not re.fullmatch('[a-f0-9]{64}', marker[k]) for k in ('sha256','implementation_sha256'))
                or diagnostic is not None or 'ordinary_batch' in profile
                or pricing['usage_kind'] != 'PROVIDER_REPORTED'
                or profile.get('request_capacity') != RESEARCH_CAPACITY
                or limits != {'calls':max_calls, 'tokens':1_600_000, 'wall_seconds':3600, 'finalization_seconds':180}
                or ceiling != Decimal('7.20')):
            raise ValueError(f'Fusion pair requires its exact independent {max_calls}-call profile')
    elif diagnostic is not None:
        forbidden = {'m1', 'initial_retrieval', 'supplied_source'}
        if diagnostic == ACTION_BUDGET_DIAGNOSTIC:
            forbidden.add('m2')
        if (diagnostic not in {ACTION_BUDGET_DIAGNOSTIC, PUBLISHED_BUILD_M2_PAIR} or not published_build(profile)
                or pricing['usage_kind'] != 'PROVIDER_REPORTED' or not profile.get('ordinary_batch')
                or not forbidden.isdisjoint(profile)
                or profile.get('request_capacity') != RESEARCH_CAPACITY
                or limits != {'calls':24, 'tokens':1_600_000, 'wall_seconds':3600, 'finalization_seconds':180}
                or ceiling != Decimal('7.20')):
            raise ValueError('The action budget diagnostic requires its exact ordinary 24-call profile')
    elif not 0 < ceiling <= Decimal('5.00'):
        raise ValueError('The paid run ceiling requires a positive bound at most CNY 5.00')
    if (limits['calls'] > max_calls or limits['tokens'] > 1_600_000 or limits['wall_seconds'] > 3600
            or limits['finalization_seconds'] < 120 or (limits['wall_seconds'] > 1800 and limits['finalization_seconds'] < 180)):
        raise ValueError('The paid profile exceeds the admitted calls or task time')
    if 'request_capacity' not in profile:
        raise ValueError('The paid profile requires exact request capacity admission')


def bind(args, profile, out, assets):
    if args.endpoint != OFFICIAL_ENDPOINT:
        raise ValueError('Paid Live requires the exact registered official DeepSeek endpoint')
    if not getattr(args, 'authorization', None) or not getattr(args, 'provider_config', None):
        raise ValueError('Paid Live requires explicit authorization and a local provider registration')
    authorization_path = args.authorization.resolve(strict=True)
    authorization = read(authorization_path)
    registration = args.provider_config.resolve(strict=True)
    registered = read(registration)
    registration_sha = file_sha(registration)
    if (registered.get('base_url'), registered.get('model'), registered.get('benchmark_dispatch_paused'),
            registered.get('automatic_retry')) != (OFFICIAL_ENDPOINT, MODEL['id'], False, False):
        raise ValueError('The local official provider registration is not active with retries disabled')
    schema = authorization.get('schema')
    supplied = schema == SUPPLIED_SCHEMA
    initial_retrieval = schema == INITIAL_RETRIEVAL_SCHEMA
    build = schema == PUBLISHED_BUILD_SCHEMA
    paired = schema == FUSION_PAIR_SCHEMA
    if ('fusion_pair' in profile) != paired:
        raise ValueError('Fusion pair requires its own independent authorization')
    fused = schema == FUSION_SCHEMA or (paired and 'research_fusion' in profile)
    if ('research_fusion' in profile) != fused:
        raise ValueError('Research fusion requires its own independent authorization')
    if published_build(profile) != build:
        raise ValueError('Published builds require their dedicated independent authorization')
    if authorization.get('action_budget_diagnostic') != profile.get('action_budget_diagnostic'):
        raise ValueError('The action budget diagnostic requires a matching independent authorization')
    if profile.get('action_budget_diagnostic') is not None:
        validate_profile(profile)
    independent = schema in {'contractedge.common_live_paid.independent.v1', SUPPLIED_SCHEMA,
                             INITIAL_RETRIEVAL_SCHEMA, PUBLISHED_BUILD_SCHEMA, FUSION_SCHEMA, FUSION_PAIR_SCHEMA}
    usage = schema == rollover.USAGE_SCHEMA
    preferred = schema == rollover.REPAIR_SCHEMA
    carried = schema in {rollover.SCHEMA, rollover.USAGE_SCHEMA, rollover.REPAIR_SCHEMA}
    if not independent and not carried and schema != 'contractedge.common_live_paid.v1':
        raise ValueError('Unknown paid funding authorization schema')
    expected = {'status': 'AUTHORIZED',
                'out': str(out), 'endpoint': OFFICIAL_ENDPOINT, 'provider_config_sha256': registration_sha,
                'profile_sha256': file_sha(args.profile), 'case_id': profile['case']['id'],
                'max_calls': profile['budget']['calls'], 'cap_micro_cny': int(Decimal(profile['pricing']['limit_cny'])*1_000_000)}
    if any(authorization.get(k) != v for k, v in expected.items()):
        raise ValueError('The single-run authorization does not match the actual dispatch settings')
    if independent:
        if authorization.get('funding_cap_micro_cny') != expected['cap_micro_cny']:
            raise ValueError('The separate funding authorization must exactly cover this run cap')
    elif not carried and (expected['max_calls'] > 8 or expected['cap_micro_cny'] > 1_000_000
          or profile['budget']['wall_seconds'] > 1800 or profile['budget']['tokens'] > 120_000):
        raise ValueError('The legacy cumulative authorization allows at most eight calls and CNY 1.00')
    if not authorization.get('run_id') or not authorization.get('source'):
        raise ValueError('The authorized run must have a distinct ID and permission source')
    if authorization['assets'] != assets:
        raise ValueError('The run assets differ from the authorized input paths')
    for name, digest in authorization['files'].items():
        path = Path(name)
        if not path.is_absolute() or file_sha(path) != digest:
            raise ValueError('A frozen file changed before Live dispatch: ' + path.name)
    if ('m2_usage_task' in profile) != usage:
        raise ValueError('Paid M2 usage requires the dedicated residual funding authorization')
    if ('supplied_source' in profile) != supplied:
        raise ValueError('Supplied source needs its own independent authorization')
    if (profile.get('initial_retrieval') is True) != (initial_retrieval or fused):
        raise ValueError('Initial retrieval needs its own independent authorization')
    if build and (authorization['run_id'] != out.name or read(args.profile) != profile
                  or any(authorization.get(k) != profile['case'][k] for k in ('dataset_main', 'dataset_release'))):
        raise ValueError('The published build authorization must bind the loaded profile, release and run ID')
    if build and profile.get('m2', {}).get('m2_retrieval'):
        parser = assets.get('m2_go_parser')
        if not parser or parser not in authorization['files']:
            raise ValueError('The published-build M2 pair requires a frozen parser binary')
    if supplied or initial_retrieval or build or fused or paired:
        first_request = authorization.get('initial_request', {})
        if (not re.fullmatch(r'[0-9a-f]{64}', authorization.get('initial_request_sha256') or '')
                or first_request.get('sha256') != authorization['initial_request_sha256']
                or authorization['files'].get(first_request.get('path')) != first_request['sha256']):
            raise ValueError('The run lacks its frozen first request')
    if supplied and (expected['max_calls'] != 8
                     or profile['request_capacity'] != RESEARCH_CAPACITY
                     or expected['cap_micro_cny'] > 2_400_000
                     or authorization['files'].get(assets['supplied_source']) != profile['supplied_source']['sha256']):
        raise ValueError('The supplied-source run lacks its frozen packet, first request or limits')
    if (initial_retrieval or (fused and not paired)) and (expected['max_calls'] > 12 or profile['request_capacity'] != RESEARCH_CAPACITY
                              or expected['cap_micro_cny'] > 3_600_000):
        raise ValueError('Initial retrieval exceeds the registered research limits')
    if (profile.get('m2_prefer') is True and not (supplied or initial_retrieval or fused)) != preferred:
        raise ValueError('Paid M2 repair guidance requires a dedicated closed-parent allocation')
    funding = (rollover.validate_repair(authorization, expected, profile) if preferred
               else rollover.validate_usage(authorization, expected, profile) if usage
               else rollover.validate(authorization, expected, profile) if carried else None)
    if profile.get('m2') is not None and not (carried or supplied or initial_retrieval or build or fused):
        raise ValueError('Paid M2 requires the frozen rollover pair')
    if paired:
        validate_profile(profile)
        pair = profile['fusion_pair']
        if (authorization['run_id'] != out.name
                or authorization.get('dataset_main') != profile['case']['dataset_main']
                or authorization.get('arm') != pair['arm']
                or ('shared_public' in profile
                    and authorization.get('dataset_release') != profile['case']['dataset_release'])
                or authorization['files'].get(assets['fusion_pair']) != pair['sha256']
                or authorization['files'].get(str(args.profile.resolve())) != expected['profile_sha256']):
            raise ValueError('Fusion pair authorization lacks the frozen arm and resource manifest')
        if post_edit_public_pair.policy_for(profile) is not None:
            post_edit_public_pair.verify_paid_freeze(profile, args.profile, out,
                                               Path(assets['fusion_pair']).with_name('freeze.json'), authorization)
        elif pair['arm'] in bridge_checks.ARMS:
            bridge_checks.verify_paid_freeze(profile, args.profile, out,
                                            Path(assets['fusion_pair']).with_name('freeze.json'), authorization)
    if fused:
        fusion = profile['research_fusion']
        if (authorization['run_id'] != out.name
                or authorization.get('dataset_main') != profile['case']['dataset_main']
                or authorization['files'].get(assets['m1_packet']) != profile['research']['m1']['sha256']
                or authorization['files'].get(assets['research_resources']) != fusion['resources']['sha256']
                or assets['m2_go_parser'] not in authorization['files']):
            raise ValueError('Research fusion authorization lacks the exact stage, parser or resource assets')
    if not authorization['files']:
        raise ValueError('The paid run requires frozen implementation and input receipts')
    totals = {'known': 0, 'unknown': 0}
    latest = 0
    for name, digest in authorization['prior_ledgers'].items():
        path = Path(name)
        if not path.is_absolute() or file_sha(path) != digest:
            raise ValueError('A previously adjudicated money ledger changed')
        latest = max(latest,path.stat().st_mtime_ns)
        for call in read(path)['calls']:
            if call['status']=='SETTLED':
                totals['known'] += call['charged_micro_cny']
            else:
                totals['unknown'] += call['reserved_micro_cny']
    if not latest:
        raise ValueError('Paid Live requires a reconciled prior spending ledger')
    independent_history = authorization.get('separate_prior_ledgers', {})
    if set(independent_history) & set(authorization['prior_ledgers']):
        raise ValueError('Historical funding ledgers must be disjoint')
    for name, digest in independent_history.items():
        path = Path(name)
        if not path.is_absolute() or file_sha(path) != digest:
            raise ValueError('A previously funded independent ledger changed')
        latest = max(latest, path.stat().st_mtime_ns)
    ledger_root = Path(authorization['ledger_root'])
    for pattern in authorization['ledger_patterns']:
        for path in ledger_root.glob(pattern):
            if path.stat().st_mtime_ns > latest and str(path) not in authorization['prior_ledgers'] and str(path) not in independent_history:
                if path.parent == out or (funding and funding.get('arm') == 'on'
                                          and str(path.parent) == funding['off_out']):
                    continue
                if pattern.endswith('/money.json') and not 'paid' in pattern:
                    identity = path.parent/'identity.json'
                    if identity.is_file() and read(identity).get('usage_kind')=='SYNTHETIC_LOCAL':
                        continue
                raise ValueError('A newer unbound spending ledger exists')
    available = authorization['independent_cap_micro_cny'] - totals['known'] - totals['unknown']
    if (authorization['independent_cap_micro_cny'] != 3_000_000 or
            totals != authorization['historical_totals'] or available < 0
            or (not (independent or carried) and expected['cap_micro_cny'] > available)):
        raise ValueError('Reconciled spending does not authorize the registered run cap')
    key_file = Path(registered['api_key_file'])
    if not key_file.is_absolute() or key_file.resolve(strict=True) != key_file:
        raise ValueError('The registered key path is not canonical')
    return PaidBinding(registration, registration_sha, key_file, file_sha(authorization_path),
        expected['cap_micro_cny'], totals['known'], totals['unknown'], available, authorization['run_id'],
        'PARENT_M2_PREFERRED_REPAIR' if preferred else 'PARENT_RESIDUAL_M2_USAGE' if usage else 'PARENT_ROLLOVER' if carried
        else 'INDEPENDENT_SUPPLIED_SOURCE' if supplied else 'INDEPENDENT_INITIAL_RETRIEVAL' if initial_retrieval
        else 'INDEPENDENT_RESEARCH_FUSION_PAIR' if paired else 'INDEPENDENT_RESEARCH_FUSION' if fused else 'INDEPENDENT_PUBLISHED_BUILD' if build else 'INDEPENDENT_RUN' if independent else 'LEGACY_CUMULATIVE',
        authorization.get('initial_request_sha256'), funding)
