"""Verify or materialize the research150-v3 panel. Same cases, order, seeds and budgets as v1 and v2.

v3 changes what every run sees rather than what a registered case checks: the published inputs
and lexical source matches in the first request, a wider observation page, measured progress
notes and one review before the first submission. The registered public checks are those of v2. It never prepares a run.
"""
from functools import partial
from pathlib import Path

import research150 as v1
import research150_v2 as v2
from contractedge.execution import field_observation
from contractedge.graph_repair.harness import investigation

VERSION = 'research150-v3'
MASTER = Path(__file__).resolve().parents[2] / 'docs/research/RESEARCH_150.v3.json'
SETTINGS = {**v2.SETTINGS, investigation.FIELD: investigation.REVIEWED}


def public_options():
    """The v2 registrations. A stopped field program also returns its candidate error."""
    options = v2.public_options()
    for row in options.values():
        if field_observation.OPTION in row:
            row[field_observation.OPTION] = field_observation.STOPPED
    return options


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
