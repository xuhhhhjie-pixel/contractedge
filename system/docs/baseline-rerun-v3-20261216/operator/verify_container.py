"""Real-container check of the rerun standard runtime (no model calls).

Uses the controller's own CommonEnvironment with the frozen trial profile:
cgroup limits, Go environment, cache mount, and the timeout-continues path.
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from contractedge.graph_repair.harness.common_runtime import CommonEnvironment

profile = json.loads(Path(sys.argv[1]).read_text())
work = Path(tempfile.mkdtemp(prefix='ce-v3-container-check-', dir=sys.argv[2]))
source, inputs, out = work / 'source', work / 'inputs', work / 'out'
(source / '.git').mkdir(parents=True)
inputs.mkdir()
out.mkdir()
now = time.monotonic()
env = CommonEnvironment(image=profile['method_image'], source=source, inputs=inputs, runner=None, workspace=work,
                        out=out, shell_env={}, profile=profile, action_deadline=now + 600, final_deadline=now + 900)
report = {}
try:
    env.start()
    sh = lambda cmd: env.execute(cmd)['output'].strip()
    report['cgroup'] = sh('cat /sys/fs/cgroup/cpu.max /sys/fs/cgroup/memory.max /sys/fs/cgroup/pids.max 2>&1')
    report['tmp_size'] = sh('df -h /tmp | tail -1')
    report['env'] = sh('env | grep -E "^(GOMAXPROCS|GOTOOLCHAIN|GOPROXY|GOCACHE|GOTMPDIR|TMPDIR|GOFLAGS|GOMODCACHE|GOPATH)=" | sort')
    report['go_env'] = sh('command -v go >/dev/null && go env GOCACHE GOMODCACHE GOFLAGS GOPROXY 2>&1 || echo no-go')
    report['cache_writable'] = sh('touch /ce-cache/go-build/probe && echo yes; id -u')
    report['python3'] = sh('command -v python3 || echo missing')
    env.config.timeout = 5
    started = time.monotonic()
    try:
        env.execute('sleep 1000 & sleep 1000')
        report['timeout'] = 'NOT_RAISED'
    except subprocess.TimeoutExpired:
        report['timeout'] = f'TimeoutExpired after {time.monotonic() - started:.1f}s'
    report['accepting_after_timeout'] = env.accepting
    env.config.timeout = 60
    report['resident_pid'] = env.main_pid
    time.sleep(1)
    report['processes_after_kill'] = sh('ps -eo pid,ppid,stat,args')
    report['zombies_after_kill'] = sh('ps -eo stat= | grep -c "^Z" || true')
    report['next_command_after_timeout'] = sh('echo still-running')
finally:
    report['stop'] = env.stop()['status'] if env.container_id else 'NOT_STARTED'
    report['cache_removed'] = json.loads((out / 'method_cache_cleanup.json').read_text())['removed'] \
        if (out / 'method_cache_cleanup.json').exists() else None
    report['tool_statuses'] = [json.loads(line).get('status', 'ok') for line in (out / 'tools.jsonl').open()]
print(json.dumps(report, ensure_ascii=False, indent=2))
