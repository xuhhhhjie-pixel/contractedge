"""Run declared public scenarios. Execution success is not hidden semantic success."""
import argparse,json,os,pathlib,shutil,tempfile
from contractedge.dataset.benchmark import file_sha
from contractedge.execution import kubebuilder_product, published_build_compat, published_helm, rebuilt_public
from scorer.executor import safe_extract_archive,run_container_bounded
from scorer.isolation import build_candidate_docker_argv,build_writable_mount_cleanup_docker_argv,prepare_readonly_mountpoints
from scorer.model import Adapter
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--workspace',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);p.add_argument('--kubebuilder-product',action='store_true');a=p.parse_args()
 root=a.workspace.resolve(strict=True);record=json.loads((root/'workspace.json').read_text());source=pathlib.Path(record['source_root']).resolve(strict=True);inputs=pathlib.Path(record['inputs_root']).resolve(strict=True)
 if not source.is_relative_to(root) or not inputs.is_relative_to(root):raise ValueError('Workspace paths escape their root')
 env=inputs/'environment.json';original=json.loads(env.read_text())
 if a.kubebuilder_product:
  kubebuilder_product.verify_assets(record['case_id'],record['source_sha256'],inputs)
 config=published_build_compat.legacy_build(record['case_id'],original,env);image,digest=config['runtime_image'].rsplit('@',1)
 build_environment=published_build_compat.build_environment(record['case_id'],env)
 helm_image=None
 if record.get('public_helm_run') is True:
  published_helm.validate(config)
  helm_image=published_helm.image_reference(config['runtime_image'])
 runtime=Adapter(case_id=record['case_id'],patchable_paths=(),forbidden_paths=(),image=image,image_digest=digest,resources=config['resources'],timeout_seconds=config['timeout_seconds'])
 output=a.output.resolve(strict=False);output.mkdir(parents=True,exist_ok=False);results=[];product=None
 with tempfile.TemporaryDirectory(prefix='contractedge-public-run-') as tmp:
  mounts=[];writable=[]
  rebuilt=config.get('rebuilt_public_projection')=='v1'
  measurement=rebuilt and config['scenarios'][0]['argv'][1]==f'{rebuilt_public.MEASUREMENT}/entry.sh'
  if measurement:
   mounts.append(((inputs/'measurement').resolve(strict=True),rebuilt_public.MEASUREMENT))
  if config is not original:
   published=pathlib.Path(tmp)/'published'
   published.mkdir()
   for name,digest in [('build.sh',published_build_compat.BUILD_SHA256),
                       ('module-seed.tar.gz',original['dependency_archive_sha256'])]:
    path=(inputs/name).resolve(strict=True)
    if not path.is_relative_to(inputs) or file_sha(path)!=digest:raise ValueError('Legacy public build asset differs')
    shutil.copy2(path,published/name)
   mounts.append((published,published_build_compat.ASSET_MOUNT))
  for i,m in enumerate(config.get('public_mounts',[])):
   path=(inputs/m['archive']).resolve(strict=True)
   if not path.is_relative_to(inputs):raise ValueError('Public mount archive escapes inputs')
   extracted=safe_extract_archive(path,pathlib.Path(tmp)/str(i),m['sha256'])
   supplement=inputs/'dependencies/locked-supplement.tar.gz'
   if rebuilt and m['target']==f'{rebuilt_public.DEPENDENCY_ROOT}/gomod' and config['supplement_sha256']:
    extra=safe_extract_archive(supplement,pathlib.Path(tmp)/'locked-supplement',config['supplement_sha256'])
    rebuilt_public.merge_locked_module_tree(extra,extracted)
   if m.get('writable'):
    for item in [extracted,*extracted.rglob('*')]:
     if item.is_dir():item.chmod(0o777)
     elif item.is_file() and not item.is_symlink():item.chmod(0o777 if item.stat().st_mode&0o111 else 0o666)
    writable.append((extracted,m['target']))
   else:mounts.append((extracted,m['target']))
  for scenario in config['scenarios']:
   name=scenario['name']
   if not name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-' for c in name):raise ValueError('Unsafe scenario name')
   readonly=rebuilt or bool(build_environment)
   if readonly:
    prepare_readonly_mountpoints(source,[target for _,target in mounts])
   command=scenario['argv']
   if a.kubebuilder_product:
    if name != kubebuilder_product.SCENARIO or len(config['scenarios']) != 1:
     raise ValueError('Unregistered underlying product build')
    driver=pathlib.Path(__file__).with_name('kubebuilder-product-v1')
    mounts.extend([(driver,'/opt/ce-product'),(inputs/'inputs/install.yaml','/opt/ce-install.yaml')])
    command=['sh','/opt/ce-product/run.sh']
   argv=build_candidate_docker_argv(runtime,source,command,uid=os.getuid(),gid=os.getgid(),readonly_mounts=mounts,writable_mounts=writable,readonly_source=readonly)
   argv[2:2]=build_environment
   if helm_image is not None:
    argv[-len(scenario['argv'])-1]=helm_image
   if measurement:
    argv[2:2]=['--tmpfs',f'/ce-build-cache:rw,exec,nosuid,nodev,size=2147483648,uid={os.getuid()},gid={os.getgid()}']
   run=run_container_bounded(argv,runtime.timeout_seconds,pathlib.Path.cwd(),max_stdout_bytes=8*1024*1024)
   if a.kubebuilder_product:
    product_dir=output/'product'
    product_dir.mkdir()
    (product_dir/'stage-stream.txt').write_text(run.stdout)
    try:
     if run.returncode or run.timed_out or run.output_limited:
      raise ValueError('Product tool invocation did not finish normally')
     product=kubebuilder_product.evaluate(run.stdout,product_dir)
    except ValueError as exc:
     product={'check_id':kubebuilder_product.VERSION,'status':'INFRA_ERROR',
              'stages':{key:{'status':'UNOBSERVED'} for key in kubebuilder_product.STAGES},
              'reason':str(exc),'independent_semantic_evaluation':'NOT_RUN'}
    (output/(name+'.stdout')).write_text(json.dumps(product)+'\n')
   else:
    (output/(name+'.stdout')).write_text(run.stdout)
   (output/(name+'.stderr')).write_text(run.stderr)
   for mount,target in writable:
    cleanup=build_writable_mount_cleanup_docker_argv(runtime,mount,target,uid=os.getuid(),gid=os.getgid());r=run_container_bounded(cleanup,120,pathlib.Path.cwd(),max_stdout_bytes=4096)
    if r.returncode:raise RuntimeError('Public writable dependency cleanup failed')
   results.append({'scenario':name,'exit_code':run.returncode,'elapsed_seconds':run.elapsed_seconds,'timed_out':run.timed_out,'output_limited':run.output_limited})
 result={'case_id':record['case_id'],'status':'EXECUTION_PASS' if all(r['exit_code']==0 and not r['timed_out'] and not r['output_limited'] for r in results) else 'EXECUTION_FAILED','hidden_semantic_evaluation':'NOT_RUN','private_materials_loaded':False,'scenarios':results}
 if product is not None:
  result.update(status=product['status'], product_check=product)
 if helm_image is not None:
  result['published_helm_image']={'published_reference':config['runtime_image'],'executed_reference':helm_image,
                                  'image_id':digest,'cpus':runtime.resources['cpus']}
 (output/'public_execution.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result));return 0 if result['status']=='EXECUTION_PASS' else 1
if __name__=='__main__':raise SystemExit(main())
