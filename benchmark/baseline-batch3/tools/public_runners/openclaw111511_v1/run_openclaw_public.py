"""Execute OpenClaw's public raw observer in a prepared, isolated workspace."""
import argparse
from contextlib import ExitStack
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

D = Path(__file__).resolve().parent
sys.path.insert(0, str(D / 'vendor'))
from scorer.executor import run_container_bounded, safe_extract_archive, source_tree_sha256

CASE = 'RW-OPENCLAW-111511'
IMAGE = 'node:20@sha256:8f693eaa7e0a8e71560c9a82b55fd54c2ae920a2ba5d2cde28bac7d1c01c9ba5'
NODE_SHA = 'fde6a4bf8d0562f7751d1a2d6cb9b417c4cfe107bbcb0aa3e9a24e125e348f48'
SOURCE_SHA = 'de126a583b7fcab0ceea84f6db390373696b1316602c1b4c8c8b960b5704dd85'
NODE_ARCHIVE = 'toolchain/node-v22.23.3-linux-x64.tar.xz'
PINS = {
    'execution_contract.json': '02226c5288048e61891a76ee209229c2517a885b268ca6c5ba6c0140c359fdbf',
    'runtime-modules-v1.tar.gz': 'f852432508682b97286eb506db0abcd6e22db8938a59ae93a23bed426783b938',
    NODE_ARCHIVE: 'df450af89261115ef9f9e3830c3eeb2cc9213b63c720b1af623cb5dcbe2e02de',
    'public-observer-v2/r5-contractedge-raw.test.ts': 'ecc9c47ab64c976b441de688178409cc2af81bfd86b3fa934408ef453fac5207',
    'public-observer-v2/contractedge-r5-kubernetes-deployment.json': '6179781971b626c3d212aeb2b841bbfa4185331532059907207a980785e3b3e9',
}
OVERLAYS = {
    'public-observer-v2/r5-contractedge-raw.test.ts': 'src/gateway/r5-contractedge-raw.test.ts',
    'public-observer-v2/contractedge-r5-kubernetes-deployment.json': 'src/gateway/contractedge-r5-kubernetes-deployment.json',
}
CACHES = ['.vite', '.vite-temp', '.experimental-vitest-cache']
RAW_ARGV = ['/work/node_modules/vitest/vitest.mjs', 'run', '--project', 'gateway-core',
    '--config', 'test/vitest/vitest.gateway.config.ts', '--configLoader', 'runner',
    '--maxWorkers=1', '--no-file-parallelism', '--testTimeout=30000', '--hookTimeout=30000',
    '--teardownTimeout=10000', '--passWithNoTests=false', '--reporter=verbose', '--silent=false',
    'src/gateway/r5-contractedge-raw.test.ts']


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1048576), b''):
            h.update(b)
    return h.hexdigest()


