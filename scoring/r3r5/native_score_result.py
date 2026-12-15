"""Fixed, fail-closed reading of a native ``contractedge.case_score.v2`` result.

Most score routes write ``status`` plus ``reason_code`` plus ``adapter_sha256`` (the pair contract the
launcher, ``ordinary_batch``, ``run_pair`` and ``round_guard`` consume). A case whose lock declares
``result_contract = contractedge.case_score.v2`` is scored by a frozen runner that writes a different
record (``status``, ``native_outcome``, ``protocol_binding``). This module is the only place that
turns that record into the pair contract. It is used only when the lock declares the contract; every
other route never reaches it.

Nothing here is read from the result for identity: the adapter digest comes from the lock/freeze and
is compared with the one the result claims, and the reason code comes from the fixed table below.
"""
import re

CONTRACT = 'contractedge.case_score.v2'
SUPPORTED_CONTRACTS = frozenset({CONTRACT})

# native status -> (accepted native_outcome values, launcher reason, scorer exit code)
# The exit codes are the ones case_runner.run_case_runner returns for that status.
STATUS_TABLE = {
    'PASS': (frozenset({'PASS'}), 'ALL_EXPECTED_CELLS_MATCH', 0),
    'SEMANTIC_FAIL': (frozenset({'SEMANTIC_FAIL'}), 'REQUIRED_BEHAVIOR_FAILED', 1),
    'INVALID_PATCH': (frozenset({'INVALID_PATCH'}), 'NATIVE_INVALID_PATCH', 1),
    'BUILD_FAIL': (frozenset({'BUILD_FAIL'}), 'NATIVE_BUILD_FAIL', 1),
    'BUDGET_EXCEEDED': (frozenset({'BUILD_FAIL', 'OBSERVER_FAIL'}), 'NATIVE_BUDGET_EXCEEDED', 1),
    'INVALID_OBSERVATION': (frozenset({'OBSERVER_FAIL'}), 'NATIVE_INVALID_OBSERVATION', 2),
    'INFRA_ERROR': (frozenset({'EXECUTION_ERROR', 'BUILD_FAIL', 'OBSERVER_FAIL'}), 'NATIVE_INFRA_ERROR', 2),
}
_DIGEST = re.compile(r'[0-9a-f]{64}')


def _require(condition, message):
    if not condition:
        raise ValueError(f'Native score result rejected: {message}')


def interpret(raw, *, contract, case_id, patch_sha256, adapter_sha256):
    """Return ``{status, reason_code, adapter_sha256, exit_code}`` or raise ``ValueError``."""
    _require(contract in SUPPORTED_CONTRACTS, 'unsupported result contract')
    _require(isinstance(raw, dict), 'result is not an object')
    _require(isinstance(adapter_sha256, str) and _DIGEST.fullmatch(adapter_sha256) is not None,
             'the bound adapter digest is not a sha256')
    _require(raw.get('schema_version') == CONTRACT, 'wrong result schema')
    _require(raw.get('case_id') == case_id, 'result belongs to another case')
    _require(raw.get('patch_sha256') == patch_sha256 and raw.get('submitted_patch_sha256') == patch_sha256,
             'result is not bound to this patch')
    status, outcome = raw.get('status'), raw.get('native_outcome')
    _require(isinstance(status, str) and status in STATUS_TABLE, 'unknown status')
    outcomes, reason, exit_code = STATUS_TABLE[status]
    _require(isinstance(outcome, str) and outcome in outcomes, 'native outcome does not fit the status')
    binding = raw.get('protocol_binding')
    _require(isinstance(binding, dict) and binding.get('adapter_sha256') == adapter_sha256,
             'result adapter differs from the bound adapter')
    _require((raw.get('passed') is True) == (status == 'PASS'), 'pass flag disagrees with the status')
    for key, fixed in (('reason_code', reason), ('adapter_sha256', adapter_sha256)):
        _require(key not in raw or raw[key] == fixed, f'result carries a conflicting {key}')
    return {'status': status, 'reason_code': reason, 'adapter_sha256': adapter_sha256, 'exit_code': exit_code}
