"""Public synthetic input builder and controller for the score handoff test."""
from io import BytesIO
import json
import os
import importlib.util
import py_compile
from pathlib import Path
import shutil
import sys
import tarfile
import time

from contractedge.execution import live_supervision
from contractedge.execution.public import BenchmarkPublicRunner
from contractedge.graph_repair.harness import common_entry, common_paid, ordinary_batch
from contractedge.graph_repair.harness.common_runtime import CommonEnvironment
from contractedge.graph_repair.state import write_json

SYSTEM = Path(__file__).resolve().parents[2]
RELEASE = SYSTEM / 'release'
TOOLS = RELEASE / 'public-tools'
sys.path.insert(0, str(RELEASE))
from run_pair import digest, load, source_id
from supplemental_score_launch import QUALIFICATION_CASE
from live import DATASET, SOURCE

sys.path.insert(0, str(TOOLS))
from scorer.executor import safe_extract_archive, source_tree_sha256

IMAGE = 'golang:1.26.8-bookworm'
IMAGE_ID = 'sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d'
RESOURCES = {'cpus': 1, 'memory_bytes': 1024**3, 'pids': 128}
ARMS = ('RESEARCH', 'BASELINE')
LABELS = tuple(f'{QUALIFICATION_CASE}.{arm}' for arm in ARMS)
SOURCE_TEXT = 'Synthetic release qualification. No real benchmark case, funding or approval.'
SAMPLE = '.contractedge-deps/public/probe.txt'
POLICY = {'allowed_paths': ['example.txt'], 'forbidden_paths': []}


def archive(path, entries):
    with tarfile.open(path, 'w:gz') as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, BytesIO(data))


