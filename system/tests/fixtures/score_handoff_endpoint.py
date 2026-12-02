"""Deterministic final scoring endpoint for the explicitly non-production fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture-mode', required=True)
    parser.add_argument('--adapter', type=Path, required=True)
    parser.add_argument('--case', required=True)
    parser.add_argument('--patch', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.case != 'CE-LOCAL-SCORE-FIXTURE':
        raise ValueError('Synthetic endpoint cannot score a benchmark case')
    args.output.mkdir()
    with (args.output / 'TEST_SCORER_ENTERED.json').open('x') as stream:
        json.dump({'qualification_only': True, 'mode': args.fixture_mode}, stream)
    if args.fixture_mode == 'interrupt-after':
        time.sleep(1)
    if args.fixture_mode == 'failed-process':
        return 5
    if args.fixture_mode == 'missing-result':
        return 0
    negative = args.fixture_mode == 'semantic-fail'
    with (args.output / 'score.json').open('x') as stream:
        json.dump({
            'status': 'SEMANTIC_FAIL' if negative else 'PASS',
            'reason_code': 'REQUIRED_BEHAVIOR_FAILED' if negative else 'ALL_EXPECTED_CELLS_MATCH',
            'case_id': args.case if args.fixture_mode != 'wrong-result' else 'CE-WRONG-FIXTURE',
            'patch_sha256': sha256(args.patch.read_bytes()).hexdigest(),
            'adapter_sha256': sha256(args.adapter.read_bytes()).hexdigest(),
        }, stream)
    return 1 if negative or args.fixture_mode == 'wrong-exit' else 0


if __name__ == '__main__':
    raise SystemExit(main())
