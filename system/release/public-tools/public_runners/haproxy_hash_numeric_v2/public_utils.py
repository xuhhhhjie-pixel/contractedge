import pathlib,sys,json,hashlib,uuid,time,fcntl,shutil
P=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(P/'vendor'))
from scorer.executor import run_container_bounded
CASE='RW-HAPROXY-HASH-NUMERIC-001'
BUILDER='sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d'
RUNTIME='sha256:2e32f7d302adc1c37428355c1e646897c0c53f4fd60b6a551245fb90ee129f91'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def tree(root):
 return {str(p.relative_to(root)):('symlink:'+str(p.readlink()) if p.is_symlink() else sha(p)) for p in sorted(root.rglob('*')) if p.is_file() or p.is_symlink()}
def tree_digest(d):return hashlib.sha256(json.dumps(d,sort_keys=True).encode()).hexdigest()
class InfrastructureError(RuntimeError):pass
class Host:
 def __init__(self,out):self.out=out;self.commands=[];self.cleanup=[];self.token=uuid.uuid4().hex;self.lock=None
 def bounded(self,argv,stage,timeout=30,limit=2097152):
  result=run_container_bounded(argv,timeout,self.out,max_stdout_bytes=limit,max_stderr_bytes=1048576)
  stdout=self.out/(stage+'.stdout');stderr=self.out/(stage+'.stderr');stdout.write_text(result.stdout);stderr.write_text(result.stderr)
  self.commands.append({'stage':stage,'argv':list(argv),'returncode':result.returncode,'timed_out':result.timed_out,'output_limited':result.output_limited,'stdout_sha256':sha(stdout),'stderr_sha256':sha(stderr)})
  if result.timed_out or result.output_limited:raise InfrastructureError(stage+' exceeded bounded execution')
  return result
 def acquire(self,lock_path):
  lock_path.parent.mkdir(parents=True,exist_ok=True)
  self.lock=lock_path.open('a+');fcntl.flock(self.lock,fcntl.LOCK_EX)
  disk=shutil.disk_usage(self.out).free;ram=int(next(x.split()[1] for x in pathlib.Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024
  self.guard={'disk_bytes':disk,'ram_bytes':ram,'time':time.time()}
  if disk<4*1024**3 or ram<8*1024**3:raise InfrastructureError('Resource guard failed')
  r=self.bounded(['docker','info','--format','{{json .SecurityOptions}}'],'docker-security')
  if r.returncode or not any('rootless' in x for x in json.loads(r.stdout)):raise InfrastructureError('Rootless Docker required')
 def release(self):
  if self.lock:fcntl.flock(self.lock,fcntl.LOCK_UN);self.lock.close();self.lock=None
 def cleanup_cid(self,cidfile,stage):
  if not cidfile.exists():self.cleanup.append({'stage':stage,'cid_created':False});return
  cid=cidfile.read_text().strip()
  if len(cid)!=64 or any(c not in '0123456789abcdef' for c in cid):raise InfrastructureError('Malformed CID file')
  r=self.bounded(['docker','container','inspect',cid],stage+'-inspect')
  if r.returncode:
   if 'no such object' not in r.stderr.lower() and 'no such container' not in r.stderr.lower():raise InfrastructureError('Docker inspect failed during owned cleanup')
   self.cleanup.append({'stage':stage,'cid':cid,'absent':True});return
  info=json.loads(r.stdout)[0];labels=info.get('Config',{}).get('Labels',{}) or {}
  if info.get('Id')!=cid or labels.get('contractedge.case')!=CASE or labels.get('contractedge.token')!=self.token:raise InfrastructureError('Refusing cleanup: CID ownership mismatch')
  removed=self.bounded(['docker','rm','-f',cid],stage+'-cleanup');q=self.bounded(['docker','container','inspect',cid],stage+'-absence')
  self.cleanup.append({'stage':stage,'cid':cid,'case_id':CASE,'token':self.token,'labels_verified':True,'remove_exit':removed.returncode,'absent':q.returncode!=0})
  if q.returncode==0:raise InfrastructureError('Owned CID remains after cleanup')
  if 'no such object' not in q.stderr.lower() and 'no such container' not in q.stderr.lower():raise InfrastructureError('Cannot establish owned CID absence')
 def container(self,image,arguments,mounts,stage,timeout=30,workdir=None):
  cid=self.out/(stage+'.cid');argv=['docker','run','--cidfile',str(cid),'--label','contractedge.case='+CASE,'--label','contractedge.token='+self.token,'--pull=never','--network=none','--cpus=2','--memory=6g','--pids-limit=256','--cap-drop=ALL','--security-opt=no-new-privileges','--read-only','--tmpfs','/tmp:rw,size=64m,mode=1777']
  for source,target,mode in mounts:argv+=['-v',str(source)+':'+target+':'+mode]
  if workdir:argv+=['-w',workdir]
  argv+=[image,*arguments]
  try:return self.bounded(argv,stage,timeout,8388608 if stage=='candidate-build' else 2097152)
  finally:self.cleanup_cid(cid,stage)
def native_inputs(cm_path,destination):
 destination.mkdir();data=cm_path.read_bytes();(destination/'configmap.json').write_bytes(data);cm=json.loads(data)
 for key,value in cm['data'].items():(destination/key).write_text(value)
 return data
