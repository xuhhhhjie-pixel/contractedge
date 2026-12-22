"""Verify or materialize the research150-v2 panel. Same cases, order and seeds as v1.

v2 changes only what happens after a recorded problem: exact repeated investigation,
a later edit that left the first automatic check stale, or a registered field check
that the model's own change/preserve label would have disabled. It never prepares a run.
"""
from functools import partial
from pathlib import Path

import benchmark_index as public
import research150 as v1
import research_selection as selection
from contractedge.execution import field_observation
from contractedge.graph_repair.harness import investigation, public_feedback
from contractedge.graph_repair.harness import post_edit_public_pair as post

VERSION = 'research150-v2'
MASTER = Path(__file__).resolve().parents[2] / 'docs/research/RESEARCH_150.v2.json'
SETTINGS = {**v1.SETTINGS, investigation.FIELD: investigation.FOLDED}


def public_options():
    """Start from the v1 route rules. Extend registered checks only, never by outcome."""
    options = {cid: dict(row) for cid, row in v1.public_options().items()}
    rules = set(public_feedback.rules(public_feedback.FOCUSED))
    observers = set(field_observation.cited())
    for cid, row in options.items():
        if row.get(post.OPTION) == post.HELM_INPUT_POLICY:
            row[post.OPTION] = post.HELM_REPEAT_POLICY
        elif cid in rules:
            if post.LOCATOR_FIELD not in row:
                raise ValueError('A registered public matrix needs its published bridge')
            row[post.OPTION] = post.MATRIX_REPEAT_POLICY
        elif cid in observers:
            if row or public.case_index()[cid]['route'].startswith('generic:bridge'):
                raise ValueError('A field observer needs an otherwise unmodified build route')
            row[field_observation.OPTION] = field_observation.CITED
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