def put(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def inside(root, relative):
    path = root / relative
    if not path.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
        raise ValueError('Path escapes root: ' + relative)
    return path


def verify_inputs(inputs):
    for name, digest in PINS.items():
        if sha(inside(inputs, name)) != digest:
            raise ValueError('Public input SHA-256 mismatch: ' + name)
    return json.loads((inputs / 'execution_contract.json').read_text())


def command(source, node, modules, caches, output, token):
    # Same raw consumer argv and mount ordering as the already qualified runtime.
    argv = ['docker', 'run', '--cidfile=' + str(output / 'owned.cid'),
        '--label=contractedge.case=' + CASE, '--label=contractedge.run-token=' + token,
        '--rm', '--pull=never', '--read-only', '--network=none', '--cap-drop=ALL',
        '--security-opt=no-new-privileges:true', '--cpus=2', '--memory=6442450944',
        '--pids-limit=512', '--log-driver=json-file', '--log-opt=max-size=1m',
        '--log-opt=max-file=1', '--tmpfs=/tmp:rw,nosuid,nodev,exec,size=1g']
    for host, target, readonly in [(source, '/work', True), (node, '/toolchain', True),
                                  (modules / 'node_modules', '/work/node_modules', True)]:
        argv.append('--mount=type=bind,src=' + str(host) + ',dst=' + target + (',readonly' if readonly else ''))
    for name, cache in zip(CACHES, caches):
        argv.append('--mount=type=bind,src=' + str(cache) + ',dst=/work/node_modules/' + name)
    return argv + ['--env=PATH=/toolchain/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
        '--env=NODE_OPTIONS=--max-old-space-size=4096', '--workdir=/work',
        '--entrypoint=/toolchain/bin/node', IMAGE, *RAW_ARGV]


def cleanup(output, token):
    cidfile = output / 'owned.cid'
    if not cidfile.exists():
        return {'status': 'NO_CID_FILE'}
    if cidfile.is_symlink():
        raise RuntimeError('Unsafe CID file')
    cid = cidfile.read_text().strip()
    if not re.fullmatch('[a-f0-9]{64}', cid):
        raise RuntimeError('Invalid exact CID')
    r = subprocess.run(['docker', 'inspect', cid], capture_output=True, text=True, timeout=15)
    if r.returncode:
        if 'no such object' in r.stderr.lower() or 'no such container' in r.stderr.lower():
            return {'status': 'ALREADY_REMOVED', 'cid': cid}
        raise RuntimeError('Docker inspect failed: ' + r.stderr[:200])
    obj = json.loads(r.stdout)[0]
    labels = obj['Config'].get('Labels') or {}
    if obj['Id'] != cid or labels.get('contractedge.case') != CASE or labels.get('contractedge.run-token') != token:
        raise RuntimeError('Refusing cleanup: CID ownership mismatch')
    r = subprocess.run(['docker', 'rm', '-f', cid], capture_output=True, text=True, timeout=30)
    if r.returncode and not any(s in r.stderr.lower() for s in ['no such object', 'no such container']):
        raise RuntimeError('Exact owned container cleanup failed: ' + r.stderr[:200])
    return {'status': 'REMOVED_EXACT_OWNED_CONTAINER', 'cid': cid}


def guard(path):
    disk = shutil.disk_usage(path).free
    available = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                         if line.startswith('MemAvailable:'))) * 1024
    if disk <= 24 * 1024**3 or available <= 20 * 1024**3:
        raise RuntimeError('Resource guard requires disk >24 GiB and MemAvailable >20 GiB')
    return {'disk_free_bytes': disk, 'mem_available_bytes': available}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args()
    root = args.workspace.resolve(strict=True)
    record = json.loads((root / 'workspace.json').read_text())
    if record['case_id'] != CASE or record['source_sha256'] != SOURCE_SHA:
        raise ValueError('Wrong prepared workspace identity')
    source = Path(record['source_root']).resolve(strict=True)
    inputs = Path(record['inputs_root']).resolve(strict=True)
    if not source.is_relative_to(root) or not inputs.is_relative_to(root) or source == inputs:
        raise ValueError('Workspace source/inputs must be contained and distinct')
    verify_inputs(inputs)
    output = args.output.resolve()
    if output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('Output and workspace must be disjoint')
    # Docker --mount uses comma-separated parameters; reject ambiguous host paths.
    if any(',' in str(path) or '\n' in str(path) for path in [root, output, Path(tempfile.gettempdir())]):
        raise ValueError('Unsupported comma or newline in mount path')
    output.mkdir(parents=True, exist_ok=False)
    token = uuid.uuid4().hex
    started = time.monotonic()
    report = {'case_id': CASE, 'status': 'INFRA_ERROR', 'hidden_semantic_evaluation': 'NOT_RUN',
              'private_materials_loaded': False, 'runtime_executed': False, 'run_token': token}
    put(output / 'ownership.json', {'case_id': CASE, 'token': token, 'cidfile': 'owned.cid'})
    def interrupted(signum, frame):
        raise KeyboardInterrupt('Signal ' + str(signum))
    old_handlers = {sig: signal.signal(sig, interrupted) for sig in [signal.SIGINT, signal.SIGTERM]}
    try:
        report['resource_guard'] = guard(output)
        with ExitStack() as stack:
            temporary = stack.enter_context(tempfile.TemporaryDirectory(prefix='ce-openclaw-public-', dir=output))
            stack.callback(lambda: report.update(cleanup=cleanup(output, token)))
            tmp = Path(temporary)
            before = source_tree_sha256(source)
            report['candidate_tree_sha256'] = before
            # Reject source symlinks escaping the candidate before copying it.
            for path in source.rglob('*'):
                if path.is_symlink() and not path.resolve().is_relative_to(source):
                    raise ValueError('Candidate symlink escapes source')
            candidate = tmp / 'source'
            shutil.copytree(source, candidate, symlinks=True)
            modules = safe_extract_archive(inputs / 'runtime-modules-v1.tar.gz', tmp / 'modules', PINS['runtime-modules-v1.tar.gz'])
            node = safe_extract_archive(inputs / NODE_ARCHIVE, tmp / 'node', PINS[NODE_ARCHIVE])
            if sha(node / 'bin/node') != NODE_SHA:
                raise ValueError('Node22 binary SHA-256 mismatch')
            with (node / 'bin/node').open('rb') as elf_stream:
                header = elf_stream.read(64)
            if header[:6] != b'\x7fELF\x02\x01' or int.from_bytes(header[18:20], 'little') != 62:
                raise ValueError('Expected Linux amd64 ELF64 Node binary')
            report.update(node_binary_sha256=NODE_SHA, actual_node_version='22.23.3',
                          node_elf_header_hex=header.hex(), input_sha256=PINS)
            for src, target in OVERLAYS.items():
                dst = candidate / target
                if not dst.parent.resolve().is_relative_to(candidate):
                    raise ValueError('Observer target escapes source')
                if dst.is_symlink():
                    dst.unlink()
                shutil.copy2(inputs / src, dst)
            (candidate / 'node_modules').mkdir(exist_ok=True)
            caches = []
            for name in CACHES:
                (modules / 'node_modules' / name).mkdir(exist_ok=True)
                cache = tmp / ('cache-' + name)
                cache.mkdir()
                caches.append(cache)
            snapshot = source_tree_sha256(candidate)
            report['runtime_workspace_sha256'] = snapshot
            argv = command(candidate, node, modules, caches, output, token)
            put(output / 'command.json', argv)
            result = run_container_bounded(argv, 600, D, max_stdout_bytes=2097152, max_stderr_bytes=2097152)
            details = asdict(result)
            for stream in ['stdout', 'stderr']:
                (output / ('raw.' + stream)).write_text(details.pop(stream))
                details[stream + '_sha256'] = sha(output / ('raw.' + stream))
            put(output / 'container-result.json', details)
            report['runtime_executed'] = result.returncode not in [125, 126, 127]
            report['exit_code'] = result.returncode
            if result.timed_out or result.output_limited:
                report['status'] = 'BUDGET_EXCEEDED'
            elif result.returncode:
                report['status'] = 'EXECUTION_FAILED'
            else:
                records = [re.sub(r'\x1b\[[0-9;]*m', '', line).strip()[len('CONTRACTEDGE_RAW '):]
                    for line in result.stdout.splitlines()
                    if re.sub(r'\x1b\[[0-9;]*m', '', line).strip().startswith('CONTRACTEDGE_RAW ')]
                if len(records) != 1 or len(records[0].encode()) > 1048576:
                    report['status'] = 'INVALID_OBSERVATION'
                else:
                    json.loads(records[0])
                    (output / 'observation.json').write_text(records[0] + '\n')
                    report['observation_sha256'] = sha(output / 'observation.json')
                    report['status'] = 'EXECUTION_PASS'
            report['cleanup'] = cleanup(output, token)
            if source_tree_sha256(candidate) != snapshot or source_tree_sha256(source) != before:
                raise RuntimeError('Candidate source changed during raw execution')
            report['source_preserved'] = True
    except BaseException as exc:
        report.update(status='INFRA_ERROR', reason=type(exc).__name__ + ': ' + str(exc))
    finally:
        try:
            report['cleanup'] = cleanup(output, token)
        except Exception as exc:
            report.update(status='INFRA_ERROR', cleanup_error=str(exc))
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        report['elapsed_seconds'] = round(time.monotonic() - started, 3)
        put(output / 'public_execution.json', report)
    print(json.dumps(report))
    return 0 if report['status'] == 'EXECUTION_PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
