"""Bind released R1 Helm scenarios to their exact local image identities."""
import re
import subprocess


ROUTE = 'published-helm'
SUITE = 'published-helm-render'
LOCAL_IMAGE = 'contractedge/r1-helm-cli'


def validate(runtime):
    requested = runtime['runtime_image']
    repository = requested.split('@',1)[0].split(':',1)[0]
    if (repository not in {'alpine/helm', LOCAL_IMAGE}
            or not re.fullmatch(r'.+@sha256:[a-f0-9]{64}', requested)
            or runtime.get('schema_version') != 'contractedge.public_execution.v1'
            or runtime.get('platform') != 'linux/amd64' or runtime.get('network') != 'none'):
        raise ValueError('Invalid published Helm execution identity')
    scenarios = runtime.get('scenarios', [])
    names = [row['name'] for row in scenarios]
    prefix = ['template'] if repository == 'alpine/helm' else ['helm', 'template']
    if (names not in (['trigger','control'], ['trigger','nontrigger-control'])
            or any(row['argv'][:len(prefix)] != prefix or not all(
                   isinstance(value,str) and value for value in row['argv']) for row in scenarios)):
        raise ValueError('Expected the published Helm render scenarios')
    if any(mount.get('writable') for mount in runtime.get('public_mounts', [])):
        raise ValueError('Published Helm render requires read-only public inputs')


def image_reference(requested):
    repository, digest = requested.rsplit('@',1)
    reference = digest if repository.split(':',1)[0] == LOCAL_IMAGE else requested
    observed = subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',reference],
                                       text=True,timeout=15).strip()
    if observed != digest:
        raise ValueError('Published Helm image identity differs')
    return reference
