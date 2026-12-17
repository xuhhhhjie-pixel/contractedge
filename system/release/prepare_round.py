"""Prepare and check an ordered ordinary or comparison round without model access or funding."""
import argparse
import json

import os
from pathlib import Path
import subprocess
import sys

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import frozen_scratch
from contractedge.graph_repair.harness import investigation, public_feedback, ordinary_batch, post_edit_public_pair, rerun_standard
import research_selection
from live import HERE, SYSTEM, private, verified_plan, write
from round_guard import INDEX, baseline_series, ordered_round, unit_batch

LIVE = HERE/'live.py'
SCORE = HERE/'score_admin.py'


def invoke(argv, records, label, *, env=None):
    write(records/f'{label}.argv.json', argv)
    result = subprocess.run(argv, env=env, cwd=SYSTEM, capture_output=True, timeout=480)
    write(records/f'{label}.stdout', result.stdout)
    write(records/f'{label}.stderr', result.stderr)
    write(records/f'{label}.exit.json', {'exit_code': result.returncode})
    return result


def assemble(selection, root, assets, admin):
    root.mkdir(mode=0o700)
    records = root/'preparation'
    records.mkdir(mode=0o700)
    scratch = root/'scratch'
    scratch.mkdir(mode=0o700)
    data = json.loads(selection.read_bytes())
    delivery_policy = data.get('delivery_policy')
    mode = data.get('mode', 'pairs')
    if mode not in ('pairs', ordinary_batch.BASELINE_MODE, ordinary_batch.RESEARCH_MODE, post_edit_public_pair.MODE):
        raise ValueError('Unknown ordered comparison mode')
    if mode == ordinary_batch.RESEARCH_MODE:
        data = research_selection.read(selection)
        research_selection.validate(data)
    elif research_selection.FIELD in data:
        raise ValueError('Per-case options require a research-only selection')
    series = baseline_series(data, mode)
    standard = rerun_standard.selection_enabled(data)
    locator = data.get(post_edit_public_pair.LOCATOR_FIELD)
    product = data.get('public_product_check')
    post_edit_public_pair.selection_call_limit(data)
    if (product is not None or post_edit_public_pair.READ_PRESENTATION_FIELD in data) and mode != post_edit_public_pair.MODE:
        raise ValueError('The product check requires its ordered research comparison')
    research_options = {key: data[key] for key in
                        ('research_public_dependency_locator', 'research_post_edit_public_validation',
                         investigation.FIELD, public_feedback.FIELD) if key in data}
    if public_feedback.FIELD in data and data[public_feedback.FIELD] not in public_feedback.VERSIONS:
        raise ValueError('Invalid research public feedback version')
    if investigation.FIELD in data and data[investigation.FIELD] not in investigation.VERSIONS:
        raise ValueError('Invalid research investigation version')
    if research_options and (mode not in ('pairs', ordinary_batch.RESEARCH_MODE)
                             or locator is not None or any(v is None for v in research_options.values())):
        raise ValueError('Research-only options require a fresh ordinary/research selection')
    if mode == ordinary_batch.BASELINE_MODE and (
            locator is not None or any(item['arm_order'] != [
                {'case': case, 'arm': 'BASELINE'} for case in item['case_order']
            ] for item in data['units'])):
        raise ValueError('Baseline mode accepts only ordinary arms in the declared case order')
    if mode == post_edit_public_pair.MODE:
        marker = post_edit_public_pair.selection_policy(data)
        expected = [
            ([cid], [{'case': cid, 'arm': arm} for arm in arms])
            for cid, arms in post_edit_public_pair.registered_case_order(marker).items()
        ]
        actual = [(item['case_order'], item['arm_order']) for item in data['units']]
        if actual != expected:
            raise ValueError('Post-edit validation must use its registered case and arm order')
    write(root/'SELECTION.json', selection.read_bytes())
    entries = []
    for number, item in enumerate(data['units'],1):
        if item['planning_unit'] != number:
            raise ValueError('Selected study units must be in original contiguous order')
        batch = unit_batch(root, number)
        batch.parent.mkdir(mode=0o700)
        work = scratch/f'unit-{number:02d}'
        work.mkdir(mode=0o700)
        command = [sys.executable, str(LIVE), 'prepare', '--root', str(assets), '--admin', str(admin),
                   '--batch', str(batch), '--seed', str(item['planning_seed_only']),
                   '--scratch-root', str(work), '--round-root', str(root),'--round-unit',str(number)]
        if mode in (ordinary_batch.BASELINE_MODE, ordinary_batch.RESEARCH_MODE):
            command.extend(['--mode', mode])
            if standard:
                command.extend(['--standard', rerun_standard.VERSION])
        if mode == post_edit_public_pair.MODE:
            command.extend(['--mode', mode, '--preregistration', str(root/'SELECTION.json')])
        if product is not None:
            command.extend(['--public-product-check', product])
        if locator is not None:
            command.extend(['--public-dependency-locator', locator])
        for key, value in research_options.items():
            command.extend(['--' + key.replace('_', '-'), value])
        if delivery_policy:
            command.extend(['--delivery-policy',delivery_policy])
        for case in item['case_order']:
            command.extend(['--case',case])
        result = invoke(command, records, f'unit-{number:02d}.prepare',
                        env=frozen_scratch.environment(work,os.environ))
        if result.returncode:
            raise ValueError(f'Unit {number} prepare refused; see preparation receipts')
        order = [f"{row['case']}.{row['arm']}" for row in item['arm_order']]
        entries.append((batch,file_sha(batch/'freeze.json'),order))

    commit = subprocess.check_output(['git','-C',str(SYSTEM),'rev-parse','HEAD'],text=True).strip()
    round_manifest = ordered_round(root,entries,file_sha(root/'SELECTION.json'),commit,delivery_policy=delivery_policy,mode=mode)
    write(root/INDEX,round_manifest)
    round_sha = file_sha(root/INDEX)
    index=[]
    for number,(batch,freeze,order) in enumerate(entries,1):
        plan,_=verified_plan(batch,freeze,order[0])
        env=frozen_scratch.environment(plan['scratch_root'],os.environ)
        slot_summary=[]
        for slot in order:
            describe = [sys.executable,str(SCORE),'--batch',str(batch),'--freeze',freeze,'--slot',slot,'--describe']
            receipt = invoke(describe,records,f'unit-{number:02d}.{slot}.describe',env=env)
            if receipt.returncode or json.loads(receipt.stdout.splitlines()[-1])['score_invocations'] != 0:
                raise ValueError(f'Unverified administrator scoring materials for {slot}')
            slot_summary.append({'slot':slot,'admin_describe':str(records/f'unit-{number:02d}.{slot}.describe.stdout'),
                                 'frozen_live_controller_argv':plan['slots'][slot]['argv']})
        check = [sys.executable,str(LIVE),'preflight','--batch',str(batch),'--freeze',freeze,'--slot',order[0],
                 '--round-sha256',round_sha]
        result=invoke(check,records,f'unit-{number:02d}.preflight',env=env)
        waiting_batch = bool(number == 1 and series and result.returncode and any(
            f'BaselinePredecessorPending: Baseline batch predecessor {pos} is awaiting unit '.encode() in result.stderr
            for pos in range(1, series['batch'])))
        if number == 1 and not waiting_batch and (result.returncode or json.loads(result.stdout.splitlines()[-1])['status']!='PASS'):
            raise ValueError('First unit did not pass formal no-transmission preflight')
        if number > 1 and (result.returncode == 0 or b'Round predecessor 1 did not close cleanly' not in result.stderr):
            raise ValueError(f'Unit {number} did not enforce its missing real predecessor')
        index.append({'number':number,'path':str(batch/'freeze.json'),'sha256':freeze,'order':order,
                      'scratch_environment':dict.fromkeys(frozen_scratch.VARIABLES,plan['scratch_root']),
                      'preflight_argv':check,'preflight_state':('WAITING_FOR_REAL_BATCH_PREDECESSOR' if waiting_batch else
                                         'PASS' if number==1 else 'WAITING_FOR_REAL_PREDECESSOR'),
                      'slots':slot_summary, 'supervised_wrapper_argv_template':[
                      sys.executable,str(HERE/'run_pair.py'),'--lock',str(batch.parent/'EXECUTION_LOCK.json'),
                      '--lock-sha256','<future unit lock digest>','--provider','<approved provider configuration>']})
    write(root/'ENTRIES.json', {'round_sha256':round_sha,'units':index})
    write(root/'AUTHORIZATION_REQUEST.draft.json',{'status':'DRAFT_NOT_AUTHORIZED','round_sha256':round_sha,
          'system_commit':commit,'dataset':round_manifest['dataset'],'limits':round_manifest['limits'],
          'unit_freezes':[x['sha256'] for x in index],
          'scope':'One fresh Live for each listed arm and at most one independent score per legitimately sealed final patch.'})
    print(round_sha)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for arg in ('selection','output','root','admin'):
        cli.add_argument('--'+arg,type=Path,required=True)
    args=cli.parse_args()
    assemble(private(args.selection),private(args.output),private(args.root),private(args.admin))


if __name__=='__main__':
    main()