def start(root, mode):
    root.mkdir(mode=0o700)
    batch = root / 'batch'
    batch.mkdir(mode=0o700)
    (batch / 'live-supervision').mkdir(mode=0o700)
    public = root / 'public'
    task = public / 'task'
    task.mkdir(parents=True)
    broken = task / 'source.tar.gz'
    entries = {'example.txt': b'original public fixture\n', SAMPLE: b'public read sample\n'}
    if mode == 'scratch-artifacts':
        entries['.gitignore'] = b'/local-build-product\n'
    if mode == 'python-residue':
        entries.update({'.gitignore':b'__pycache__/\n','mod.py':b'VALUE = 3\n'})
    archive(broken, entries)
    broken_sha = digest(broken)
    (task / 'task.yaml').write_text('requirement: synthetic public text fixture\n')
    manifest = task / 'manifest.json'
    common_paid.durable_json(manifest, {'case_id': QUALIFICATION_CASE, 'source_sha256': broken_sha,
        'files': ['source.tar.gz', 'task.yaml'],
        'file_sha256': {'source.tar.gz': broken_sha, 'task.yaml': digest(task / 'task.yaml')}})
    row = {'case_id': QUALIFICATION_CASE, 'task_path': 'task', 'primary_class': 'R3', 'source_sha256': broken_sha,
           'task_manifest_sha256': digest(manifest)}
    (public / 'manifest.jsonl').write_text(json.dumps(row) + '\n')
    runner = BenchmarkPublicRunner(public, TOOLS, lock_root=root / 'input-lock', timeout_seconds=40)
    sample = runner.prepare(QUALIFICATION_CASE, root / 'identity-workspace', root / 'prepare-identity')
    tree = common_entry.git(Path(sample['source_root']), time.monotonic()+40, 'rev-parse', 'HEAD^{tree}').decode().strip()
    mask = os.umask(0o022)
    try:
        extracted = safe_extract_archive(broken, root / 'pristine', broken_sha)
        broken_physical = source_tree_sha256(extracted)
    finally:
        os.umask(mask)

    endpoint_root = root / 'synthetic-scorer'
    endpoint_root.mkdir()
    endpoint = endpoint_root / 'endpoint.py'
    shutil.copyfile(Path(__file__).with_name('score_handoff_endpoint.py'), endpoint)
    shutil.copytree(TOOLS / 'scorer', endpoint_root / 'scorer')
    adapter_reader = endpoint_root / 'scorer' / 'artifact_adapter.py'
    adapter_reader.write_text(
        'import json\nfrom types import SimpleNamespace\n'
        'def load_artifact_adapter(path):\n'
        '    return SimpleNamespace(**json.loads(path.read_text()), adapter_path=path)\n')
    dependencies = []
    if mode == 'permission-failure':
        dep = endpoint_root / 'public-dependencies.tar.gz'
        archive(dep, {'unrelated.txt': b'synthetic public dependency\n'})
        dependencies.append({'archive': dep.name, 'sha256': digest(dep),
                                 'target': '/work/.contractedge-deps/public', 'writable': False})
    adapter = endpoint_root / 'adapter.json'
    common_paid.durable_json(adapter, {'case_id': QUALIFICATION_CASE, 'image': IMAGE, 'image_digest': IMAGE_ID,
        'source_mount_mode': 'readonly', 'broken_sha256': broken_sha, 'timeout_seconds': 90,
        'resources': RESOURCES, 'patchable_paths': POLICY['allowed_paths'], 'forbidden_paths': [],
        'public_mounts': dependencies})
    images = {f'{IMAGE}@{IMAGE_ID}': IMAGE_ID}
    binding_path = batch / 'test-binding.json'
    binding = {'case_id': QUALIFICATION_CASE, 'broken': {'path': str(broken), 'sha256': broken_sha},
        'broken_source_sha256_with_permissions': broken_physical, 'baseline_tree': tree,
        'sample': SAMPLE, 'adapter_path': str(adapter), 'adapter_sha256': digest(adapter), 'images': images,
        'runtime': {'non_root_uid_gid': [os.getuid(), os.getgid()], 'source_mount_mode': 'readonly',
                    'runtime_resources': RESOURCES},
        'argv_template': [sys.executable, str(endpoint), '--fixture-mode',
                          'pass' if mode in ('scratch-artifacts', 'python-residue', 'empty-patch') else mode, '--case', QUALIFICATION_CASE,
                          '--adapter', str(adapter), '--patch', '', '--output', '']}
    binding['files'] = {str(p): digest(p) for p in endpoint_root.rglob('*') if p.is_file()}
    binding['files'][str(broken)] = broken_sha
    common_paid.durable_json(binding_path, binding)

    available, topology = ordinary_batch.measure(ordinary_batch.system_locations(batch / 'fixture-slot'))
    phases = {key: {dev: dict(ordinary_batch.EMPTY) for dev in available} for key in
              ('live_required_free', 'score_required_free', 'score_start_margin',
               'sealed_retained', 'post_score_retained')}
    for phase in ('live_required_free', 'score_required_free'):
        phases[phase] = {dev: {'bytes': 16 * 1024**2, 'inodes': 100} for dev in available}
    slots = {}
    resources = batch / 'resources.json'
    case_binding = {'id': QUALIFICATION_CASE, 'source_sha256': broken_sha, 'dataset_main': DATASET}
    for arm, label in zip(ARMS, LABELS):
        slot = {'id': QUALIFICATION_CASE, 'arm': arm, 'live_out': str(batch / f'test-live-{arm}'),
                'score_out': str(batch / f'test-score-{arm}'), 'profile': str(batch / f'{arm}.profile.json'),
                'score_binding': str(binding_path), 'case_binding': case_binding,
                'score_assets': {k: binding[k] for k in ('files', 'images', 'adapter_sha256')},
                'phases': phases}
        slots[label] = {'slot': slot}
    common_paid.durable_json(resources, {'cases': [row['slot'] for row in slots.values()],
        'schema': ordinary_batch.FUSION_SERIAL_SCHEMA, 'dataset_main': DATASET, 'topology': topology})
    for row in slots.values():
        slot = row['slot']
        common_paid.durable_json(Path(slot['profile']), {'case': case_binding, 'qualification_only': True,
            'fusion_pair': {'manifest': resources.name, 'sha256': digest(resources), 'arm': slot['arm']}})
    files = [resources, binding_path, manifest, public / 'manifest.jsonl'] + [
        Path(row['slot']['profile']) for row in slots.values()]
    freeze = batch / 'freeze.json'
    common_paid.durable_json(freeze, {'release': SOURCE, 'implementation_sha256': source_id(), 'dataset': DATASET,
        'mode': 'pairs', 'qualification_only': True, 'order': list(LABELS), 'slots': slots,
        'resources': str(resources), 'files': {str(p): digest(p) for p in files}})
    return batch, freeze, slots[LABELS[0]]['slot']


