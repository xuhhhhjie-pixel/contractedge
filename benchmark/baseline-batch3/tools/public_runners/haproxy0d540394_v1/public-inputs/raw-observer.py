import pathlib,json,subprocess,socket,time,http.client,http.server,threading,hashlib,os,sys
root=pathlib.Path('/native');cm=json.loads((root/'configmap.json').read_text())
for name in ['haproxy.cfg','commands.txt']:
 if (root/name).read_text()!=cm['data'][name]:raise RuntimeError('Native file differs from ConfigMap data')
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  data=b'native-dynamic-backend\n';self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
 def log_message(self,*args):pass
backend=http.server.HTTPServer(('127.0.0.1',18081),Handler);threading.Thread(target=backend.serve_forever,daemon=True).start()
argv=['/binary/haproxy','-db','-f','/native/haproxy.cfg'];log=pathlib.Path('/tmp/native-process.log').open('w');process=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT)
r={'argv':argv,'uid':os.getuid(),'configmap_sha256':hashlib.sha256((root/'configmap.json').read_bytes()).hexdigest(),'config_sha256':hashlib.sha256((root/'haproxy.cfg').read_bytes()).hexdigest(),'commands_sha256':hashlib.sha256((root/'commands.txt').read_bytes()).hexdigest(),'commands':[]}
def http_probe():
 try:
  c=http.client.HTTPConnection('127.0.0.1',18080,timeout=2);c.request('GET','/probe');response=c.getresponse();v={'status':response.status,'body':response.read().decode()};c.close();return v
 except Exception as e:return {'error':repr(e)}
try:
 for _ in range(100):
  if pathlib.Path('/tmp/ce-haproxy.sock').exists() or process.poll() is not None:break
  time.sleep(.05)
 r['startup_alive']=process.poll() is None;r['before']=http_probe()
 for command in (root/'commands.txt').read_text().splitlines():
  s=socket.socket(socket.AF_UNIX);s.settimeout(3);s.connect('/tmp/ce-haproxy.sock');s.sendall((command+'\n').encode());s.shutdown(socket.SHUT_WR);data=b''
  while True:
   b=s.recv(65536)
   if not b:break
   data+=b
  s.close();r['commands'].append({'command':command,'raw_response':data.decode(errors='replace')})
 r['after']=http_probe()
except Exception as e:r['observer_error']=repr(e)
finally:
 process.terminate()
 try:process.wait(timeout=5)
 except subprocess.TimeoutExpired:process.kill();process.wait()
 backend.shutdown();log.close();r['cleanup']={'process_returncode':process.returncode,'backend_shutdown':True};r['process_log']=pathlib.Path('/tmp/native-process.log').read_text(errors='replace')
print(json.dumps(r))
