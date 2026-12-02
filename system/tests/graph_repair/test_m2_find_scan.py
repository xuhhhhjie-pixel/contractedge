"""Declaration scan coverage is independent of the number of returned hits."""
import json
import os
from pathlib import Path
import sys
import time

import pytest

from contractedge.retrieval.live_source import FIND_LIMITS, LIMITS, LiveSource, encode


def reader_for(root, files, *, parser=None, work=None, output=None):
    for path, value in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value)
    return LiveSource(root, reversed(list(files)), {**LIMITS, **(output or {})},
                      go_parser=parser, find_limits={**FIND_LIMITS, **(work or {})})


def lookup(reader, query, source='frozen-revision'):
    response = reader.execute('ce-m2 ' + json.dumps(query), source, time.monotonic() + 10)
    assert len(encode(response).encode()) <= reader.limits['response_bytes']
    return response


@pytest.fixture
def go_parser():
    parser = os.environ.get('CONTRACTEDGE_TEST_M2_PARSER')
    if not parser:
        pytest.skip('Set the existing trusted Go AST helper to run these Go tests')
    return parser


@pytest.mark.parametrize('position', [0, 33, 59])
def test_find_reaches_same_declaration_at_any_sort_position(tmp_path, position, go_parser):
    files = {f'pkg/{n:02}.go': 'package sample\n' for n in range(60)}
    name = f'pkg/{position:02}.go'
    files[name] += 'func Desired() int { return 1 }\n'
    reader = reader_for(tmp_path, files, parser=go_parser)
    result = lookup(reader, {'op':'find','path':'pkg','symbol':'Desired'})
    assert result['status']=='FOUND' and result['unique'] and result['scope_complete']
    assert result['scanned']==60 and result['work']['ast_parses']==1
    assert result['material']['text']=='func Desired() int { return 1 }'
    assert result['material']['path']==name and 'next_scan' not in result


def test_matches_are_ast_only_and_keep_all_go_declaration_kinds(tmp_path, go_parser):
    files = {'pkg/go.go': '''package p
// Absent is also in a string and a reference.
var StringValue = "Absent"
var Alias = Absent
type Box[T any] struct{}
type Other struct{}
func (b *Box[T]) Find() {}
func (o Other) Find() {}
func Top() {}
var Global, Second = 1, 2
const Fixed = 'x'
'''}
    reader = reader_for(tmp_path, files, parser=go_parser)
    for symbol, text in [('Box','type Box'),('Box.Find','func (b *Box[T]) Find'),
                         ('Top','func Top'),('Global','var Global'),('Second','var Global'),('Fixed','const Fixed')]:
        result = lookup(reader, {'op':'find','symbol':symbol})
        assert result['unique'] and result['material']['text'].startswith(text)
    out = lookup(reader, {'op':'find','symbol':'Absent'})
    assert out['status']=='NOT_FOUND_IN_SCANNED_SCOPE' and out['work']['ast_parses']==1
    assert out['scope_complete'] and not out['hits']
    out = lookup(reader, {'op':'find','symbol':'Find'})
    assert out['status']=='AMBIGUOUS' and not out['unique'] and out['hit_count']==2


def test_python_normalization_does_not_hide_valid_declarations(tmp_path):
    reader = reader_for(tmp_path, {'pkg/normalize.py':'class Klass:\n    def a·b(self):\n        pass\n'})
    for spelling in ('Klass.a·b', 'Klass.a·b'):
        found = lookup(reader, {'op':'find','symbol':spelling})
        assert found['unique'] and found['hits'][0]['receiver']=='Klass'
        assert 'def a·b' in found['material']['text']


def test_results_paging_does_not_mark_scan_partial_and_preserves_order(tmp_path):
    files = {f'pkg/{i:02}.py':'def name():\n    pass\n' for i in range(20)}
    reader = reader_for(tmp_path, files, output={'index_entries':3})
    first = lookup(reader, {'op':'find','symbol':'name'})
    page = first
    received = []
    while True:
        assert page['status']=='AMBIGUOUS' and page['scope_complete'] and not page['unique']
        assert page['scanned']==20 and page['hit_count']==20 and not page.get('next_scan')
        received.extend(h['path'] for h in page['hits'])
        if 'next' not in page:
            break
        page = lookup(reader, page['next'])
    assert received==sorted(files)
    assert lookup(reader, {**first['next'], 'symbol':'different'})['status']=='FIND_CURSOR_SCOPE_CHANGED_RESTART_QUERY'
    assert lookup(reader, first['next'], source='new-revision')['status']=='SOURCE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE'
    stale = {'op':'find','path':'pkg','symbol':'name','source':'frozen-revision','offset':32,'hit_offset':0}
    assert lookup(reader, stale)['status']=='FIND_CURSOR_VERSION_CHANGED_RESTART_QUERY'


