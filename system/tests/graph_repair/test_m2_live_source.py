import hashlib
import json
import os
from pathlib import Path
import time

import pytest

from contractedge.graph_repair.harness.common_entry import load_profile
from contractedge.retrieval.live_source import LIMITS, LiveSource, encode, tracked_regular_paths


@pytest.fixture
def source(tmp_path):
    root = tmp_path / 'public'
    root.mkdir()
    for name, text in {
        'one.py': '@decorate\ndef exact():\n    if True:\n        return "原文"\n',
        'another.py': 'def exact():\n    return False\n',
        'inline.go': 'package p\nfunc exact() struct { V int } { return struct { V int }{1} }\n',
        'bad.go': 'package p\nfunc exact(\n',
        'task.txt': 'exact occurs in a text document\n',
        'long.py': 'def wide():\n    return "' + '🧪' * 4000 + '"\n',
        'parent/child.py': 'value = 1\n',
    }.items():
        item = root / name
        item.parent.mkdir(exist_ok=True)
        item.write_text(text)
    paths = [p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()]
    parser = os.environ.get('CONTRACTEDGE_TEST_M2_PARSER')
    reader = LiveSource(root, paths, LIMITS, go_parser=parser, dedupe=True)
    return reader, root


def call(reader, query, source='candidate-a'):
    result = reader.execute('ce-m2 ' + json.dumps(query), source, time.monotonic() + 10)
    assert len(encode(result).encode()) <= LIMITS['response_bytes']
    return result


def test_exact_python_ambiguity_not_found_and_text_fallback(source):
    reader, root = source
    base = {'op': 'find', 'symbol': 'exact'}
    match = call(reader, {**base, 'path': 'one.py'})
    assert match['material']['complete_declaration']
    text = (root / 'one.py').read_bytes()
    assert match['material']['text'].encode() == text
    assert match['material']['content_sha256'] == hashlib.sha256(text).hexdigest()
    ambiguity = call(reader, base)
    assert ambiguity['status'] == 'AMBIGUOUS' and 'material' not in ambiguity
    assert {hit['path'] for hit in ambiguity['hits'] if hit['path'].endswith('.py')} == {'one.py', 'another.py'}
    assert call(reader, {**base, 'symbol': 'missing', 'path': 'one.py'})['status'] == 'NOT_FOUND_IN_SCANNED_SCOPE'
    fallback = call(reader, {**base, 'path': 'task.txt'})
    assert fallback['status'] == 'NOT_FOUND_WITH_LIMITATIONS'
    assert fallback['limitations'][0]['reason'] == 'TEXT_ONLY_USE_USES_OR_READ'
    ref = call(reader, {**base, 'op': 'uses', 'path': 'task.txt'})
    assert ref['hits'][0]['start_line'] == 1 and 'LEXICAL_ONLY' in ref['hits'][0]['parser']
    literal = call(reader, {'op': 'uses', 'path': 'task.txt', 'text': 'a text document'})
    assert literal['hits'] == ref['hits']
    assert call(reader, {'op': 'read', 'path': 'task.txt', 'start': 1})['text'].encode() == (root/'task.txt').read_bytes()


def test_go_ast_body_with_anonymous_return_type_and_parse_failure(source):
    reader, root = source
    if not reader.go_parser:
        pytest.skip('CONTRACTEDGE_TEST_M2_PARSER is required for the focused Go AST test')
    body = call(reader, {'op': 'find', 'path': 'inline.go', 'symbol': 'exact'})['material']
    expected = (root / 'inline.go').read_bytes().splitlines()[1]
    assert body['text'].encode() == expected and body['complete_declaration']
    failed = call(reader, {'op': 'find', 'path': 'bad.go', 'symbol': 'exact'})
    assert failed['status'] == 'NOT_FOUND_WITH_LIMITATIONS'
    assert failed['limitations'][0]['reason'] == 'GO_PARSE_INCOMPLETE'


