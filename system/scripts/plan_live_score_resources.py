"""Plan starting free space for Live and optional scoring on measured devices.

Each input maps a filesystem device to free bytes/inodes or retained bytes/inodes.
Existing immutable assets are already excluded from the sampled free capacity.
The score floor is free capacity required *after* sealing, before score staging.
"""
import argparse
import json
from pathlib import Path

# Preserve standalone execution and the public plan() import for old callers.
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from contractedge.graph_repair.harness.live_score_resources import plan


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('phase_inputs', type=Path)
    args = cli.parse_args()
    print(json.dumps(plan(**json.loads(args.phase_inputs.read_bytes())), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
