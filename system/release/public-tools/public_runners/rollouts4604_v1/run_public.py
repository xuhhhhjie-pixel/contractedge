"""Public-only complete-source native raw observer. No oracle or semantic verdict."""
import argparse,fcntl,hashlib,importlib.util,json,os,selectors,shutil,subprocess,sys,tarfile,time,uuid
from pathlib import Path
HERE=Path(__file__).resolve().parent
CASE='RW-ARGO-ROLLOUTS-4604'
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def put(p,v):p.write_text(json.dumps(v,indent=2)+'\n')
def local(name):
 p=Path(name)
 if p.is_absolute() or '..' in p.parts:raise ValueError('Unsafe dependency path')
 q=(HERE/p).resolve(strict=True)
 if not q.is_relative_to(HERE):raise ValueError('Dependency outside scorer')
 return q
def module(name,p):
 s=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
def extract(archive,dest):
 dest.mkdir()
 with tarfile.open(archive) as tf:
  seen=set()
  for m in tf.getmembers():
   p=Path(m.name)
   if p.is_absolute() or '..' in p.parts or not (m.isdir() or m.isfile()) or m.name in seen:raise ValueError('Unsafe archive member')
   seen.add(m.name)
  tf.extractall(dest,filter='data')
 dirs=list(dest.iterdir())
 return dirs[0] if len(dirs)==1 and dirs[0].is_dir() else dest
