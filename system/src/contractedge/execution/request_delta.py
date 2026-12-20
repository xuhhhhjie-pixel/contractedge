"""Opt-in request observations from fixed public inputs.

An adapter invokes a real update entrypoint with a local SDK stand-in. Its
output is untrusted. Only the host derives set differences. This is method
feedback and does not evaluate a sealed patch or contact any cloud service.
"""
import json
from pathlib import Path

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import alarm_request, rds_request

OPTION = 'public_request_observation'
VERSION = 'public-request-delta-v1'
ADAPTERS = {a.CASE: a for a in (rds_request, alarm_request)}
PROBES = {a.IDENTITY: a for a in ADAPTERS.values()}


def specification(adapter):
    if ADAPTERS.get(adapter.CASE) is not adapter:
        raise ValueError('Unregistered adapter')
    return {'id': adapter.IDENTITY, 'sha256': adapter.PROGRAM_SHA, 'program': adapter.PROGRAM,
            'boundary': adapter.BOUNDARY, 'scenario': adapter.SCENARIO,
            'checks': {key: 'Compare observed public output with the declaration for ' + key
                       for key in adapter.MODES}}


def validate_workspace(workspace, spec):
    record = json.loads((workspace/'workspace.json').read_bytes())
    adapter = ADAPTERS.get(record['case_id'])
    if (adapter is None or spec != specification(adapter)
            or record['source_sha256'] != adapter.SOURCE
            or record['private_materials_loaded'] is not False):
        raise ValueError('Unregistered request observation')
    inputs = Path(record['inputs_root']).resolve(strict=True)
    inputs.relative_to(workspace)
    source = Path(record['source_root']).resolve(strict=True)
    source.relative_to(workspace)
    if (Path(record['source_root']) != source or Path(record['inputs_root']) != inputs
            or (workspace/'workspace.json').is_symlink()
            or any((inputs/name).is_symlink() for name in ('requirement.md', 'environment.json'))
            or file_sha(inputs/'requirement.md') != adapter.REQUIREMENT
            or file_sha(inputs/'environment.json') != adapter.ENVIRONMENT):
        raise ValueError('Unregistered request observation layout or inputs')
    for mount in json.loads((inputs/'environment.json').read_bytes())['public_mounts']:
        archive = inputs/mount['archive']
        if (archive != archive.resolve(strict=True) or not archive.is_relative_to(inputs)
                or not archive.is_file() or mount.get('writable')):
            raise ValueError('Only registered read-only archives are supported')
    dest = source / adapter.VIRTUAL
    if dest.exists() or dest.is_symlink() or dest.resolve() != dest or not dest.parent.is_dir():
        raise ValueError('Request observation overlay must be independent of candidate files')


def command(adapter):
    return ['sh', '-eu', '-c',
            'export CGO_ENABLED=0 GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOENV=off '
            'GOMAXPROCS=2 GOMODCACHE=/work/.contractedge-deps/gomod; '
            'cp /work/go.mod /tmp/request.go.mod; '
            'cp /work/.contractedge-deps/setup/go.sum /tmp/request.go.sum; '
            'go test -p=2 -vet=off -buildvcs=false -mod=readonly -modfile=/tmp/request.go.mod '
            '-overlay=/method-probe/overlay.json -count=1 -run "^TestContractEdgeRequestDelta$" '
            '-v ./' + adapter.PACKAGE + ' >/tmp/ce-output; '
            'sed -n "s/^CE_REQUEST_CAPTURE //p" /tmp/ce-output']


def from_stdout(adapter, body):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate request field')
        return result
    if len(body.encode()) > 4096:
        raise ValueError('Oversized request data')
    try:
        return adapter.compare(json.loads(body, object_pairs_hook=unique))
    except RecursionError as exc:
        raise ValueError('Malformed request structure') from exc


def prepare_mount(runtime_source, extracted):
    """Allow traversal of only the disposable public dependency directories."""
    import os
    root = runtime_source / '.contractedge-deps'
    if root.is_symlink() or extracted.is_symlink():
        raise ValueError('Unexpected linked mount')
    root.chmod(0o755)
    for directory, _, _ in os.walk(extracted, followlinks=False):
        Path(directory).chmod(0o755)