def sealed_controller(batch, mode, label=LABELS[0]):
    freeze = batch / 'freeze.json'
    slot = load(freeze)['slots'][label]['slot']
    live = Path(slot['live_out'])
    profile = Path(slot['profile'])
    plan=load(freeze)
    marker=plan.get('round_unit')
    round_digest=digest(Path(marker['root'])/'ROUND.json') if marker else None
    preflight = ordinary_batch.check(load(profile), profile, live, round_digest=round_digest,
                                     unit_digest=digest(freeze), qualification=True)
    if preflight['status'] != 'PASS':
        raise ValueError('Local fixture resource gate failed')
    live.mkdir(mode=0o700)
    common_paid.durable_json(live / 'batch_preflight.json', preflight)
    # No provider or paid admission is instantiated. Only this reserved,
    # explicitly synthetic plan can use these fixture claim/ledger inputs.
    common_paid.durable_json(live / 'paid_claim.json', {'run_id': live.name, 'qualification_only': True})
    common_paid.durable_json(live / 'identity.json', {'profile_sha256': digest(profile)})
    common_paid.durable_json(live / 'money.json', {'calls': [], 'qualification_only': True})
    abstention = {'status': 'ABSTAINED', 'execution': 'NOT_RUN'}
    if mode == 'empty-patch':
        abstention['reason'] = 'NO_REGISTERED_PUBLIC_SCENARIO'
    common_paid.durable_json(live / 'fusion_m5_abstention.json', abstention)
    end = time.monotonic() + 40
    workspace = live / 'candidate'
    runner = BenchmarkPublicRunner(batch.parent / 'public', TOOLS, lock_root=live / 'lock', timeout_seconds=40)
    prepared = runner.prepare(QUALIFICATION_CASE, workspace, live / 'prepare')
    source, inputs = (Path(prepared[k]) for k in ('source_root', 'inputs_root'))
    environment = CommonEnvironment(image=IMAGE_ID, source=source, inputs=inputs, out=live, runner=runner,
        workspace=workspace, shell_env={}, profile={'tools': {'public_seconds': 15, 'shell_seconds': 10},
        'resources': RESOURCES}, action_deadline=end, final_deadline=end)
    try:
        environment.start()
        if mode not in ('permission-failure', 'empty-patch'):
            (source / 'example.txt').write_text('changed synthetic candidate\n')
        if mode == 'scratch-artifacts':
            shutil.copy2(sys.executable, source / 'local-build-product')
            (source / 'empty-build-directory').mkdir()
        if mode == 'python-residue':
            pyc=Path(importlib.util.cache_from_source(str(source/'mod.py')))
            py_compile.compile(str(source/'mod.py'),str(pyc),dfile='/testbed/mod.py',doraise=True)
            pyc.chmod(0o644)
            write_json(live/'requests.json',[])
        common_paid.durable_json(live / 'generation_closed.json', {'closed': True, 'model_calls': 0,
            'transport_entries':0, 'run_status': 'Submitted', 'qualification_only': True})
    finally:
        closed = environment.stop()
    if mode != 'unsealed':
        try:
            delivery = common_entry.seal(live, runner, prepared, workspace, TOOLS, POLICY, end, closed,
                                         isolate_local=mode=='python-residue')
        except common_entry.LocalDeliveryFailure as exc:
            write_json(live/'result.json', {'run_status':'Submitted',
                       'delivery':{'status':'UNCONFIRMED','error':str(exc),'local_failure':exc.witness}})
            return 2
        write_json(live / 'result.json', {'run_status': 'Submitted', 'delivery': delivery})
    return 4 if mode == 'bad-supervision' else 0


def supervise(batch, mode, label=LABELS[0]):
    freeze = batch / 'freeze.json'
    row = load(freeze)['slots'][label]['slot']
    return live_supervision.supervise([sys.executable, __file__, str(batch), mode, label], cwd=SYSTEM,
        env=os.environ, out=Path(row['live_out']), log=batch / 'live-supervision' / label,
        binding={'slot': label, 'freeze_sha256': digest(freeze), 'qualification_only': True})


if __name__ == '__main__':
    raise SystemExit(sealed_controller(Path(sys.argv[1]), sys.argv[2], *(sys.argv[3:])))
