"""Read-only admission for an opted-in infrastructure continuation."""
import json
import os
from pathlib import Path
import subprocess
import time

GIB = 1024**3
POLICY = 'technical-stop-host-admission-v1'


WAIT_POLICY = 'resource-admission-wait-v1'


class ResourceUnavailable(ValueError):
    def __init__(self, message, snapshot, deficits):
        super().__init__(message)
        self.snapshot = snapshot
        self.deficits = deficits


class ResourcePaused(RuntimeError):
    pass


def wait(directory, slot, stage, probe, *, clock=time.monotonic, sleep=time.sleep,
         period=30, timeout=1800, identity=None):
    """Retry resource observations only. The paid action is outside this loop."""
    from contractedge.execution.process_receipt import write_receipt

    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    prior=sorted(directory.glob('*.json'))
    number=len(prior)
    previous=json.loads(prior[-1].read_bytes()) if prior else None
    if previous and (previous['slot'],previous['stage'],previous.get('identity'))!=(slot,stage,identity):
        raise ValueError('Resource journal belongs to another action')
    waiting=bool(previous and previous['state']!='ADMITTED')
    started=clock()
    consecutive=0
    elapsed_prior=previous['total_wait_seconds'] if previous else 0
    while True:
        try:
            sample=probe()
        except ResourceUnavailable as exc:
            waiting=True
            consecutive=0
            sample=exc.snapshot
            deficits=exc.deficits
            state='WAITING_FOR_RESOURCE'
        else:
            deficits=[]
            consecutive+=1
            state='ADMITTED' if not waiting or consecutive==3 else 'STABILITY_SAMPLE'
        elapsed=clock()-started
        if (state!='ADMITTED' or waiting) and elapsed>=timeout:
            state='PAUSED_FOR_RESOURCE'
        number+=1
        write_receipt(directory/f'{number:08d}.json',{'policy':WAIT_POLICY,'slot':slot,'stage':stage,
            'state':state,'attempt':number,'elapsed_seconds':elapsed,'total_wait_seconds':elapsed+elapsed_prior,
            'consecutive_healthy':consecutive,'deficits':deficits,'sample':sample,'identity':identity})
        if state=='ADMITTED':
            return sample
        if state=='PAUSED_FOR_RESOURCE':
            raise ResourcePaused(f'{slot} {stage} paused for resources')
        sleep(min(period,timeout-elapsed))


def pressure(path):
    return {line.split()[0]: float(dict(item.split('=') for item in line.split()[1:])['avg10'])
            for line in path.read_text().splitlines()}


def memory_snapshot(docker_host):
    env = {**os.environ, 'DOCKER_HOST': docker_host}
    run = lambda *args: subprocess.check_output(args, env=env, text=True, timeout=15).strip()
    mem = {key.rstrip(':'):int(value)*1024 for key,value,*_ in
           (line.split() for line in Path('/proc/meminfo').read_text().splitlines())}
    snapshot={'policy':POLICY,'available':mem['MemAvailable'],'shared':mem['Shmem'],
              'swap_free':mem['SwapFree'],'swap_total':mem['SwapTotal'],
              'host_pressure':pressure(Path('/proc/pressure/memory')),'groups':[]}
    try:
        daemon=run('docker','info','--format','{{.ID}}')
        group=run('systemctl','--user','show','docker.service','-p','ControlGroup','--value')
        docker_root=run('docker','info','--format','{{.DockerRootDir}}')
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as exc:
        raise ResourceUnavailable('Docker resource endpoint unavailable',snapshot,
                                  [{'layer':'docker','signal':type(exc).__name__}]) from exc
    cgroups = Path('/sys/fs/cgroup')
    if not daemon or not docker_root or not group.startswith('/user.slice/') or '..' in Path(group).parts:
        raise ValueError('Cannot establish the rootless Docker cgroup')
    limits = []
    docker = cgroups.joinpath(group.lstrip('/'))
    for node in (docker, *docker.parents):
        if node == cgroups: break
        current = int((node/'memory.current').read_text())
        maximum, high = ((node/f'memory.{key}').read_text().strip() for key in ('max','high'))
        limits.append({'path':str(node.relative_to(cgroups)), 'current':current,
                       'max':maximum, 'high':high,
                       'events':{key:int(value) for key,value in
                                 (line.split() for line in (node/'memory.events').read_text().splitlines())},
                       'headroom':min([int(n)-current for n in (maximum,high) if n!='max'],default=None),
                       'pressure':pressure(node/'memory.pressure')})
    return {**snapshot,'daemon_id':daemon,'docker_root':docker_root,'groups':limits}


