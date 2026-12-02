"""Find only written Go field declarations and their source provenance."""
import json
import os
import time

import pytest

from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.retrieval.live_source import FIND_LIMITS, LIMITS, LiveSource, encode


@pytest.fixture
def make_reader(tmp_path):
    helper = os.environ.get('CONTRACTEDGE_TEST_M2_PARSER')
    if not helper:
        pytest.skip('Set the verified Go AST declaration helper')

    def make(files, **limits):
        for name, source in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)
        return LiveSource(tmp_path, files, LIMITS, go_parser=helper,
                          find_limits={**FIND_LIMITS, **limits})

    return make


def call(reader, query, *, revision=None):
    source = source_tree_sha(reader.root) if revision is None else revision
    result = reader.execute('ce-m2 ' + json.dumps(query), source, time.monotonic() + 10)
    assert len(encode(result).encode()) <= LIMITS['response_bytes']
    return result


def find(reader, symbol, path='.'):
    return call(reader, {'op':'find','symbol':symbol,'path':path})


def test_go_fields_have_written_spans_and_keep_kind_ambiguity(make_reader):
    first = '''package sample
type Settings[T any] struct {
    Option, Other T `json:"example"`
}
type More struct { Option string }
type Actor struct{}
func (Actor) Option() {}
func Option() {}
'''
    second = 'package other\ntype Settings[T any] struct{}\nfunc (*Settings[T]) Option() {}\n'
    reader = make_reader({'one/code.go':first,'two/code.go':second})
    matches = find(reader, 'Option')
    assert matches['status']=='AMBIGUOUS' and matches['scope_complete'] and matches['hit_count']==5
    assert {h['kind'] for h in matches['hits']}=={'field','method','function'}
    assert {h['owner_type'] for h in matches['hits'] if h['kind']=='field'}=={'Settings','More'}
    both = find(reader, 'Settings.Option')
    assert both['status']=='AMBIGUOUS' and {h['kind'] for h in both['hits']}=={'field','method'}
    field, = find(reader, 'Settings.Option', 'one')['hits']
    other, = find(reader, 'Settings.Other')['hits']
    assert field['kind']=='field' and field['field_form']=='named' and field['owner_type']=='Settings'
    assert field['path']=='one/code.go' and field['shared_field_count']==2
    assert field['field_source']==other['field_source']
    assert field['start_byte']==other['start_byte'] and field['end_byte']==other['end_byte']
    body = field['field_source']['text']
    assert body=='Option, Other T `json:"example"`'
    assert body.encode()==first.encode()[field['start_byte']:field['end_byte']]
    assert field['field_source']['complete_declaration']
    assert body in call(reader, field['field_source']['next_read'])['text']
    owner = call(reader, field['owner_read'])
    assert 'type Settings[T any]' in owner['text'] and body in owner['text']
    method = find(reader, 'Actor.Option')
    assert method['unique'] and method['material']['kind']=='method'
    assert method['material']['text']=='func (Actor) Option() {}'
    top = find(reader, 'Actor')
    assert top['material']['kind']=='type' and top['material']['text']=='type Actor struct{}'


def test_embeds_are_syntactic_and_types_do_not_inherit_members(make_reader):
    reader = make_reader({'definition.go':'''package p
type Core struct { Option string }
type Wrapped struct { Core; *external.Remote[int]; Nested struct { Option bool } }
type Renamed = Core
type Named Core
type DirectAlias = struct { Option byte }
'''})
    remote, = find(reader,'Wrapped.Remote')['hits']
    assert remote['field_form']=='embedded' and remote['field_source']['text']=='*external.Remote[int]'
    core, = find(reader,'Wrapped.Core')['hits']
    assert core['field_form']=='embedded' and core['field_source']['text']=='Core'
    alias, = find(reader,'DirectAlias.Option')['hits']
    assert alias['owner_is_literal_alias'] and alias['field_source']['text']=='Option byte'
    for symbol in ('Wrapped.Option','Renamed.Option','Named.Option','Remote.Option'):
        result = find(reader,symbol)
        assert result['status']=='NOT_FOUND_IN_SCANNED_SCOPE' and result['scope_complete']
        assert result['go_field_scope']=='DIRECT_STRUCT_FIELDS_ONLY'
    assert find(reader,'Option')['hit_count']==2


