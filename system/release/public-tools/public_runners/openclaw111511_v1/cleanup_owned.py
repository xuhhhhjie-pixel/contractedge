"""Recover an interrupted run by removing only its exact labelled Docker CID."""
import argparse
import json
from pathlib import Path
import re
import run_openclaw_public as r

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--output', required=True, type=Path)
a = p.parse_args()
out = a.output.resolve(strict=True)
state = json.loads((out / 'ownership.json').read_text())
if state.get('case_id') != r.CASE or state.get('cidfile') != 'owned.cid' or not re.fullmatch('[0-9a-f]{32}', state.get('token', '')):
    raise ValueError('Invalid ownership record')
report = r.cleanup(out, state['token'])
r.put(out / 'recovery-cleanup.json', report)
print(json.dumps(report))