def enforce(sample, stage_memory):
    # Admit one stage at a time. Account for its declared working memory plus
    # a reserve for the real host and the daemon. Swap is never counted as RAM.
    if type(stage_memory) is not int or stage_memory <= 0:
        raise ValueError('Missing positive registered stage memory')
    low_swap = sample['swap_total'] and 10*sample['swap_free'] < sample['swap_total']
    reserve = stage_memory + (8 if low_swap else 4)*GIB
    pressure_limit = dict(zip(('some','full'), (5,1) if low_swap else (10,2)))
    layers=[('host',sample['available'],sample['host_pressure'])]
    layers.extend((g.get('path','cgroup'),g['headroom'],g['pressure']) for g in sample['groups'])
    deficits=[]
    for layer,available,psi in layers:
        if available is not None and available<reserve:
            deficits.append({'layer':layer,'metric':'headroom_bytes','measured':available,'minimum':reserve})
        for key,maximum in pressure_limit.items():
            if psi[key]>=maximum:
                deficits.append({'layer':layer,'metric':f'psi_{key}_avg10','measured':psi[key],'limit':maximum})
    result={**sample,'required_available':reserve,'pressure_limit':pressure_limit}
    if deficits:
        reason=('Host/cgroup headroom below '+str(reserve)+' bytes' if
                deficits[0]['metric']=='headroom_bytes' else 'Host or Docker ancestor is under memory pressure')
        raise ResourceUnavailable(reason,result,deficits)
    return result


def check_slot(row, *, floors=None, topology=None, layout=None):
    slot = row['slot']
    profile = json.loads(Path(slot['profile']).read_bytes())
    # Generation may run a tool while its method container is still resident.
    control = profile['resources']['memory_bytes']
    # The public runner may overlap with the method container. Its memory
    # envelope is conservatively reserved even for a custom route.
    public = 8*GIB
    score = json.loads(Path(slot['score_binding']).read_bytes())['runtime']['runtime_resources']['memory_bytes']
    return check_resources(max(control+public,score),floors,topology,layout)


def check_resources(memory, floors=None, topology=None, layout=None):
    from contractedge.execution import frozen_scratch
    from contractedge.graph_repair.harness import ordinary_batch
    sample=memory_snapshot(os.environ['DOCKER_HOST'])
    if floors is not None:
        registered={key:record['path'] for key,record in topology.items()}
        if (layout!=registered or Path(sample['docker_root']).resolve(strict=True)!=Path(layout['docker'])):
            raise ValueError('Frozen resource paths changed')
        available,current=ordinary_batch.measure(layout)
        if current!=topology or set(available)!=set(floors):
            raise ValueError('Frozen resource topology changed')
        sample.update(disk_available=available,disk_required=floors)
        deficits=ordinary_batch.shortfalls(floors,available)
        if deficits:
            raise ResourceUnavailable('Disk or inode resources below frozen floor',sample,
                                      [{'layer':'filesystem',**d} for d in deficits])
        for device,limit in floors.items():
            try:
                frozen_scratch.backing_store(device,limit['bytes'])
            except frozen_scratch.InsufficientCapacity as exc:
                raise ResourceUnavailable(str(exc),sample,[{'layer':'backing_store','device':device,
                                                            'minimum_bytes':limit['bytes']}]) from exc
    return enforce(sample,memory)


MAX_HEAVY_SLOTS = 3


def work_gate_path():
    # One account-wide coordination lock for opt-in supervisors and heavy jobs.
    return Path(f'/run/user/{os.getuid()}')/'contractedge-heavy-work.lock'


def exclusive_heavy_slot(slots=1):
    """One holder by default. An operator may allow up to three for a small experiment.

    The first lock is the published one, so earlier releases still count as one holder.
    Memory, pressure and disk admission stay in force for every stage.
    """
    from contextlib import contextmanager
    import fcntl

    if type(slots) is not int or not 1 <= slots <= MAX_HEAVY_SLOTS:
        raise ValueError('Unsupported heavy-work concurrency')

    @contextmanager
    def held():
        base=work_gate_path()
        for number in range(slots):
            path=base if number==0 else base.with_name(f'{base.name}.{number+1}')
            fd=os.open(path,os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
            try:
                if os.fstat(fd).st_uid != os.getuid():
                    raise ValueError('Heavy-work coordination lock has the wrong owner')
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    if number+1==slots:
                        raise
                    continue
                yield number+1
                return
            finally:
                os.close(fd)

    return held()