def test_lexical_mentions_do_not_become_fields_and_gaps_are_visible(make_reader):
    reader = make_reader({'a.go':'''package sample
// Option is merely a comment
var Text = "Option"
func take() { _ = instance.Option }
''','bad.go':'package sample\ntype Broken struct { Option\n',
       'huge.go':'package sample\n// ' + 'x'*(LIMITS['file_bytes']+1)})
    clean = find(reader,'Option','a.go')
    assert clean['status']=='NOT_FOUND_IN_SCANNED_SCOPE' and clean['scope_complete']
    assert clean['work']['ast_parses']==1 and clean['hits']==[]
    partial = find(reader,'Option')
    assert partial['status']=='NOT_FOUND_WITH_LIMITATIONS' and not partial['scope_complete']
    assert {row['reason'] for row in partial['limitations']}=={
        'GO_PARSE_INCOMPLETE','FILE_BYTES_LIMIT_USE_BASH_FOR_PUBLIC_RANGE'}


def test_resource_partial_field_is_evidence_but_not_unique(make_reader):
    reader = make_reader({'a.go':'package p\ntype First struct { Item string }\n',
                          'b.go':'package p\ntype Second struct { Item int }\n'},ast_parses=1)
    prefix = find(reader,'Item')
    assert prefix['status']=='SCAN_INCOMPLETE' and prefix['scan_stop_reason']=='AST_LIMIT'
    assert not prefix['scope_complete'] and not prefix['unique']
    field, = prefix['hits']
    assert field['field_source']['text']=='Item string'
    assert call(reader,prefix['next_scan'])['hits'][0]['owner_type']=='Second'


def test_field_pages_and_long_original_span(make_reader):
    files = {f'{i:02d}.go':'package p\ntype Owner struct { Item string }\n' for i in range(10)}
    big = 'VeryLong string `json:"' + 'x'*10000 + '"`'
    files['long.go']='package p\ntype Annotated struct {\n    '+big+'\n}\n'
    reader = make_reader(files)
    found = find(reader,'VeryLong')
    evidence = found['hits'][0]['field_source']
    assert not evidence['complete_declaration'] and 'text' not in evidence
    page = call(reader,evidence['next_read'])
    chunks=[page['text']]
    while 'next_read' in page:
        page=call(reader,page['next_read'])
        chunks.append(page['text'])
    assert ''.join(chunks)=='    '+big+'\n'
    page = find(reader,'Item')
    assert page['status']=='AMBIGUOUS' and page['hit_count']==10 and page['scope_complete']
    paths = []
    while True:
        paths.extend(row['path'] for row in page['hits'])
        if 'next' not in page:
            break
        stale = {**page['next'],'cursor':{**page['next']['cursor'],'version':'declarations-v1'}}
        assert call(reader,stale)['status']=='FIND_CURSOR_VERSION_CHANGED_RESTART_QUERY'
        page=call(reader,page['next'])
    assert paths==[f'{i:02d}.go' for i in range(10)]


def test_revisions_and_preserved_path_policy(make_reader):
    body='package p\ntype Sample struct { Option string }\n'
    reader=make_reader({'decl.go':body,'shadow/alias.go':body})
    root=reader.root
    (root/'shadow/alias.go').unlink()
    (root/'shadow/alias.go').symlink_to(root/'decl.go')
    initial=source_tree_sha(root)
    first=find(reader,'Option')
    assert [h['path'] for h in first['hits']]==['decl.go']
    assert first['limitation_count']==1 and not first['unique']
    assert source_tree_sha(root)==initial
    assert find(reader,'Option','../decl.go')['status']=='PATH_OUTSIDE_PUBLIC_SCOPE'
    (root/'decl.go').write_text(body.replace('Option','Renamed'))
    assert find(reader,'Option','decl.go')['hits']==[]
    assert find(reader,'Renamed','decl.go')['unique']
    stale=first['hits'][0]['owner_read']
    assert call(reader,stale)['status']=='SOURCE_CHANGED_REPEAT_QUERY_ON_CURRENT_CANDIDATE'
    (root/'decl.go').unlink()
    assert find(reader,'Renamed','decl.go')['status']=='NOT_FOUND_WITH_LIMITATIONS'
