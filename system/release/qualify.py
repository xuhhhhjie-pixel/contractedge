"""Serialize both formal first requests or perform a no-fee loopback qualification."""
import argparse
import json
from pathlib import Path
import sys

from assets import HERE
from live import SYSTEM, capture, first_request, local_topology, private, render_configs, source_id, write
from contractedge.dataset.benchmark import public_task

sys.path.insert(0,str(SYSTEM/'scripts'))
from accept_common_live_single_loop import SUBMIT, case, load, payload
from types import SimpleNamespace


def fixture(document):
    text = document['text'].strip()
    bad_location = len(text.splitlines())+31
    return json.dumps({'requirements':[{'requirement':text,'type':'change','conditions':'As stated by the public task',
            'relation':text,'sources':[{'document':'task','start_line':bad_location,
                                        'end_line':bad_location,'quote':text}],
            'evidence_status':'clear'}],'unresolved_questions':[]},ensure_ascii=False)


def find_bound_source(text):
    label='Mechanically verified B-prime (pending means uncertainty):\n'
    handoff=json.JSONDecoder().raw_decode(text.split(label,1)[1])[0]
    source, = handoff['clear_requirements'][0]['sources']
    return source


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for label in ('root','out'):
        cli.add_argument('--'+label,type=Path,required=True)
    cli.add_argument('--scratch-root',type=Path)
    cli.add_argument('--case',default='RW-OTEL-COLLECTOR-10795')
    cli.add_argument('--arm',choices=('BASELINE','RESEARCH'),action='append')
    cli.add_argument('--capture-only',action='store_true')
    args=cli.parse_args()
    root,out=private(args.root),private(args.out)
    if not args.capture_only and args.case != 'RW-OTEL-COLLECTOR-10795':
        cli.error('The loopback submission fixture is registered for OTEL-10795')
    source_id()
    out.mkdir(mode=0o700)
    device,_=local_topology(out/'not-claimed', args.scratch_root)
    results={}
    for arm in args.arm or ('BASELINE','RESEARCH'):
        p,argv,inputs,_,phases,packet,task,text,route,config = render_configs(
            root,out,args.case,arm,arm,device,synthetic=True,scratch_root=args.scratch_root)
        profile=out/f'{arm}.profile.json'
        write(profile,p)
        wire,quote = capture(p,first_request(p,task,text,route,packet,config['public_runtime']))
        write(out/f'{arm}.first-request.body',wire)
        write(out/f'{arm}.quote.json',quote)
        if args.capture_only:
            results[arm]={'first_request_sha256':quote['sha256'],'provider_transport_calls':0,
                          'score_invocations':0,'mode':'SERIALIZATION_ONLY'}
            continue
        public=Path(inputs['public'])
        row,_,_,_=public_task(public,args.case)
        def submit(request):
            latest = request['messages'][-1]['content']
            assert SUBMIT in latest and 'ce-public' in latest
            if arm=='RESEARCH':
                location=find_bound_source(latest)
                assert location['start_line']==1 and location['quote']==text.strip()
                assert 'ce-edit' in latest and 'ABSTAINED' in latest
            else:
                assert 'Mechanically verified B-prime' not in latest and '## Literal source editing' not in latest
            return payload(SUBMIT)
        responses = [fixture(packet['documents'][0]),submit] if arm=='RESEARCH' else [submit]
        parser = Path(inputs['m2_go_parser']) if arm=='RESEARCH' else None
        run,received = case(SimpleNamespace(out=out),arm,responses,profile_path=profile,
                            public_root=public,tools_root=Path(inputs['tools']),m2_parser=parser,duplicate=True)
        first = json.loads((run.parent/'received.jsonl').read_text().splitlines()[0])
        assert first['sha256']==quote['sha256']
        result=load(run/'result.json')
        delivery=result['delivery']
        assert result['run_status']=='Submitted' and delivery['status']=='EMPTY_PATCH'
        assert delivery['behavior_scoring']=='NOT_RUN' and not result['real_provider_called']
        assert not any((run/'candidate-checks').glob('*/observation.json'))
        assert next(r['RW'] for r in load(run/'container.json')['mounts'] if r['Destination']=='/testbed')==(arm=='BASELINE')
        if arm=='RESEARCH':
            handoff=load(run/'m1_handoff.json')
            assert handoff['citation_projection']=='verified-coordinates-v1'
            assert handoff['mechanical']['citation_locations']['0'][0]['status']=='RECOVERED_UNIQUE'
        results[arm]={'mode':'LOCAL_FIXTURE','local_responses':len(received),'real_provider_calls':0,
                      'public_builds':0,'score_invocations':0,'delivery':delivery,'case':row['case_id']}
    write(out/'RESULT.json',results)


if __name__=='__main__':
    main()
