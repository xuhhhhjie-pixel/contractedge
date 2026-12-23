"""Verify or materialize the research150-v3.1 panel. Same cases, order, seeds, budgets and method as v3.

v3 compared a token limit with a byte count, so a small context limit shortened observations and
refused automatic checks long before it was reached. v3.1 counts the tokens the provider reported
for the request that is really sent. Nothing else changes. It never prepares a run.
"""
from functools import partial
from pathlib import Path

import research150 as v1
import research150_v3 as v3
from contractedge.graph_repair.harness import investigation

VERSION = 'research150-v3.1'
MASTER = Path(__file__).resolve().parents[2] / 'docs/research/RESEARCH_150.v3.1.json'
SETTINGS = {**v3.SETTINGS, investigation.FIELD: investigation.MEASURED}
public_options = v3.public_options

PANEL = v1.Panel(VERSION, MASTER, SETTINGS, public_options)
validate = partial(v1.validate, panel=PANEL)
load = partial(v1.load, panel=PANEL)
from_batches = partial(v1.from_batches, panel=PANEL)
files = partial(v1.files, panel=PANEL)
check = partial(v1.check, panel=PANEL)
write = partial(v1.write, panel=PANEL)
main = partial(v1.main, panel=PANEL)


if __name__ == '__main__':
    main()
