"""Build edited whole HAProxy source and return public native observations only."""
import argparse,pathlib,json,hashlib,shutil,sys,time,signal,fnmatch
from public_utils import Host,InfrastructureError,BUILDER,RUNTIME,CASE,sha,tree_digest,native_inputs
D=pathlib.Path(__file__).resolve().parent
SOURCE_SHA='03c2f39ca9ec92bcfe0408990a0ae1b995fe92fd94213533b6482a2794201dc5'
PINS={'control.configmap.json': '2c7c4b599032088861cc3753156dbc2c754dc5eaa81d7a05262142881c2f4afe', 'raw-observer.py': 'bff5f903e6c1fae16e078a7b05a16a952bb9678c6a5c97eee9bd686aaaf4b0c6', 'trigger.configmap.json': '0eb9b906b88be99bb28157aa7c839ec215c9e3ebe4db21933bacaaa11eeffb97', 'whole-broken-identity.json': 'e72b4a30a29c6581f122b363ff2e007a5b0dce0541bad388e8710fe3fce62465'}
def snapshot(root):
 data={}
 for f in sorted(root.rglob('*')):
  rel=f.relative_to(root)
  if '.git' in rel.parts:continue
  if f.is_symlink():data[str(rel)]='symlink:'+str(f.readlink())
  elif f.is_file():data[str(rel)]=sha(f)
 return data
def production(path):
 return (fnmatch.fnmatchcase(path,'src/*.c') or fnmatch.fnmatchcase(path,'include/*.h')) and not any(fnmatch.fnmatchcase(path,p) for p in ['**/tests/**','**/test/**','**/*_test.c','**/*_test.h'])
def inside(root,text):
 path=pathlib.Path(text);path=(root/path).resolve(strict=True) if not path.is_absolute() else path.resolve(strict=True)
 if not path.is_relative_to(root):raise ValueError('Prepared source/inputs escape workspace')
 return path
