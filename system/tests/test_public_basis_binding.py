"""Tests for the optional mechanically verified public-evidence range binding."""
from copy import deepcopy
import json

import pytest

from contractedge.experiments import m1
from contractedge.graph_repair.harness import public_basis_binding as binding


def citation(quote, start, end=None, document='task'):
    return {'document': document, 'start_line': start, 'end_line': end or start, 'quote': quote}


def row(*sources, **overrides):
    return {'requirement': 'Public stated behavior', 'type': 'change', 'evidence_status': 'clear',
            'conditions': 'The registered public condition', 'relation': 'The stated outcome',
            'sources': list(sources), **overrides}


FIRST = 'When the fixture is armed,\nthe item remains present.'
SECOND = 'Use the replacement only when the replacement owns the item.'
TASK = (f'Public description — scope.\n{FIRST} Observed detail.\n\n{SECOND} '
        'When it does not own the item, this example does not apply.\n'
        'No expectation was recorded. No expectation was recorded.\n'
        'No expectation was recorded.\n')


@pytest.fixture
def bound(tmp_path):
    docs = [{'id': 'task', 'path': 'task.md', 'first_line': 1,
             'source_kind': 'public_requirement', 'text': TASK},
            {'id': 'snippet', 'path': 'src.go', 'first_line': 2, 'source_kind': 'broken_source', 'text': FIRST}]
    payload = json.dumps({'documents': docs}).encode()
    (tmp_path / 'packet.json').write_bytes(payload)
    check_sha = 'a' * 64
    broken = 'b' * 64
    check = {'id': 'check', 'binding': {'requirement_sha256': m1.sha(TASK.encode())}, 'checks': [{}, {}]}

    def range_for(key, text, start, end, assertion):
        start_byte = len(TASK[:TASK.index(text)].encode())
        raw = text.encode()
        return {'id': key, 'quote': text, 'start_line': start, 'end_line': end,
                'start_byte': start_byte, 'end_byte': start_byte + len(raw), 'sha256': m1.sha(raw),
                'assertion_indices': [assertion]}

    contract = {'schema': binding.POLICY, 'packet_sha256': m1.sha(payload),
                'broken_tree_sha256': broken, 'check_id': check['id'], 'check_sha256': check_sha,
                'registration_binding': check['binding'],
                'document': {k: v for k, v in docs[0].items() if k != 'text'},
                'required_ranges': [range_for('first', FIRST, 2, 3, 0), range_for('second', SECOND, 5, 5, 1)]}
    contract['document']['sha256'] = check['binding']['requirement_sha256']

    def use(rows, *, mutate=None, update_contract=None, wrong_ref=False, **overrides):
        raw = json.dumps({'requirements': rows, 'unresolved_questions': []})
        mechanical, handoff = m1.process(payload, m1.sha(payload), raw, 'stop', verified_coordinates=True)
        original = deepcopy((mechanical, handoff))
        if mutate is not None:
            mutate(mechanical, handoff)
        actual_contract = deepcopy(contract)
        if update_contract is not None:
            update_contract(actual_contract)
        contract_path = tmp_path / 'binding.json'
        contract_path.write_text(json.dumps(actual_contract))
        ref = {'file': contract_path.name, 'sha256': 'e' * 64 if wrong_ref else m1.sha(contract_path.read_bytes())}
        args = {'base': tmp_path, 'ref': ref, 'm1_ref': {'file': 'packet.json', 'sha256': m1.sha(payload)},
                'check': check, 'check_sha256': check_sha, 'broken': broken,
                'handoff': handoff, 'mechanical': mechanical}
        result = binding.bind(**(args | overrides))
        if mutate is None:
            assert (mechanical, handoff) == original
        return result

    return use


