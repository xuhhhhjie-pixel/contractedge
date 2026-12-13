"""Bind administrator-supplied immutable scoring roots without running a score."""
import argparse
import os
from pathlib import Path
import sys

from contractedge.dataset.benchmark import confined, file_sha
from contractedge.graph_repair.harness import native_score_result
from contractedge.graph_repair.harness.ordinary_batch import verify_scoring_assets
from assets import HERE, read
from benchmark_index import SCORE_LOCK
from live import private, write
from score_time_envelope import CASE as EXTENDED_SCORE_CASE, validate_registration


def indexed_asset(paths_by_digest, expected):
    matches = [path for path, digest in paths_by_digest.items() if digest == expected]
    if len(matches) != 1:
        raise ValueError('The registered digest must name a unique administrator asset')
    return matches[0]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    registered = read(HERE/'cases.json')
    registered.update(read(SCORE_LOCK))
    cli.add_argument('--case',choices=registered,required=True)
    for name in ('evaluation','tools','admin'):
        cli.add_argument('--'+name,type=Path,required=True)
    args=cli.parse_args()
    cfg=registered[args.case]
    lock=cfg['score_admin_lock']
    if lock.get('result_contract',native_score_result.CONTRACT) not in native_score_result.SUPPORTED_CONTRACTS:
        raise ValueError('The lock declares an unsupported score result contract')
    evaluation,tools,admin=(private(getattr(args,key)) for key in ('evaluation','tools','admin'))
    files={}
    paths={}
    for group,root in (('evaluation',evaluation),('tools',tools)):
        names={name:confined(root,name) for name in lock[group]}
        for name,path in names.items():
            digest=lock[group][name]
            if file_sha(path)!=digest:
                raise ValueError(f'Restricted scoring asset changed: {group}/{name}')
            files[str(path)]=digest
        paths[group]=names
    evaluation_assets = {path: files[str(path)] for path in paths['evaluation'].values()}
    broken=str(indexed_asset(evaluation_assets,cfg['score_public_identity']['broken-source.tar.gz']))
    adapter=str(indexed_asset(evaluation_assets,cfg['score_identity']['adapter_sha256']))
    argv=[sys.executable,str(paths['tools'][lock['entry']]),'--evaluation-root',str(evaluation),'--case-id',
          args.case,'--patch','<sealed-patch>','--output','<private-score-output>']
    timeout = lock.get('scorer_timeout_seconds')
    if timeout is not None and (type(timeout) is not int or timeout < 900
                                or (timeout > 3600 and args.case != EXTENDED_SCORE_CASE)):
        raise ValueError('Invalid registered scorer timeout')
    if timeout is not None and timeout > 3600:
        validate_registration(args.case, timeout, adapter, cfg['score_identity']['adapter_sha256'],
                              files, cfg['score_images'])
    binding={'case_id':args.case,'release':cfg['score_published_release'],
             'files':files,'images':cfg['score_images'],**cfg['score_identity'],
             'adapter_path':adapter,'broken':{'path':broken,'sha256':files[broken]},
             'runtime':{'non_root_uid_gid':[os.getuid(),os.getgid()],
                         **{k:lock[k] for k in ('source_mount_mode','runtime_resources')}},
             'sample':lock['sample'],'argv_template':argv,
             **({'score_timeout_seconds':timeout} if timeout is not None else {}),
             **({'result_contract':lock['result_contract']} if 'result_contract' in lock else {})}
    if os.getuid()==0:
        raise ValueError('Use the unprivileged local rootless launcher account')
    verify_scoring_assets([{'score_assets':binding}])
    admin.mkdir(mode=0o700,parents=True,exist_ok=True)
    write(admin/f'{args.case}.json',binding)


if __name__=='__main__':
    main()
