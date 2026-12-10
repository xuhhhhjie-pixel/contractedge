"""One method-side entry for generic and dedicated public raw observations."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import yaml

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--public-root',type=Path,required=True)
    p.add_argument('--workspace',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--tools-root',type=Path,default=Path(__file__).resolve().parent)
    p.add_argument('--lock-root',type=Path)
    p.add_argument('--kubebuilder-product', action='store_true')
    p.add_argument('--execute',action='store_true',help='Without this flag validate the route only')
    a=p.parse_args();public=a.public_root.resolve(strict=True);tools=a.tools_root.resolve(strict=True)
    workspace=a.workspace.resolve(strict=True);record=json.loads((workspace/'workspace.json').read_text())
    rows=[json.loads(x) for x in (public/'manifest.jsonl').read_text().splitlines() if x.strip()]
    selected=[r for r in rows if r['case_id']==record['case_id']]
    if len(selected)!=1:raise ValueError('Workspace case is outside public selection')
    row=selected[0];task=(public/row['task_path']).resolve(strict=True)
    if not task.is_relative_to(public) or sha(task/'manifest.json')!=row['task_manifest_sha256']:raise ValueError('Task identity mismatch')
    if row['source_sha256']!=record['source_sha256']:raise ValueError('Workspace source identity mismatch')
    t=yaml.safe_load((task/'task.yaml').read_text())
    runner=t.get('public_self_check_runner')
    if runner:
        relative=Path(runner)
        if relative.parts[:2]!=('tools','public_runners'):raise ValueError('Invalid dedicated runner path')
        entry=(tools/Path(*relative.parts[1:])).resolve(strict=True)
        if not entry.is_relative_to(tools/'public_runners'):raise ValueError('Dedicated runner escapes tool root')
        pin=json.loads((entry.parent/'manifest.json').read_text())
        if pin['case_id']!=row['case_id'] or pin['entry']!=entry.name:raise ValueError('Runner case mismatch')
        for name,digest in pin['files_sha256'].items():
            path=(entry.parent/name).resolve(strict=True)
            if not path.is_relative_to(entry.parent) or sha(path)!=digest:raise ValueError('Runner file identity mismatch')
        for name,digest in pin.get('shared_tools_sha256',{}).items():
            path=(tools/name).resolve(strict=True)
            if not path.is_relative_to(tools) or sha(path)!=digest:raise ValueError('Shared runtime tool identity mismatch')
        command=[sys.executable,str(entry),'--workspace',str(workspace),'--output',str(a.output.resolve())]
        if row['case_id'] in {'RW-HAPROXY-0D540394','RW-HAPROXY-REDIRECT-QS-001','RW-HAPROXY-HASH-NUMERIC-001'}:command+=['--fixture','both']
        elif row['case_id']=='RW-OPENCLAW-111511':
            # This qualified runner discovers all public inputs from workspace.
            pass
        else:command+=['--public-root',str(public),'--tools-root',str(tools),'--execute']
    else:
        if not (task/'environment.json').is_file():raise ValueError('No qualified public execution entry')
        command=[sys.executable,str(tools/'run_public_case.py'),'--workspace',str(workspace),'--output',str(a.output.resolve())]
    if a.kubebuilder_product:
        if runner:
            raise ValueError('The product check requires the registered generic build')
        command.append('--kubebuilder-product')
    if not a.execute:
        print(json.dumps({'case_id':row['case_id'],'status':'PUBLIC_ROUTE_VALIDATED','argv':command,
                          'runtime_executed':False,'hidden_semantic_evaluation':'NOT_RUN'},ensure_ascii=False));return 0
    # Hold one host-side compilation slot around the whole native invocation.
    # Child runners use output-local locks, so no nested acquisition of this
    # same shared lock can deadlock the dispatcher.
    lock_root=a.lock_root.resolve() if a.lock_root else workspace.parent/'contractedge-locks'
    lock_root.mkdir(parents=True,exist_ok=True)
    with (lock_root/'runtime-calibration-slot.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return subprocess.run(command,cwd=tools.parent).returncode

if __name__=='__main__':raise SystemExit(main())
