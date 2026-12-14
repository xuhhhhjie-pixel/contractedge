"""A launcher timeout consumes the score even if it produces no raw verdict."""
from copy import deepcopy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
import technical_stop_continuation as protocol


def trial():
    stamp = 10**9
    digest = 'sha256:' + 'a'*64
    image = 'example@' + digest
    def event(key, action, t):
        return dict(Action=action, Type='container', id=key*64, timeNano=stamp*t,
                    exitCode=('0' if key=='b' else '1') if action=='die' else None,
                    name='test-'+key, image=image)
    events = [event('b', k, i) for i,k in enumerate(('create','attach','start','die','destroy'),10)]
    events += [event('c', k, i) for (i,k) in zip((22,23,24,921,923,924),
               ('create','attach','start','kill','die','destroy'),strict=True)]
    return dict(events=events, images={digest:digest}, started=20*stamp, ended=920*stamp,
                active=set(), invoked=1, status='NOT_SCORED', reason='SCORER_TIMEOUT',
                launcher_exit=124, scorer_exit=None)


def test_consumed_attempt_never_becomes_a_verdict():
    assert protocol.deadline_outcome(**trial()) == 'UNKNOWN'


@pytest.mark.parametrize('change', [
    dict(images={}), dict(started=21*10**9), dict(ended=922*10**9),
    dict(active={'c'*64}), dict(active={'b'*64}), dict(invoked=0), dict(invoked=True),
    dict(invoked=2), dict(status='PASS'), dict(status='BUILD_FAIL'), dict(reason='INVALID_SCORE_RESULT'),
    dict(launcher_exit=1), dict(scorer_exit=124),
])
def test_reject_wrong_result_invocation_or_liveness(change):
    with pytest.raises(ValueError):
        protocol.deadline_outcome(**{**trial(), **change})


def test_only_one_known_and_closed_runtime_after_probe():
    sample = trial()
    events = sample.pop('events')
    for i in range(len(events)):
        with pytest.raises(ValueError):
            protocol.deadline_outcome(events=events[:i]+events[i+1:], **sample)
    for field, value in [('name','another'), ('id','e'*64), ('image','other'), ('Type','volume'),
                         ('timeNano',0), ('Action','pause'), ('exitCode','0')]:
        edited = deepcopy(events)
        edited[-1][field] = value
        with pytest.raises(ValueError):
            protocol.deadline_outcome(events=edited, **sample)


def test_witness_requires_distinct_policy_and_runtime_evidence(tmp_path):
    from contractedge.dataset.benchmark import file_sha
    sel = tmp_path/'SELECTION.json'
    sel.write_text('{}')
    old = tmp_path/'ROUND.json'
    old.write_text(json.dumps(dict(mode='baseline', selection_sha256=file_sha(sel))))
    config = dict(policy=protocol.DEADLINE_POLICY, original_root=str(tmp_path), original_unit=1,
                  original_round_sha256=file_sha(old), stopped_slot='C.BASELINE', stop_path='x',
                  stop_sha256='a'*64, events_path='y')
    assert protocol.old_context(config)[0]==tmp_path
    for policy in [protocol.BUILD_POLICY, protocol.POLICY, protocol.RESOURCE_POLICY, protocol.TIMEOUT_POLICY]:
        with pytest.raises(ValueError):
            protocol.old_context(dict(config, policy=policy))
    del config['events_path']
    with pytest.raises(ValueError):
        protocol.old_context(config)


def test_raw_verdict_or_partial_files_always_block(tmp_path):
    out = tmp_path/'independent-score'
    out.mkdir()
    protocol.empty_deadline_output(out)
    for name in ('score.json','work'):
        (out/name).write_bytes(b'')
        with pytest.raises(ValueError):
            protocol.empty_deadline_output(out)
        (out/name).unlink()
    alias = tmp_path/'alias'
    alias.symlink_to(out)
    with pytest.raises(ValueError):
        protocol.empty_deadline_output(alias)
