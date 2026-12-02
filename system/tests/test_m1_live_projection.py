import json
from types import SimpleNamespace

import pytest

from contractedge.experiments import m1
from contractedge.graph_repair.harness import research_fusion


def citation(document, line, quote):
    return {'document': document, 'start_line': line, 'end_line': line, 'quote': quote}


def requirement(sources, *, state='clear', relation='Name is forwarded.'):
    return {'requirement': 'Forward the name.', 'type': 'change', 'conditions': 'when provided',
            'relation': relation, 'sources': sources, 'evidence_status': state}


def test_live_handoff_delivers_recovered_citations_without_mutating_originals(tmp_path):
    text = 'Keep labels.\nForward name.\nConfirm shape.\n'
    source = tmp_path / 'broken'
    source.mkdir()
    (source / 'main.go').write_text('package main\nconst label = "Keep labels."\n')
    documents = [
        {'id': 'task', 'first_line': 1, 'path': 'task.yaml', 'source_kind': 'public_requirement', 'text': text},
        {'id': 'code', 'first_line': 2, 'path': 'main.go', 'source_kind': 'broken_source',
         'text': 'const label = "Keep labels."\n'},
    ]
    packet = tmp_path / 'packet.json'
    raw = json.dumps({'documents': documents}).encode()
    packet.write_bytes(raw)
    clear = requirement([citation('task', 1, 'Keep labels.'), citation('task', 10, 'Forward name.'),
                         citation('code', 20, 'Keep labels.')])
    pending = requirement([citation('task', 2, 'Confirm shape.')], state='pending', relation=None)
    questions = ['What shape is public?']
    content = json.dumps({'requirements': [clear, pending], 'unresolved_questions': questions})

    class HistoricalReply:
        n_calls = 1

        def query_stage(self, request, context_ceiling):
            assert json.loads(request.messages[1]['content']) == {'documents': documents}
            return SimpleNamespace(content=content, metadata={'finish_reason': 'stop'})

    ref = {'file': packet.name, 'sha256': m1.sha(raw)}

    def run(out):
        out.mkdir()
        handoff, mechanical = research_fusion.m1_handoff(
            HistoricalReply(), tmp_path, ref, source, text, 'task.yaml', out)
        saved = json.loads((out / 'm1_handoff.json').read_text())
        assert saved['content'] == content and saved['handoff'] == handoff
        assert saved['mechanical'] == json.loads(json.dumps(mechanical))
        return handoff, mechanical, saved

    projected, mechanics, receipt = run(tmp_path / 'first')
    assert mechanics['citation_locations'][0][1]['resolved'] == {
        'document': 'task', 'start_line': 2, 'end_line': 2}
    assert projected == {
        'clear_requirements': [{**clear, 'sources': [
            clear['sources'][0], citation('task', 2, 'Forward name.'), citation('code', 2, 'Keep labels.'),
        ]}],
        'pending_requirements': [{**pending, 'sources': [citation('task', 3, 'Confirm shape.')]}],
        'unresolved_questions': questions,
    }
    assert packet.read_bytes() == raw
    assert mechanics['citation_locations'][0][1]['original'] == clear['sources'][1]
    assert mechanics['citation_locations'][1][0]['original'] == pending['sources'][0]
    assert run(tmp_path / 'second') == (projected, mechanics, receipt)


def test_live_projection_leaves_failed_citations_rejected():
    packet = {'documents': [{'id': 'task', 'first_line': 10, 'text': 'Repeat.\nRepeat.\nUnique.\n'}]}
    raw = json.dumps(packet).encode()
    raw_rows = [requirement([ref], state=state) for ref, state in [
        (citation('task', 5, 'Repeat.'), 'clear'),
        (citation('missing', 12, 'Unique.'), 'clear'),
        (citation('task', 55, 'Absent.'), 'pending'),
        (citation('task', 9, 'Repeat.\nRepeat.\nUnique.\nextra'), 'pending'),
    ]]
    content = json.dumps({'requirements': raw_rows, 'unresolved_questions': ['Where?']})
    mechanical, handoff = m1.process(raw, m1.sha(raw), content, 'stop', verified_coordinates=True)
    assert [mechanical['citation_locations'][i][0]['status'] for i in range(len(raw_rows))] == [
        'AMBIGUOUS', 'DOCUMENT_MISSING', 'QUOTE_NOT_FOUND', 'QUOTE_NOT_FOUND',
    ]
    assert all(row['status']=='REJECTED' for row in mechanical['rows'])
    assert handoff == {'clear_requirements': [], 'pending_requirements': [], 'unresolved_questions': ['Where?']}
    with pytest.raises(ValueError, match='frozen identity'):
        m1.process(raw, '0'*64, content, 'stop', verified_coordinates=True)
    duplicate = json.dumps({'documents': packet['documents'] + [
        {**packet['documents'][0], 'first_line': 11}]}).encode()
    mechanical, handoff = m1.process(duplicate, m1.sha(duplicate), content, 'stop', verified_coordinates=True)
    assert mechanical['citation_locations'][0][0]['status']=='IDENTITY_MISMATCH'
    assert handoff['clear_requirements']==handoff['pending_requirements']==[]


@pytest.mark.parametrize('mismatch', ['document', 'row', 'version', 'incomplete', 'bounds', 'count'])
def test_live_projection_refuses_detached_recoveries(mismatch):
    packet = {'documents': [
        {'id': 'task', 'first_line': 10, 'text': 'Forward name.\nKeep labels.\n'},
        {'id': 'other', 'first_line': 20, 'text': 'Forward name.\nKeep labels.\n'},
    ]}
    raw = json.dumps(packet).encode()
    digest = m1.sha(raw)
    locator = m1.FrozenCitationLocator(raw, digest)
    content = json.dumps({'requirements': [
        requirement([citation('task', 1, 'Forward name.')]),
        requirement([citation('task', 2, 'Keep labels.')], state='pending'),
    ], 'unresolved_questions': []})
    mechanics = m1.classify(content, 'stop', packet, citation_locator=locator)
    locate = locator.bind(packet)
    locations = mechanics['citation_locations']
    recovered = locations[0][0]['resolved']
    if mismatch=='document':
        recovered.update(document='other', start_line=20, end_line=20)
    elif mismatch=='row':
        locations[0] = locations[1]
    elif mismatch=='version':
        revised = {'documents': [{**packet['documents'][0], 'first_line': 40}, packet['documents'][1]]}
        new_raw = json.dumps(revised).encode()
        locate = m1.FrozenCitationLocator(new_raw, m1.sha(new_raw)).bind(revised)
        assert locator.bind(revised)(locations[0][0]['original'])['status']=='IDENTITY_MISMATCH'
    elif mismatch=='incomplete':
        del recovered['end_line']
    elif mismatch=='bounds':
        recovered.update(start_line=200, end_line=200)
    else:
        locations[0].clear()
    with pytest.raises(ValueError):
        m1.project(content, mechanics, locate=locate)
