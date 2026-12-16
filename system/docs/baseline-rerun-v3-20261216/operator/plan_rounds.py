"""Split the ready cases into small independent baseline rounds (no model calls).

Order: every track is spread evenly over the whole sequence (case i of a track
with n cases gets key (i + 0.5) / n; ties broken by track then case id), so a
stop after any round leaves a roughly track-balanced prefix. Consecutive cases
form two-case units; consecutive units form rounds of ROUND_CASES cases.
planning_seed_only is the global unit number, so seeds never repeat across rounds.

Usage: plan_rounds.py READY_LIST OUT_DIR [ROUND_CASES]
Writes OUT_DIR/ROUNDS.json and OUT_DIR/round-NN.selection.json.
"""
import hashlib
import json
import sys
from pathlib import Path

from benchmark_index import case_index
from contractedge.graph_repair.harness import rerun_standard

ready_path, out = Path(sys.argv[1]), Path(sys.argv[2])
size = int(sys.argv[3]) if len(sys.argv) > 3 else 16
if size % 2:
    raise SystemExit('Round size must be even (two-case units)')
ready = [line.strip() for line in ready_path.read_text().splitlines() if line.strip()]
if len(ready) != len(set(ready)):
    raise SystemExit('Duplicate case in ready list')
index = case_index()
tracks = {}
for cid in sorted(ready):
    tracks.setdefault(index[cid]['track'], []).append(cid)
keyed = [((i + 0.5) / len(cases), track, cid)
         for track, cases in tracks.items() for i, cid in enumerate(cases)]
order = [cid for *_, cid in sorted(keyed)]

out.mkdir(mode=0o700, exist_ok=False)
rounds, unit_no = [], 0
for r, start in enumerate(range(0, len(order), size), 1):
    cases = order[start:start + size]
    units = []
    for u, pos in enumerate(range(0, len(cases), 2), 1):
        unit_no += 1
        pair = cases[pos:pos + 2]
        units.append({'planning_unit': u, 'planning_seed_only': unit_no, 'case_order': pair,
                      'arm_order': [{'case': c, 'arm': 'BASELINE'} for c in pair]})
    selection = {'mode': 'baseline', rerun_standard.FIELD: rerun_standard.VERSION, 'units': units}
    path = out / f'round-{r:02d}.selection.json'
    body = (json.dumps(selection, indent=1) + '\n').encode()
    path.write_bytes(body)
    path.chmod(0o600)
    count = {}
    for c in cases:
        count[index[c]['track']] = count.get(index[c]['track'], 0) + 1
    rounds.append({'round': r, 'selection': path.name, 'selection_sha256': hashlib.sha256(body).hexdigest(),
                   'cases': cases, 'tracks': dict(sorted(count.items()))})

plan = {'schema': 'contractedge.baseline_rerun_round_plan.v1', 'standard': rerun_standard.VERSION,
        'ready_list_sha256': hashlib.sha256(ready_path.read_bytes()).hexdigest(),
        'case_count': len(order), 'round_cases': size,
        'ordering': 'track-spread key (i+0.5)/n, ties by track then case id; two-case units; seed = global unit number',
        'rounds': rounds}
(out / 'ROUNDS.json').write_text(json.dumps(plan, indent=1) + '\n')
for item in rounds:
    print(item['round'], len(item['cases']), item['tracks'])