def guard(out,cache_root):
 mem=int(next(x.split()[1] for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024
 disk=shutil.disk_usage(out).free;ramfree=shutil.disk_usage(cache_root).free
 if disk<8*1024**3 or mem<20*1024**3:raise RuntimeError('Resource preflight: disk8GiB/RAM20GiB')
 if cache_root!=out and (subprocess.check_output(['stat','-f','-c','%T',str(cache_root)],text=True).strip()!='tmpfs' or ramfree<3*1024**3):raise RuntimeError('Private cache root must have tmpfs3GiB free')
 return dict(disk_free=disk,memory_available=mem,cache_root_free=ramfree,disk_runtime_floor_bytes=4*1024**3)
def container(out,stage,args,seconds,image):
 token=uuid.uuid4().hex;cidfile=out/(stage+'.cid');cmd=['docker','run','--rm','--pull=never','--cidfile='+str(cidfile),'--label=contractedge.case='+CASE,'--label=contractedge.run-token='+token,'--network=none','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges:true','--cpus=2','--memory=6442450944','--pids-limit=512','--log-driver=json-file','--log-opt=max-size=1m','--log-opt=max-file=1','--tmpfs=/tmp:rw,nosuid,nodev,size=256m']+args
 put(out/(stage+'-command.json'),cmd);start=time.monotonic();reason=None;child=None;files={};counts={'stdout':0,'stderr':0};limits={'stdout':4194304,'stderr':8388608}
 def owned_remove():
  rec={'case_id':CASE,'token':token,'cidfile_present':cidfile.exists()}
  if cidfile.exists():
   cid=cidfile.read_text().strip()
   if len(cid)!=64 or any(c not in '0123456789abcdef' for c in cid):raise RuntimeError('Malformed CID')
   r=subprocess.run(['docker','inspect',cid],capture_output=True,text=True,timeout=30);rec['container_id']=cid
   if r.returncode==0:
    obj=json.loads(r.stdout)[0];labels=obj['Config']['Labels']
    if obj['Id']!=cid or labels.get('contractedge.case')!=CASE or labels.get('contractedge.run-token')!=token:raise RuntimeError('CID ownership mismatch')
    subprocess.run(['docker','rm','-f',cid],check=True,capture_output=True,timeout=30)
   rec['owned_container_absent']=subprocess.run(['docker','inspect',cid],capture_output=True,timeout=30).returncode!=0
   if not rec['owned_container_absent']:raise RuntimeError('Owned container remains')
  put(out/(stage+'-cleanup.json'),rec)
 try:
  child=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE);sel=selectors.DefaultSelector()
  for name in counts:
   stream=getattr(child,name);os.set_blocking(stream.fileno(),False);sel.register(stream,selectors.EVENT_READ,name);files[name]=(out/(stage+'-'+name+'.log')).open('wb')
  while sel.get_map():
   if reason is None:
    if time.monotonic()-start>seconds:reason='TIMEOUT'
    elif shutil.disk_usage(out).free<4*1024**3:reason='RESOURCE_FLOOR'
    if reason:owned_remove();child.terminate()
   for key,_ in sel.select(.5):
    data=os.read(key.fileobj.fileno(),65536);name=key.data
    if not data:sel.unregister(key.fileobj);continue
    remaining=max(0,limits[name]-counts[name]);files[name].write(data[:remaining]);counts[name]+=len(data)
    if counts[name]>limits[name] and reason is None:reason='OUTPUT_LIMIT';owned_remove();child.terminate()
  child.wait(timeout=30)
 finally:
  for f in files.values():f.close()
  owned_remove()
  if child is not None and child.poll() is None:child.kill();child.wait()
 result=dict(exit_code=child.returncode,timed_out=reason=='TIMEOUT',output_limited=reason=='OUTPUT_LIMIT',failure_reason=reason,elapsed_seconds=time.monotonic()-start,command_sha256=sha(out/(stage+'-command.json')),**{n+'_sha256':sha(out/(stage+'-'+n+'.log')) for n in counts})
 put(out/(stage+'-result.json'),result);return result

def main():
 p=argparse.ArgumentParser();p.add_argument('--public-root',type=Path,required=True);p.add_argument('--workspace',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--lock-root',type=Path);p.add_argument('--cache-root',type=Path,default=Path(os.environ.get('XDG_RUNTIME_DIR','/tmp')));p.add_argument('--tools-root',type=Path);p.add_argument('--execute',action='store_true');a=p.parse_args()
 out=a.output.resolve();out.mkdir(parents=True,exist_ok=False);result={'status':'EXECUTION_FAILED','runtime_executed':False,'private_materials_loaded':False,'hidden_semantic_evaluation':'NOT_RUN'};cache=None;lock=None
 try:
  public=a.public_root.resolve(strict=True);rows=[json.loads(l) for l in (public/'manifest.jsonl').read_text().splitlines() if l.strip()];row=next(r for r in rows if r['case_id']==CASE);task=(public/row['task_path']).resolve(strict=True)
  if not task.is_relative_to(public) or sha(task/'manifest.json')!=row['task_manifest_sha256']:raise ValueError('Public task identity')
  manifest=json.loads((task/'manifest.json').read_text());contract=json.loads((task/'execution_contract.json').read_text())
  for name,digest in manifest['file_sha256'].items():
   q=(task/name).resolve(strict=True)
   if not q.is_relative_to(task) or sha(q)!=digest:raise ValueError('Public asset identity')
  record=json.loads((a.workspace/'workspace.json').read_text());original=Path(record['source_root']).resolve(strict=True)
  if record['case_id']!=CASE or record['source_sha256']!=manifest['source_sha256'] or not original.is_relative_to(a.workspace.resolve()):raise ValueError('Workspace source identity')
  if not a.execute:
   result.update(status='PUBLIC_PLAN_VALIDATED',source_sha256=manifest['source_sha256'],task_manifest_sha256=row['task_manifest_sha256']);return 0
  if os.getuid()==0 or not any('rootless' in x for x in json.loads(subprocess.check_output(['docker','info','--format={{json .SecurityOptions}}'],text=True,timeout=30))):raise RuntimeError('Rootless Docker required')
  lock=((a.lock_root or out)/'runtime-calibration-slot.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX);root=a.cache_root.resolve(strict=True);put(out/'resource-guard.json',guard(out,root))
  source=out/'source';shutil.copytree(original,source,ignore=shutil.ignore_patterns('.git'));put(out/'candidate-original-manifest.json',[{'path':str(f.relative_to(source)),'sha256':sha(f)} for f in sorted(source.rglob('*')) if f.is_file()]);shutil.copy2(task/'public-producer/contractedge_observer_test.go',source/'rollout/contractedge_observer_test.go')
  gomod=extract(task/'toolchain/gomod-source-only.tar.gz',out/'modules');cache=root/('rollouts4604-public-gocache-'+uuid.uuid4().hex);cache.mkdir();scratch=out/'scratch';(scratch/'gotmp').mkdir(parents=True);artifacts=out/'artifacts';artifacts.mkdir();raw=out/'raw';raw.mkdir();image=contract['runtime_image']
  result.update(source_sha256=manifest['source_sha256'],task_manifest_sha256=row['task_manifest_sha256'],candidate_original_manifest_sha256=sha(out/'candidate-original-manifest.json'),observer_sha256=sha(task/'public-producer/contractedge_observer_test.go'),image=image,compiler_cache='fresh empty; no private seed')
  build=container(out,'build',['-v',str(source)+':/source:ro','-v',str(gomod)+':/gomod:ro','-v',str(cache)+':/run/gocache:rw','-v',str(scratch)+':/scratch:rw','-v',str(artifacts)+':/artifacts:rw','-e','GOTOOLCHAIN=local','-e','CGO_ENABLED=0','-e','GOMAXPROCS=2','-e','GOMODCACHE=/gomod','-e','GOCACHE=/run/gocache','-e','GOTMPDIR=/scratch/gotmp','-e','GOPROXY=off','-e','GOSUMDB=off','-w','/source',image,*contract['native_compile_command']],1800,image)
  if build['exit_code'] or build['failure_reason']:raise RuntimeError('Native build failed')
  binary=artifacts/'observer.test';observe=container(out,'observe',['-v',str(binary)+':/observer.test:ro','-v',str(task/'inputs')+':/native:ro','-v',str(raw)+':/raw:rw','-e','CONTRACTEDGE_NATIVE_INPUT_DIR=/native','-e','CONTRACTEDGE_RAW_DIR=/raw',image,*contract['native_observe_command']],60,image)
  if observe['exit_code'] or observe['failure_reason']:raise RuntimeError('Native raw observer failed')
  records={f.name:sha(f) for f in raw.glob('*.json')}
  if len(records)!=6:raise ValueError('Expected six raw records')
  result.update(status='EXECUTION_PASS',runtime_executed=True,binary_sha256=sha(binary),raw_files_sha256=records)
 except Exception as exc:result.update(failure_type=type(exc).__name__,failure=str(exc))
 finally:
  if cache and cache.exists():shutil.rmtree(cache)
  if (out/'scratch').exists():shutil.rmtree(out/'scratch')
  if lock:lock.close()
  put(out/'public_execution.json',result)
 print(json.dumps(result));return 0 if result['status']=='EXECUTION_PASS' else 1
if __name__=='__main__':raise SystemExit(main())
