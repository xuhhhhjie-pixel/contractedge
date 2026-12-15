import pathlib,json,subprocess,socket,time,http.client,http.server,threading,hashlib
root=pathlib.Path('/native');cm=json.loads((root/'configmap.json').read_text())
for name in ['haproxy.cfg','requests.json']:
 if (root/name).read_text()!=cm['data'][name]:raise RuntimeError('ConfigMap materialization mismatch')
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  data=self.server.identity.encode();self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
 def log_message(self,*args):pass
servers=[]
for port,identity in [(18081,'backend-A'),(18082,'backend-B')]:
 s=http.server.HTTPServer(('127.0.0.1',port),Handler);s.identity=identity;threading.Thread(target=s.serve_forever,daemon=True).start();servers.append(s)
argv=['/binary/haproxy','-db','-f','/native/haproxy.cfg'];log=pathlib.Path('/tmp/native-process.log').open('w');process=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT)
r={'argv':argv,'configmap_sha256':hashlib.sha256((root/'configmap.json').read_bytes()).hexdigest(),'config_sha256':hashlib.sha256((root/'haproxy.cfg').read_bytes()).hexdigest(),'requests_sha256':hashlib.sha256((root/'requests.json').read_bytes()).hexdigest(),'requests':[]}
try:
 ready=False
 for _ in range(100):
  if process.poll() is not None:break
  try:
   s=socket.create_connection(('127.0.0.1',18080),.1);s.close();ready=True;break
  except OSError:time.sleep(.05)
 r['startup_alive']=process.poll() is None;r['socket_ready']=ready
 for req in json.loads((root/'requests.json').read_text()):
  item={'input':req}
  try:
   c=http.client.HTTPConnection('127.0.0.1',18080,timeout=2);c.request('GET',req['path'],headers=req.get('headers',{}));res=c.getresponse();item.update(status=res.status,headers=dict(res.getheaders()),body=res.read(1048576).decode(errors='replace'));c.close()
  except Exception as e:item['error']=repr(e)
  r['requests'].append(item)
except Exception as e:r['observer_error']=repr(e)
finally:
 process.terminate()
 try:process.wait(timeout=5)
 except subprocess.TimeoutExpired:process.kill();process.wait()
 for s in servers:s.shutdown();s.server_close()
 log.close();r['cleanup']={'process_returncode':process.returncode,'backend_shutdown':True};r['process_log']=pathlib.Path('/tmp/native-process.log').read_text(errors='replace')
print(json.dumps(r))
