"""Independent scratch rejections and synthetic ordered-round receipts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from contractedge.execution import frozen_scratch
from contractedge.execution.process_receipt import process_identity
from contractedge.graph_repair.harness import ordinary_batch
from live import DATASET, SYSTEM, source_id
import round_guard
from run_pair import digest, score_sealed_slot, write_exact
from tests.fixtures.score_handoff_fixture import LABELS, SOURCE_TEXT, start, supervise


def test_explicit_scratch_replaces_cached_choice_and_flows_to_child(tmp_path, monkeypatch):
    root = tmp_path/'scratch'
    root.mkdir(mode=0o700)
    old_default = tempfile.gettempdir()
    monkeypatch.setattr(tempfile, 'tempdir', old_default)
    for name in frozen_scratch.VARIABLES:
        monkeypatch.setenv(name, "")
    frozen_scratch.bind(root)
    assert Path(tempfile.gettempdir()) == root
    result = subprocess.check_output([sys.executable, '-c', 'import tempfile; print(tempfile.gettempdir())'],
                                     text=True)
    assert result.strip() == str(root)
    with pytest.raises(ValueError, match='conflicts'):
        frozen_scratch.environment(root, {'TMPDIR': str(tmp_path)})


@pytest.mark.parametrize('problem', ['symlink', 'public', 'outside', 'file'])
def test_scratch_refuses_unsafe_paths(tmp_path, problem):
    root = tmp_path/'scratch'
    root.mkdir(mode=0o700)
    if problem == 'symlink':
        alias = tmp_path/'alias'
        alias.symlink_to(root)
        root = alias
    if problem == 'public':
        root.chmod(0o777)
    if problem == 'outside':
        root = root/'..'
    if problem == 'file':
        root = root/'not-a-directory'
        root.touch()
    with pytest.raises(ValueError, match='Frozen scratch'):
        frozen_scratch.validate(root)


def test_unit_claim_is_exclusive_under_competition(tmp_path):
    receipt = tmp_path/round_guard.CLAIM
    owner = process_identity(os.getpid())
    def claim():
        try:
            round_guard.exclusive_claim(receipt, write_exact, 'unit', 'round', 'lock')
        except FileExistsError:
            return False
        return True
    with ThreadPoolExecutor(max_workers=5) as workers:
        assert sum(workers.map(lambda _: claim(), range(5))) == 1
    assert ordinary_batch.read(receipt)['owner'] == owner


@contextmanager
def altered(path, transform):
    raw = path.read_bytes()
    try:
        value = json.loads(raw)
        transform(value)
        path.write_text(json.dumps(value))
        yield
    finally:
        path.write_bytes(raw)


@pytest.mark.skipif(os.getenv('CE_TEST_SCORE_HANDOFF') != '1', reason='explicit synthetic rootless handoff')
@pytest.mark.parametrize("mode, expected", [("pass","PASS"), ("semantic-fail","SEMANTIC_FAIL")])
def test_real_synthetic_predecessor_pass_and_semantic_fail_unlock_only_own_unit(tmp_path, mode, expected):
    first_batch, previous, _ = start(tmp_path/'unit-01', mode)
    next_batch, next_freeze, _ = start(tmp_path/'unit-02', 'pass')
    old_plan = ordinary_batch.read(previous)
    plan = ordinary_batch.read(next_freeze)
    plan['round_unit'] = {'root': str(tmp_path), 'number': 2}
    next_freeze.write_text(json.dumps(plan))
    indexes = []
    manifest = ordinary_batch.read(Path(plan['resources']))
    floor = ordinary_batch.peak(ordinary_batch.serial_plan([row['phases'] for row in manifest['cases']]))
    for number, freeze in enumerate((previous,next_freeze), 1):
        record = ordinary_batch.read(freeze)
        indexes.append({'number':number,'freeze_sha256':digest(freeze),'slots':round_guard.slot_identities(record),
                        'required_suffix_by_slot':dict.fromkeys(LABELS, floor)})
    selection = tmp_path/'SELECTION.json'
    selection.write_text('{}')
    index = tmp_path/round_guard.INDEX
    index.write_text(json.dumps({'schema':round_guard.SCHEMA,'selection_sha256':digest(selection),
        'system_commit':subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True).strip(),
        'dataset':DATASET,'implementation_sha256':source_id(),'units':indexes}))
    round_sha=digest(index)
    first_batch=previous.parent

    def next_gate():
        return round_guard.verify(plan,next_batch,digest(next_freeze),round_sha,qualification=True)
    with pytest.raises(ValueError,match='predecessor'):
        next_gate()
    round_guard.exclusive_claim(first_batch.parent/round_guard.CLAIM, write_exact,digest(previous),
                                round_sha,'synthetic-lock')
    with pytest.raises(ValueError,match='predecessor'):
        next_gate()

    log=first_batch.parent/'round-score'
    log.mkdir()
    for label in LABELS:
        assert supervise(first_batch,mode,label)==0
        result=score_sealed_slot(first_batch,log,digest(previous),label,SOURCE_TEXT,qualification=True)
        assert result['score']['status']==expected
    assert next_gate()['schema']==round_guard.SCHEMA

    a0=old_plan['slots'][LABELS[0]]['slot']
    live=Path(a0['live_out']); score=Path(a0['score_out'])
    mutations = [
        (live/'delivery.json', lambda x: x.update(replay_tree='foreign-tree')),
        (live/'writer_closure.json',lambda x: x.update(remaining=['writer'])),
        (live/'money.json',lambda x: x.update(calls=[{'status':'UNKNOWN'}])),
        (live/'generation_closed.json',lambda x:x.update(run_status='ToolStop')),
        (score/'RESULT.json',lambda x:x.update(patch_sha256='foreign-patch')),
        (score/'CLAIM.json',lambda x:x.update(approval_sha256='foreign-score')),
        (first_batch.parent/round_guard.CLAIM,lambda x:x.update(round_sha256='foreign-round')),
        (previous, lambda x:x.update(order=list(reversed(x['order'])))),
    ]
    for target, transform in mutations:
        with altered(target,transform), pytest.raises(ValueError,match='predecessor'):
            next_gate()
    with pytest.raises(ValueError,match='qualification'):
        round_guard.verify(plan,next_batch,digest(next_freeze),round_sha)
    assert next_gate()['schema']==round_guard.SCHEMA


def test_baseline_series_requires_completed_receipts_and_disjoint_rounds(tmp_path, monkeypatch):
    plan_digest = '1' * 64
    mode = ordinary_batch.BASELINE_MODE
    common = dict(schema=round_guard.SCHEMA, system_commit='system', dataset='dataset',
                  implementation_sha256='implementation', limits={'scores':50}, mode=mode)

    def freeze_batch(ordinal, predecessors):
        root = tmp_path / f'batch-{ordinal}'
        root.mkdir()
        units = []
        for number in range(1, 26):
            slots = []
            for offset in range(2):
                name = f'case-{ordinal}-{number}-{offset}'
                slots.append({'case':name,'arm':'BASELINE', 'live_id':name+'-live','score_id':name+'-score'})
            units.append({'number':number,'freeze_sha256':f'freeze-{ordinal}-{number}','slots':slots})
        series = {'plan_sha256':plan_digest, 'batch':ordinal,'predecessors':predecessors[:]}
        selection = {round_guard.BASELINE_SERIES:series,
                     'units':[{'case_order':[slot['case'] for slot in u['slots']]} for u in units]}
        selected = root / 'SELECTION.json'
        selected.write_text(json.dumps(selection))
        index = dict(common, units=units, selection_sha256=digest(selected))
        path = root / 'ROUND.json'
        path.write_text(json.dumps(index))
        return root, index, round_guard.baseline_series(selection, mode), {
            'root':str(root), 'round_sha256':digest(path)}

    def close(root, index, ref):
        for unit in index['units']:
            parent = round_guard.unit_batch(root, unit['number']).parent
            (parent / 'logs').mkdir(parents=True)
            (parent / round_guard.CLAIM).write_text(json.dumps(
                {'round_sha256':ref['round_sha256'], 'freeze_sha256':unit['freeze_sha256']}))
            (parent / 'logs/BATCH_TERMINAL.json').write_text(json.dumps({'state':'COMPLETED'}))

    first, one, _, a = freeze_batch(1, [])
    second, two, series_two, b = freeze_batch(2, [a])
    third, three, series_three, _ = freeze_batch(3, [a, b])
    calls = []
    monkeypatch.setattr(round_guard,'check_completed',
                        lambda path, unit, qualification, round_digest: calls.append((path, qualification)))
    with pytest.raises(ValueError, match='predecessor 1'):
        round_guard.require_baseline_predecessors(second, two, series_two, qualification=True)
    close(first, one, a)
    round_guard.require_baseline_predecessors(second, two, series_two, qualification=True)
    assert len(calls) == 25 and all(scope for _, scope in calls)
    with pytest.raises(ValueError, match='predecessor 2'):
        round_guard.require_baseline_predecessors(third, three, series_three, qualification=True)
    close(second, two, b)
    round_guard.require_baseline_predecessors(third, three, series_three, qualification=True)
    stop = round_guard.unit_batch(second, 25).parent/'logs/BATCH_TERMINAL.json'
    with altered(stop, lambda row: row.update(state='STOPPED')):
        with pytest.raises(ValueError, match='supervisor did not complete'):
            round_guard.require_baseline_predecessors(third, three, series_three, qualification=True)
    three['units'][0]['slots'][0]['case'] = one['units'][0]['slots'][0]['case']
    with pytest.raises(ValueError, match='Duplicate case'):
        round_guard.require_baseline_predecessors(third, three, series_three, qualification=True)
