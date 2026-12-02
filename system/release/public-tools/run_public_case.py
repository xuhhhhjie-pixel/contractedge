"""Run declared public scenarios. Execution success is not hidden semantic success."""
import argparse,json,os,pathlib,tempfile
from scorer.executor import safe_extract_archive,run_container_bounded
from scorer.isolation import build_candidate_docker_argv,build_writable_mount_cleanup_docker_argv
from scorer.model import Adapter
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--workspace',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);a=p.parse_args()
 root=a.workspace.resolve(strict=True);record=json.loads((root/'workspace.json').read_text());source=pathlib.Path(record['source_root']).resolve(strict=True);inputs=pathlib.Path(record['inputs_root']).resolve(strict=True)
 if not source.is_relative_to(root) or not inputs.is_relative_to(root):raise ValueError('Workspace paths escape their root')
 config=json.loads((inputs/'environment.json').read_text());image,digest=config['runtime_image'].rsplit('@',1)
 runtime=Adapter(case_id=record['case_id'],patchable_paths=(),forbidden_paths=(),image=image,image_digest=digest,resources=config['resources'],timeout_seconds=config['timeout_seconds'])
 output=a.output.resolve(strict=False);output.mkdir(parents=True,exist_ok=False);results=[]
 with tempfile.TemporaryDirectory(prefix='contractedge-public-run-') as tmp:
  mounts=[];writable=[]
  for i,m in enumerate(config.get('public_mounts',[])):
   path=(inputs/m['archive']).resolve(strict=True)
   if not path.is_relative_to(inputs):raise ValueError('Public mount archive escapes inputs')
   extracted=safe_extract_archive(path,pathlib.Path(tmp)/str(i),m['sha256'])
   if m.get('writable'):
    for item in [extracted,*extracted.rglob('*')]:
     if item.is_dir():item.chmod(0o777)
     elif item.is_file() and not item.is_symlink():item.chmod(0o777 if item.stat().st_mode&0o111 else 0o666)
    writable.append((extracted,m['target']))
   else:mounts.append((extracted,m['target']))
  for scenario in config['scenarios']:
   name=scenario['name']
   if not name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-' for c in name):raise ValueError('Unsafe scenario name')
   argv=build_candidate_docker_argv(runtime,source,scenario['argv'],uid=os.getuid(),gid=os.getgid(),readonly_mounts=mounts,writable_mounts=writable)
   run=run_container_bounded(argv,runtime.timeout_seconds,pathlib.Path.cwd(),max_stdout_bytes=8*1024*1024)
   (output/(name+'.stdout')).write_text(run.stdout);(output/(name+'.stderr')).write_text(run.stderr)
   for mount,target in writable:
    cleanup=build_writable_mount_cleanup_docker_argv(runtime,mount,target,uid=os.getuid(),gid=os.getgid());r=run_container_bounded(cleanup,120,pathlib.Path.cwd(),max_stdout_bytes=4096)
    if r.returncode:raise RuntimeError('Public writable dependency cleanup failed')
   results.append({'scenario':name,'exit_code':run.returncode,'elapsed_seconds':run.elapsed_seconds,'timed_out':run.timed_out,'output_limited':run.output_limited})
 result={'case_id':record['case_id'],'status':'EXECUTION_PASS' if all(r['exit_code']==0 and not r['timed_out'] and not r['output_limited'] for r in results) else 'EXECUTION_FAILED','hidden_semantic_evaluation':'NOT_RUN','private_materials_loaded':False,'scenarios':results}
 (output/'public_execution.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result));return 0 if result['status']=='EXECUTION_PASS' else 1
if __name__=='__main__':raise SystemExit(main())