def test_oversize_has_exact_continuation_including_unicode_inside_single_line(source):
    reader, root = source
    match = call(reader, {'op': 'find', 'path': 'long.py', 'symbol': 'wide'})['material']
    assert not match['complete_declaration'] and 'text' not in match and match['omitted_bytes'] > 8000
    next_read = match['next_read']
    seen = b''
    while next_read:
        part = call(reader, next_read)
        assert part['start_byte'] == len(seen)
        assert part['text']
        seen += part['text'].encode()
        next_read = part.get('next_read')
    assert seen == (root / 'long.py').read_bytes()


def test_repeat_roles_ranges_and_revisions_stay_distinct(source):
    reader, root = source
    query = {'op': 'read', 'path': 'one.py', 'start': 1}
    first = call(reader, query)
    repeated = call(reader, query)
    assert repeated['repeat'] and repeated['material_id'] == first['material_id']
    assert repeated['text'] == first['text']
    assert not call(reader, {**query, 'start': 2})['repeat']
    stale = call(reader, {**query, 'source': 'candidate-a'}, 'candidate-b')
    assert stale['status'] == 'SOURCE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE'
    (root/'one.py').write_text('# current revision\n')
    new = call(reader, query, 'candidate-b')
    assert not new['repeat'] and new['material_id'] != first['material_id']
    assert new['text'] == '# current revision\n'


def test_scope_pages_preserve_discovery(source):
    reader, root = source
    reader.limits = {**LIMITS, 'files_per_call': 1, 'index_entries': 1}
    (root / 'task.txt').write_text('exact\nexact\n')
    query = {'op': 'uses', 'path': 'task.txt', 'symbol': 'exact'}
    first = call(reader, query)
    second = call(reader, first['next'])
    assert [row['start_line'] for row in first['hits'] + second['hits']] == [1, 2]
    assert second.get('next') is None
    start = call(reader, {'op': 'uses', 'symbol': 'exact'})
    stops = 0
    while start.get('next'):
        stops += 1
        start = call(reader, start['next'])
    assert stops >= 3


def test_explicit_inventory_and_boundary_protection(source, tmp_path):
    reader, root = source
    private = tmp_path / 'outside.txt'
    private.write_text('unpublished bytes')
    (root / 'one.py').unlink()
    (root / 'one.py').symlink_to(private)
    (root / 'parent' / 'child.py').unlink()
    (root / 'parent').rmdir()
    (root / 'parent').symlink_to(tmp_path, target_is_directory=True)
    (root / 'another.py').unlink()
    (root / 'another.py').hardlink_to(private)
    (root / 'new.py').write_text('unregistered')
    for path in ('one.py', 'parent/child.py', 'another.py', 'new.py', '../outside.txt',
                 '/etc/passwd', '.git/config', 'admin/anything', 'private.pem'):
        result = call(reader, {'op': 'read', 'path': path, 'start': 1})
        assert 'text' not in result and 'unpublished' not in encode(result)
    paths = list(tracked_regular_paths(b'100644 blob d\tallowed.py\0'
        b'120000 blob d\tlink\0' b'100644 blob d\t.git/config\0'
        b'100644 blob d\tsecret.key\0'))
    assert paths == ['allowed.py']


def test_pair_profiles_keep_common_limits_and_accept_official_mode(tmp_path):
    configs = Path(__file__).resolve().parents[2] / 'configs'
    on = load_profile(configs / 'common-live-m2-on-loopback.json')
    off = load_profile(configs / 'common-live-m2-off-loopback.json')
    assert {k:v for k,v in on.items() if k != 'm2'} == {k:v for k,v in off.items() if k != 'm2'}
    assert on['request_capacity']['context_limit'] == 102400
    on['pricing']['usage_kind'] = 'PROVIDER_REPORTED'
    modified = tmp_path / 'paid.json'
    modified.write_text(json.dumps(on))
    assert load_profile(modified) == on


