"""The opt-in packet can only present bytes from the bound public snapshot."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness import common_paid, supplied_source
from contractedge.retrieval.live_source import digest

ROOT = Path(__file__).resolve().parents[1]


def save(path, value):
    path.write_text(json.dumps(value))
    return {'file':path.name,'sha256':file_sha(path)}


def test_render_reproduces_public_bytes_and_refuses_source_drift(tmp_path):
    source = tmp_path/'source'
    source.mkdir()
    data = source/'main.go'
    data.write_text('package public\n\nfunc Read() {}\n')
    exact = 'func Read() {}\n'
    packet = {'schema':'contractedge.public_source_context.v1','archive_sha256':'archive',
              'source_tree_sha256':'tree','spans':[{'path':data.name,'first_line':3,'last_line':3,
              'file_sha256':file_sha(data),'sha256':digest(exact.encode()),'text':exact}]}
    location = tmp_path/'packet.json'
    ref = save(location,packet)
    def render():
        return supplied_source.render(tmp_path,ref,source,[data.name],
                                      archive_sha256='archive',source_sha256='tree')
    assert exact in render() and 'main.go:3-3' in render()
    packet['spans'][0]['text'] = 'wrong'
    changed = save(location,packet)
    with pytest.raises(ValueError,match='digest differs'):
        render()
    ref = changed
    with pytest.raises(ValueError,match='differs from current public Broken'):
        render()


@pytest.mark.parametrize('initial_retrieval',[False, True])
def test_research_m2_needs_explicit_single_use_independent_binding(tmp_path, initial_retrieval):
    profile = common_paid.read(ROOT/'configs/common-live-paid-research-5940-call24.json')
    packet = tmp_path/'source.json'
    packet.write_text('"sample packet"')
    profile['m2'] = {'m2_retrieval':True}
    profile['m2_prefer'] = True
    profile['supplied_source'] = {'file':packet.name,'sha256':file_sha(packet)}
    profile['budget']['calls'] = 8
    profile['pricing']['limit_cny'] = '2.40'
    profile['request_capacity'] = {'context_limit':102400,'wire_limit_bytes':262144,
                                   'fee_limit_micro_cny':300000}
    path = tmp_path/'profile.json'
    save(path,profile)
    ledger = tmp_path/'prior.json'
    save(ledger,{'calls':[{'status':'RESERVED','reserved_micro_cny':153116}]})
    key = tmp_path/'key'
    key.touch(mode=0o600)
    reg = tmp_path/'registration.json'
    save(reg,{'base_url':common_paid.OFFICIAL_ENDPOINT,'model':'deepseek-flash',
              'benchmark_dispatch_paused':False,'automatic_retry':False,'api_key_file':str(key)})
    out, auth = tmp_path/'run', tmp_path/'auth.json'
    assets = {'supplied_source':str(packet)}
    first = tmp_path/'initial.body'
    first.write_text('fixture')
    doc = {'schema':common_paid.SUPPLIED_SCHEMA,'status':'AUTHORIZED','out':str(out),
           'endpoint':common_paid.OFFICIAL_ENDPOINT,'provider_config_sha256':file_sha(reg),
           'profile_sha256':file_sha(path),'case_id':profile['case']['id'],'max_calls':8,
           'cap_micro_cny':2400000,'funding_cap_micro_cny':2400000,'run_id':'fixture','source':'fixture',
           'assets':assets,'files':{str(packet):file_sha(packet),str(first):file_sha(first)},
           'initial_request':{'path':str(first),'sha256':file_sha(first)},
           'initial_request_sha256':file_sha(first),
           'prior_ledgers':{str(ledger):file_sha(ledger)},'ledger_root':str(tmp_path),'ledger_patterns':[],
           'independent_cap_micro_cny':3000000,'historical_totals':{'known':0,'unknown':153116}}
    args = SimpleNamespace(endpoint=common_paid.OFFICIAL_ENDPOINT,authorization=auth,provider_config=reg,profile=path)
    expected_mode = 'INDEPENDENT_SUPPLIED_SOURCE'
    if initial_retrieval:
        del profile['supplied_source']
        profile['initial_retrieval'] = True
        profile['budget']['calls'] = 12
        profile['pricing']['limit_cny'] = '3.60'
        save(path,profile)
        assets = {'m2_go_parser':str(packet)}
        doc.update(schema=common_paid.INITIAL_RETRIEVAL_SCHEMA, profile_sha256=file_sha(path),
                   max_calls=12,cap_micro_cny=3600000,funding_cap_micro_cny=3600000,assets=assets)
        expected_mode = 'INDEPENDENT_INITIAL_RETRIEVAL'
    save(auth,{**doc,'schema':'contractedge.common_live_paid.independent.v1'})
    with pytest.raises(ValueError,match='own independent authorization'):
        common_paid.bind(args,profile,out,assets)
    save(auth,{**doc,'initial_request_sha256':'a'*64})
    with pytest.raises(ValueError,match='lacks its frozen'):
        common_paid.bind(args,profile,out,assets)
    save(auth,doc)
    binding = common_paid.bind(args,profile,out,assets)
    assert binding.funding_mode == expected_mode and not binding.rollover_funding
    assert binding.initial_request_sha256 == file_sha(first)
    common_paid.claim_run(out,binding)
    with pytest.raises(FileExistsError):
        common_paid.claim_run(out,binding)
    assert not (out/'provider-attempts').exists()
