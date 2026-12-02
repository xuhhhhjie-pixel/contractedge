"""Summarize registered slots without starting Live or evaluation."""
import argparse
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes()) if path.is_file() else None


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('batch',type=Path)
    args=cli.parse_args()
    freeze=read(args.batch/'freeze.json')
    rows = []
    for tag in freeze['order']:
        slot = freeze['slots'][tag]['slot']
        live, score = (Path(slot[key]) for key in ('live_out','score_out'))
        generation = read(live/'generation_closed.json') or {}
        delivery = read(live/'delivery.json') or {}
        money = read(live/'money.json') or {}
        grade = read(score/'RESULT.json') or {}
        result = read(live/'result.json') or {}
        actions = live/'candidate-checks/actions.jsonl'
        checks = [json.loads(line) for line in actions.read_text().splitlines()] if actions.is_file() else []
        calls = money.get('calls',[])
        accounting = {
            'requests':len(calls),
            'input_tokens':sum((call.get('usage') or {}).get('prompt_tokens',0) for call in calls),
            'output_tokens':sum((call.get('usage') or {}).get('completion_tokens',0) for call in calls),
            'known_micro_cny':sum(call.get('charged_micro_cny',0) for call in calls),
            'unsettled_reserved_micro_cny':sum(call['reserved_micro_cny'] for call in calls
                                               if call['status']!='SETTLED'),
        }
        rows.append({'slot':tag,'started':live.exists(),'generation':generation or None,
                     'delivery_status':delivery.get('status'),'patch_sha256':delivery.get('patch_sha256'),
                     'accounting':accounting if money else None,'wall_seconds':result.get('elapsed_seconds'),
                     'public_checks_executed':sum(row['status']=='EXECUTED' for row in checks),
                     'score_claimed':(score/'CLAIM.json').exists(),
                     'score_status':grade.get('status'),'score_invocations':grade.get('scorer_invocations')})
    print(json.dumps(rows,indent=2,ensure_ascii=False))


if __name__=='__main__':
    main()