@pytest.mark.parametrize('budget,expected', [
    ({'files':1},'FILE_LIMIT'), ({'read_bytes':28},'READ_BYTES_LIMIT'), ({'ast_parses':1},'AST_LIMIT'),
])
def test_a_real_resource_limit_never_certifies_the_partial_scope(tmp_path, budget, expected):
    reader = reader_for(tmp_path, {'a.py':'def wanted():\n    pass\n','b.py':'def wanted():\n    pass\n'},
                        work=budget)
    first = lookup(reader, {'op':'find','symbol':'wanted'})
    assert first['status']=='SCAN_INCOMPLETE' and first['scan_stop_reason']==expected
    assert first['scanned']==1 and len(first['hits'])==1 and not first['unique']
    tail = lookup(reader, first['next_scan'])
    assert tail['status']=='SCAN_INCOMPLETE' and tail['scan_start']==1 and tail['scan_end']==2
    assert tail['scan_stop_reason'] is None and not tail['scope_complete']
    assert tail['hits'][0]['path']=='b.py' and not tail['unique']
    miss = lookup(reader, {'op':'find','symbol':'entirely_absent'})
    assert miss['status']=='SCAN_INCOMPLETE' and not miss['hits']


def test_real_deadline_stops_go_helper(tmp_path):
    helper = tmp_path.parent/'slow-parser'
    helper.write_text(f'#!{sys.executable}\nimport time\ntime.sleep(2)\n')
    helper.chmod(0o700)
    reader = reader_for(tmp_path, {'example.go':'package p\nfunc wanted() {}\n'},
                        parser=helper, work={'seconds':0.08})
    result = lookup(reader, {'op':'find','symbol':'wanted'})
    assert result['status']=='SCAN_INCOMPLETE' and result['scan_stop_reason']=='TIME_LIMIT'
    assert result['work']['ast_parses']==1 and result['scanned']==0 and not result['scope_complete']


def test_syntax_size_and_access_gaps_preserve_verified_but_nonunique_hit(tmp_path, go_parser):
    files = {'a.go':'package p\nfunc wanted(\n', 'b.py':'def wanted():\n    pass\n',
             'huge.py':'#' * (LIMITS['file_bytes'] + 1), 'link.py':'def hidden(): pass\n'}
    reader = reader_for(tmp_path, files, parser=go_parser)
    private = tmp_path.parent/'private.py'
    private.write_text('def wanted(): return "PRIVATE_SENTINEL"\n')
    (tmp_path/'link.py').unlink()
    (tmp_path/'link.py').symlink_to(private)
    (tmp_path/'unregistered.py').write_text('def wanted(): pass\n')
    found = lookup(reader, {'op':'find','symbol':'wanted'})
    assert found['status']=='FOUND' and not found['unique'] and not found['scope_complete']
    assert found['material']['path']=='b.py'
    assert {row['reason'] for row in found['limitations']}=={
        'GO_PARSE_INCOMPLETE','FILE_BYTES_LIMIT_USE_BASH_FOR_PUBLIC_RANGE','PATH_MISSING_SYMLINK_OR_UNREADABLE'}
    assert found['scanned']==4 and 'PRIVATE_SENTINEL' not in encode(found)
    assert lookup(reader, {'op':'find','path':'../private.py','symbol':'wanted'})['status']=='PATH_OUTSIDE_PUBLIC_SCOPE'
    assert lookup(reader, {'op':'find','path':'unregistered.py','symbol':'wanted'})['status']=='NO_PUBLIC_TEXT_FILE_IN_SCOPE'
    updated = tmp_path/'b.py'
    updated.write_text('def different():\n    pass\n')
    miss = lookup(reader, {'op':'find','symbol':'wanted'}, 'revised')
    assert miss['status']=='NOT_FOUND_WITH_LIMITATIONS' and not miss['scope_complete']
    updated.unlink()
    assert lookup(reader, {'op':'find','symbol':'different'}, 'deleted')['limitation_count']==3


def test_result_byte_budget_keeps_order_and_exact_continuation(tmp_path):
    files = {f'{str(i).zfill(2) + chr(34)*90}/declaration.py':'def repeated(): pass\n' for i in range(16)}
    reader = reader_for(tmp_path, files, output={'response_bytes':2150})
    result = lookup(reader, {'op':'find','symbol':'repeated'})
    seen = []
    while True:
        assert result['status']=='AMBIGUOUS' and result['hit_count']==16 and result['scope_complete']
        seen.extend(hit['path'] for hit in result['hits'])
        if 'next' not in result:
            break
        result = lookup(reader, result['next'])
    assert seen==sorted(files)