def test_copyable_single_action_example_and_actionable_json_error(source):
    import re
    from dataclasses import replace
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.m2 import live_prompt_section

    reader, _ = source
    note = live_prompt_section(replace(variant('live-equivalent'), m2_retrieval=True))
    example, = re.findall(r'```bash\n(ce-m2 [^\n]+)\n```', note)
    assert isinstance(json.loads(example.removeprefix('ce-m2 ')), dict)
    error = reader.execute("ce-m2 '{\"op\":\"read\"}'", 'test', time.monotonic()+2)
    assert error['status'] == 'INVALID_JSON'
    assert "without Shell quotes" in error['hint'] and error['column'] == 1


def test_repair_preference_maps_coordinates_and_keeps_general_m2_unchanged():
    from dataclasses import replace
    from contractedge.graph_repair.config import variant
    from contractedge.graph_repair.m2 import REPAIR_PREFERENCE, live_prompt_section
    from contractedge.graph_repair.prompts.build import agent_config

    active = replace(variant('live-equivalent'), m2_retrieval=True)
    template = (Path(__file__).parent/'livesweagent.fixture.yaml').read_text()
    ordinary = agent_config(template, active, formal_live=True)['agent']['instance_template']
    guided = agent_config(template, active, formal_live=True, prefer_m2=True)['agent']['instance_template']
    assert live_prompt_section(active) in ordinary
    assert guided.replace(REPAIR_PREFERENCE, '', 1) == ordinary
    assert 'start_line' in REPAIR_PREFERENCE and 'end_line' in REPAIR_PREFERENCE
    assert '"start":4,"end":8' in REPAIR_PREFERENCE
    assert 'PathSplitter' not in guided and 'kusttarget' not in guided


def test_optional_read_presentation_preserves_raw_and_exact_unicode_continuation(source):
    from contractedge.retrieval.live_source import READ_PRESENTATION_BYTES, present_read

    reader, root = source
    text = 'header\n' + ('界🙂\\\t' * 2700) + '\nfooter\n'
    (root/'long.py').write_text(text)
    query = {'op': 'read', 'path': 'long.py', 'start': 2, 'end': 3}
    bounded = b''
    while query is not None:
        raw = call(reader, query)
        original = encode(raw)
        page = present_read(raw, query.get('byte_offset', 0))
        assert encode(raw) == original
        assert len(encode(page).encode()) <= READ_PRESENTATION_BYTES
        assert page['path'] == 'long.py' and (page['start_line'], page['end_line']) == (2, 3)
        assert page['start_byte'] == len(bounded) + len(b'header\n')
        excerpt = page['text'].encode()
        assert excerpt and page['content_sha256'] == hashlib.sha256(excerpt).hexdigest()
        if page is not raw:
            assert page['presentation']['status'] == 'PARTIAL_SOURCE_RANGE'
            assert page['material_id'] != raw['material_id']
            assert page['next_read']['file_sha256'] == page['file_sha256']
        bounded += excerpt
        query = page.get('next_read')
    assert bounded == text.encode()[len(b'header\n'):]

    cursor = present_read(call(reader, {'op': 'read', 'path': 'long.py', 'start': 2}))['next_read']
    assert call(reader, cursor, 'candidate-b')['status'] == 'SOURCE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE'
    (root/'long.py').write_text(text.replace('header', 'edited'))
    assert call(reader, cursor)['status'] == 'FILE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE'


def test_read_presentation_leaves_shell_contract_and_other_m2_results_intact(source):
    from contractedge.retrieval.live_source import present_read

    reader, _ = source
    short = call(reader, {'op':'read','path':'one.py','start':1})
    assert present_read(short) is short
    error = call(reader, {'op':'read','path':'one.py','start':100})
    assert error['status'] == 'LINE_RANGE_OUTSIDE_FILE' and present_read(error) is error
    reader.limits = {**LIMITS, 'index_entries': 1}
    matches = call(reader, {'op':'uses','symbol':'exact'})
    assert matches['status'] == 'INDEX_PAGE' and matches['next'] and present_read(matches) is matches
    for result in ({'output':'failed','returncode':13}, {'output':'partial diagnostic','status':'TOOL_TIMEOUT'}):
        assert present_read(result) is result