@pytest.mark.parametrize(('first', 'expected'), [
    (citation(FIRST, 2, 3), 'EXACT_RANGE'),
    (citation('Public description — scope.\n' + FIRST + ' Observed detail.', 1, 3), 'CONTAINS_COMPLETE_RANGE'),
    (citation(FIRST + ' Observed detail.', 1, 2), 'CONTAINS_COMPLETE_RANGE'),
])
def test_exact_superset_and_uniquely_recovered_coordinates(bound, first, expected):
    rows = [row(first, citation(SECOND, 5))]
    result = bound(rows)
    assert result == bound(rows)
    assert result['status'] == 'BOUND'
    assert result['matches']['first'] == [{'row': 0, 'citation': 0, 'rule': expected}]
    assert result['matches']['second'] == [{'row': 0, 'citation': 1, 'rule': 'EXACT_RANGE'}]
    assert not result['missing_required_ranges']


@pytest.mark.parametrize('firsts', [
    [citation('When the fixture is armed,', 2), citation('the item remains present.', 3)],
    [citation('the item remains present.', 3)],
    [citation('Observed detail.', 3)],
    [citation('the item remains present. Observed detail.', 3)],
    [citation('When it does not own the item, this example does not apply.', 5)],
    [citation(FIRST, 2, 3, document='snippet')],
    [citation(FIRST, 2, 3, document='other')],
    [citation('The item is missing.', 3)],
    [citation('No expectation was recorded.', 6)],
    [citation('No expectation was recorded.', 2)],
    [],
])
def test_incomplete_unrelated_negative_missing_and_ambiguous_evidence(bound, firsts):
    result = bound([row(*firsts), row(citation(SECOND, 5))])
    assert result['status'] == 'INSUFFICIENT_VERIFIED_COVERAGE'
    assert result['missing_required_ranges'] == ['first']


@pytest.mark.parametrize('overrides', [
    {'evidence_status': 'pending'}, {'type': 'preserve'}, {'conditions': None}, {'relation': None},
])
def test_only_eligible_mechanical_change_rows(bound, overrides):
    result = bound([row(citation(FIRST, 2, 3), **overrides), row(citation(SECOND, 5))])
    assert result['missing_required_ranges'] == ['first']


def test_fragments_in_separate_rows_are_not_combined(bound):
    result = bound([row(citation('When the fixture is armed,', 2)),
                    row(citation('the item remains present.', 3)), row(citation(SECOND, 5))])
    assert result['missing_required_ranges'] == ['first']


def test_missing_or_detached_mechanical_receipt(bound):
    def detach(mechanical, handoff):
        mechanical['citation_locations'][0][0]['resolved']['start_line'] = 1
        handoff['clear_requirements'][0]['sources'][0]['start_line'] = 1

    rows = [row(citation(FIRST, 2, 3)), row(citation(SECOND, 5))]
    assert bound(rows, mechanical=None)['missing_required_ranges'] == ['first', 'second']
    assert bound(rows, mutate=detach)['missing_required_ranges'] == ['first']


@pytest.mark.parametrize('override', [
    {'broken': 'c' * 64}, {'check_sha256': 'c' * 64},
    {'m1_ref': {'file': 'packet.json', 'sha256': 'c' * 64}},
    {'check': {'id': 'some-other-check'}},
    {'check': {'id': 'check', 'binding': {'case_id': 'another-case'}}},
    {'wrong_ref': True},
])
def test_changed_identity_is_rejected(bound, override):
    with pytest.raises(ValueError, match='identity|differs'):
        bound([row(citation(FIRST, 2, 3), citation(SECOND, 5))], **override)


def test_inconsistent_document_and_range_registrations_are_rejected(bound):
    for change in (lambda c: c['document'].update(sha256='f'*64),
                   lambda c: c['document'].update(path='other.md'),
                   lambda c: c['required_ranges'][0].update(start_byte=100),
                   lambda c: c['required_ranges'][0].update(assertion_indices=[])):
        with pytest.raises(ValueError):
            bound([row(citation(FIRST, 2, 3), citation(SECOND, 5))], update_contract=change)


def test_repeated_quote_on_same_line_has_no_unique_byte_interval():
    assert binding._span({'text': TASK, 'first_line': 1}, citation('No expectation was recorded.', 6)) is None
