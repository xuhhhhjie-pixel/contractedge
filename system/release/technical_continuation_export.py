"""Read-only aggregation across a frozen plan and independent BASELINE segments."""
import argparse
from collections import Counter
import json
from pathlib import Path


def aggregate(planned, segments):
    if not planned or len(planned)!=len(set(planned)):
        raise ValueError('Planned cases must be unique')
    registered=set(planned)
    actual={}
    for segment in segments:
        for row in segment:
            identity,state=row['identity'],row['state']
            cid=identity['case_id']
            if cid not in registered or identity['arm']!='BASELINE':
                raise ValueError('Unexpected case or arm')
            if state['execution']=='UNSTARTED':
                continue
            if cid in actual:
                raise ValueError('Duplicate started case')
            actual[cid]=row
    rows=[actual.get(cid,{'identity':{'case_id':cid,'arm':'BASELINE'},
                        'state':{'execution':'UNSTARTED','reason':'NO_STARTED_SEGMENT'}}) for cid in planned]
    return {'planned':len(planned),'rows':rows,
            'execution_status_counts':dict(Counter(row['state']['execution'] for row in rows)),
            'score_status_counts':dict(Counter(row['state']['score_status_raw'] for row in rows
                                               if row['state'].get('score_status_raw'))),
            'score_calls_confirmed':sum(row['state'].get('score_calls_confirmed',0) for row in rows)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selection',required=True,type=Path)
    parser.add_argument('--segment',action='append',required=True,type=Path)
    args=parser.parse_args()
    selection=json.loads(args.selection.read_bytes())
    cases=[cid for unit in selection['units'] for cid in unit['case_order']]
    segments=[]
    for path in args.segment:
        data=json.loads(path.read_bytes())
        segments.append(data['arms'] if isinstance(data,dict) else data)
    print(json.dumps(aggregate(cases,segments),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
