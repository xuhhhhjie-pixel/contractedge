"""Read-only admission for an opted-in infrastructure continuation."""
import json
import os
from pathlib import Path
import subprocess

GIB = 1024**3
POLICY = 'technical-stop-host-admission-v1'


def pressure(path):
    return {line.split()[0]: float(dict(item.split('=') for item in line.split()[1:])['avg10'])
            for line in path.read_text().splitlines()}


def memory_snapshot(docker_host):
    env = {**os.environ, 'DOCKER_HOST': docker_host}
    run = lambda *args: subprocess.check_output(args, env=env, text=True, timeout=15).strip()
    daemon = run('docker', 'info', '--format', '{{.ID}}')
    group = run('systemctl', '--user', 'show', 'docker.service', '-p', 'ControlGroup', '--value')
    cgroups = Path('/sys/fs/cgroup')
    if not daemon or not group.startswith('/user.slice/') or '..' in Path(group).parts:
        raise ValueError('Cannot establish the rootless Docker cgroup')
    limits = []
    docker = cgroups.joinpath(group.lstrip('/'))
    for node in (docker, *docker.parents):
        if node == cgroups: break
        current = int((node/'memory.current').read_text())
        maximum, high = ((node/f'memory.{key}').read_text().strip() for key in ('max','high'))
        limits.append({'path':str(node.relative_to(cgroups)), 'current':current,
                       'headroom':min([int(n)-current for n in (maximum,high) if n!='max'],default=None),
                       'pressure':pressure(node/'memory.pressure')})
    mem = {key.rstrip(':'):int(value) * 1024 for key,value,*_ in
           (line.split() for line in Path('/proc/meminfo').read_text().splitlines())}
    return {'policy':POLICY,'daemon_id':daemon,'available':mem['MemAvailable'],'shared':mem['Shmem'],
            'swap_free':mem['SwapFree'],'swap_total':mem['SwapTotal'],'groups':limits,
            'host_pressure':pressure(Path('/proc/pressure/memory'))}


def enforce(sample, stage_memory):
    # Admit one stage at a time. Account for its declared working memory plus
    # a reserve for the real host and the daemon. Swap is never counted as RAM.
    if type(stage_memory) is not int or stage_memory <= 0:
        raise ValueError('Missing positive registered stage memory')
    low_swap = sample['swap_total'] and 10*sample['swap_free'] < sample['swap_total']
    reserve = stage_memory + (8 if low_swap else 4)*GIB
    if (sample['available'] < reserve or
            any(g['headroom'] is not None and g['headroom'] < reserve for g in sample['groups'])):
        raise ValueError(f'Host/cgroup headroom below {reserve} bytes')
    pressure_limit = (5, 1) if low_swap else (10, 2)
    if any(p['some'] >= pressure_limit[0] or p['full'] >= pressure_limit[1]
           for p in (sample['host_pressure'], *(g['pressure'] for g in sample['groups']))):
        raise ValueError('Host or Docker ancestor is under memory pressure')
    return {**sample,'required_available':reserve}


def check_slot(row):
    slot = row['slot']
    profile = json.loads(Path(slot['profile']).read_bytes())
    # Generation may run a tool while its method container is still resident.
    control = profile['resources']['memory_bytes']
    # The public runner may overlap with the method container. Its memory
    # envelope is conservatively reserved even for a custom route.
    public = 8*GIB
    score = json.loads(Path(slot['score_binding']).read_bytes())['runtime']['runtime_resources']['memory_bytes']
    return enforce(memory_snapshot(os.environ['DOCKER_HOST']), max(control+public,score))


def work_gate_path():
    # One account-wide coordination lock for opt-in supervisors and heavy jobs.
    return Path(f'/run/user/{os.getuid()}')/'contractedge-heavy-work.lock'


def exclusive_heavy_slot():
    from contextlib import contextmanager
    import fcntl

    @contextmanager
    def held():
        path=work_gate_path()
        fd=os.open(path,os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
        try:
            if os.fstat(fd).st_uid != os.getuid():
                raise ValueError('Heavy-work coordination lock has the wrong owner')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    return held()