def interrupted(signum,frame):raise KeyboardInterrupt('Signal '+str(signum))
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--workspace',required=True,type=pathlib.Path);parser.add_argument('--output',required=True,type=pathlib.Path);parser.add_argument('--fixture',choices=['both','trigger','control'],default='both');parser.add_argument('--lock-root',type=pathlib.Path,help='Optional shared primary-lock directory; otherwise lock is local to this output')
a=parser.parse_args();workspace=a.workspace.resolve(strict=True);output=a.output.resolve()
if output.is_relative_to(workspace) or workspace.is_relative_to(output):raise SystemExit('Workspace and output must be disjoint')
if any(',' in str(p) or '\n' in str(p) or ':' in str(p) for p in [workspace,output]):raise SystemExit('Unsupported bind mount path delimiter')
output.mkdir(parents=True,exist_ok=False);host=Host(output);report={'case_id':CASE,'status':'INFRA_ERROR','hidden_semantic_evaluation':'NOT_RUN','private_materials_loaded':False,'runtime_executed':False,'started_time':time.time(),'builder_image':BUILDER,'runtime_image':RUNTIME,'selected_fixture':a.fixture}
for sig in [signal.SIGTERM,signal.SIGINT]:signal.signal(sig,interrupted)
try:
 manifest=json.loads((D/'manifest.json').read_text())
 for name,digest in manifest['files_sha256'].items():
  if sha(D/name)!=digest:raise InfrastructureError('Public runner asset changed: '+name)
 report['public_runner_manifest_sha256']=sha(D/'manifest.json');meta=json.loads((workspace/'workspace.json').read_text())
 if meta.get('case_id')!=CASE or meta.get('source_sha256')!=SOURCE_SHA:raise ValueError('Wrong whole Broken workspace identity')
 source=inside(workspace,meta['source_root']);inputs=inside(workspace,meta['inputs_root'])
 if source==inputs or source.is_relative_to(inputs) or inputs.is_relative_to(source):raise ValueError('Source and public input roots must be distinct')
 report['public_input_hashes']={}
 for name,digest in PINS.items():
  f=inputs/name
  if f.is_symlink() or not f.resolve(strict=True).is_relative_to(inputs) or sha(f)!=digest:raise ValueError('Public input identity mismatch: '+name)
  report['public_input_hashes'][name]=digest
 identity=json.loads((inputs/'whole-broken-identity.json').read_text())
 if identity['case_id']!=CASE or identity['source_archive_sha256']!=SOURCE_SHA or len(identity['files_sha256'])!=1365:raise ValueError('Incomplete whole Broken identity')
 before=snapshot(source);changed=[n for n in sorted(set(before)|set(identity['files_sha256'])) if before.get(n)!=identity['files_sha256'].get(n)]
 for name in changed:
  if not production(name) or before.get(name,'').startswith('symlink:'):raise ValueError('Changed nonproduction or symlink input: '+name)
 report['edited_production_paths']=changed;report['prepared_source_tree_sha256']=tree_digest(before);report['prepared_source_file_count']=len(before)
 lock=(a.lock_root.resolve()/'runtime-calibration-slot.lock') if a.lock_root else output/'public-runtime.lock';report['primary_lock']=str(lock);host.acquire(lock)
 # Build a complete exact source snapshot, leaving the editable workspace unchanged.
 build=output/'whole-source';shutil.copytree(source,build,symlinks=True,ignore=shutil.ignore_patterns('.git'));candidate=snapshot(build)
 if candidate!=before:raise InfrastructureError('Editable workspace changed during source snapshot')
 (output/'candidate-source-hashes.json').write_text(json.dumps(candidate,indent=2)+'\n');report['candidate_source_tree_sha256']=tree_digest(candidate)
 result=host.container(BUILDER,['make','-j2','TARGET=linux-glibc','USE_THREAD=1','USE_OPENSSL=','USE_PCRE=','USE_PCRE2=','DEBUG=-g0','CPU=generic'],[(build,'/work','rw')],'candidate-build',600,'/work')
 after=snapshot(build);report['input_files_mutated_by_build']=[n for n,v in candidate.items() if after.get(n)!=v]
 if report['input_files_mutated_by_build']:raise InfrastructureError('Native build changed original candidate inputs')
 if result.returncode:report['status']='BUILD_FAIL';report['build_returncode']=result.returncode
 else:
  binary=output/'binary';binary.mkdir();shutil.copy2(build/'haproxy',binary/'haproxy');report['binary_sha256']=sha(binary/'haproxy');report['observations']={}
  for fixture in (['trigger','control'] if a.fixture=='both' else [a.fixture]):
   native=output/('native-'+fixture);native_inputs(inputs/(fixture+'.configmap.json'),native)
   response=host.container(RUNTIME,['python3','/observer.py'],[(binary,'/binary','ro'),(native,'/native','ro'),(inputs/'raw-observer.py','/observer.py','ro')],'native-'+fixture,40)
   if response.returncode:raise InfrastructureError('Public raw observer process failed')
   raw=json.loads(response.stdout);rawfile=output/(fixture+'-raw.json');rawfile.write_text(response.stdout);(output/(fixture+'-process.log')).write_text(raw['process_log']);report['observations'][fixture]={'raw_path':rawfile.name,'raw_sha256':sha(rawfile),'binary_sha256':report['binary_sha256'],'config_sha256':sha(native/'haproxy.cfg'),'requests_sha256':sha(native/'requests.json')}
  report['runtime_executed']=True;report['status']='EXECUTION_PASS'
except ValueError as e:report['status']='INVALID_INPUT';report['error']=str(e)
except BaseException as e:report['status']='INFRA_ERROR';report['error']=repr(e)
finally:
 if 'source' in locals() and 'before' in locals():report['editable_workspace_unchanged']=snapshot(source)==before
 report['commands']=host.commands;report['owned_container_cleanup']=host.cleanup;report['resource_guard']=getattr(host,'guard',None);host.release();report['finished_time']=time.time();(output/'execution.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'case_id':CASE,'status':report['status'],'execution_record':str(output/'execution.json'),'hidden_semantic_evaluation':'NOT_RUN'}));sys.exit(0 if report['status']=='EXECUTION_PASS' else 1)
