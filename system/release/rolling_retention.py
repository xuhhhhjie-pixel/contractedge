"""Archive the duplicate clean replay after terminal ordinary scoring."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.source.snapshot import compute_snapshot

POLICY = 'rolling-retention-v1'
FIELD = 'rolling_retention'
RECEIPT = 'ROLLING_REPLAY.json'
ARCHIVE = 'clean-replay.tar.gz'
TOMBSTONE = '.rolling-replay-removal'


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing or redirected retention evidence')
    return json.loads(path.read_bytes())


def sync(root):
    with_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(with_fd)
    finally:
        os.close(with_fd)


def identity(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError('Refusing to release an unowned or redirected replay tree')
    return [info.st_dev, info.st_ino]


def check_mounts(path):
    def unescape(value):
        return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), value)

    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount = Path(unescape(line.split()[4]))
        if mount.is_relative_to(path):
            raise ValueError('Replay tree contains a mounted path')


def check_archive_capacity(path):
    required = 1024**2
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            item = (Path(root) / name).lstat()
            if not (stat.S_ISREG(item.st_mode) or stat.S_ISDIR(item.st_mode) or stat.S_ISLNK(item.st_mode)):
                raise ValueError('Replay tree contains an unsupported filesystem entry')
            required += item.st_size + item.st_size // 64 + 4096
    capacity = os.statvfs(path)
    if capacity.f_bavail * capacity.f_frsize < required or capacity.f_favail < 3:
        raise ValueError('Insufficient workspace to archive replay without deleting original')


def replay_root(live, *, must_exist=True):
    parent = live/'clean-broken'
    outer = parent/'source'
    path = Path(read(parent/'workspace.json')['source_root'])
    if (not path.is_absolute() or '..' in path.parts or not path.is_relative_to(outer)
            or (must_exist and (path.resolve(strict=True) != path or not path.is_dir()))):
        raise ValueError('Replay workspace escaped the canonical source directory')
    return path


def bound_snapshot(live, delivery):
    """Return the replay snapshot from a verified post-score archive receipt."""
    marker, artifact = live/RECEIPT, live/ARCHIVE
    if not marker.exists() and not marker.is_symlink():
        return None
    record = read(marker)
    snapshot = record.get('snapshot_id')
    if (record.get('policy') != POLICY or record.get('live_id') != live.name
            or record.get('delivery_sha256') != file_sha(live/'delivery.json')
            or record.get('physical_sha256') != delivery.get('final_source_sha256')
            or record.get('patch_sha256') != file_sha(live/'candidate.patch')
            or record.get('workspace_sha256') != file_sha(live/'clean-broken/workspace.json')
            or not isinstance(snapshot,str) or not re.fullmatch('[0-9a-f]{64}',snapshot)
            or artifact.is_symlink() or not artifact.is_file() or file_sha(artifact) != record.get('archive_sha256')):
        raise ValueError('Archived replay identity is missing or changed')
    return snapshot


def run_tar(*args):
    subprocess.run(['tar', *args], check=True, timeout=240, capture_output=True,
                   env={key:os.environ[key] for key in ('PATH','LANG') if key in os.environ})


def compact(live, score, *, require_closed):
    """Validate terminal evidence, archive, then remove only the replay source."""
    if not live.is_absolute() or live.resolve(strict=True) != live or not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError('Rolling retention needs a canonical root and safe recursive removal')
    identity(live)
    require_closed()
    delivery = read(live/'delivery.json')
    result = read(score/'RESULT.json')
    if (delivery.get('status') not in ('SEALED','EMPTY_PATCH')
            or delivery.get('candidate_tree') != delivery.get('replay_tree')
            or result.get('status') not in ('PASS','SEMANTIC_FAIL')
            or result.get('patch_sha256') != delivery.get('patch_sha256')
            or file_sha(live/'candidate.patch') != delivery.get('patch_sha256')):
        raise ValueError('Rolling retention requires confirmed delivery and closed independent scoring')
    parent = live/'clean-broken'
    identity(parent)
    source, tombstone = parent/'source', parent/TOMBSTONE
    artifact, marker = live/ARCHIVE, live/RECEIPT
    if marker.exists() or marker.is_symlink():
        bound_snapshot(live, delivery)
        record = read(marker)
        if record.get('score_sha256') != file_sha(score/'RESULT.json') or record.get('score_id') != score.name:
            raise ValueError('Rolling retention score receipt changed')
    else:
        physical = delivery['final_source_sha256']
        tree_id = identity(source)
        if tombstone.exists() or tombstone.is_symlink() or artifact.exists() or artifact.is_symlink():
            raise ValueError('Incomplete archive needs inspection; replay preserved')
        check_mounts(source)
        if tree_id[0] != live.stat().st_dev or source_tree_sha(replay_root(live)) != physical:
            raise ValueError('Rolling retention replay differs from sealed source')
        check_archive_capacity(source)
        snapshot = compute_snapshot(replay_root(live)).snapshot_id
        with NamedTemporaryFile(dir=live) as tmp:
            run_tar('--create','--gzip','--file',tmp.name,'--one-file-system','--directory',str(parent),'source')
            run_tar('--compare','--gzip','--file',tmp.name,'--directory',str(parent),'source')
            if identity(source) != tree_id or source_tree_sha(replay_root(live)) != physical:
                raise ValueError('Rolling retention replay changed during archive')
            os.fsync(tmp.fileno())
            os.link(tmp.name,artifact)
        record = {'policy':POLICY,'live_id':live.name,'score_id':score.name,
                  'delivery_sha256':file_sha(live/'delivery.json'),'score_sha256':file_sha(score/'RESULT.json'),
                  'physical_sha256':physical,'snapshot_id':snapshot,'patch_sha256':delivery['patch_sha256'],
                  'archive_sha256':file_sha(artifact),'replay_identity':tree_id,
                  'workspace_sha256':file_sha(parent/'workspace.json')}
        with NamedTemporaryFile(dir=live) as tmp:
            tmp.write((json.dumps(record,sort_keys=True)+'\n').encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name,marker)
        sync(live)

    if source.exists() or source.is_symlink():
        check_mounts(source)
        if (tombstone.exists() or tombstone.is_symlink() or identity(source) != record['replay_identity']
                or source_tree_sha(replay_root(live)) != record['physical_sha256']):
            raise ValueError('Rolling retention cannot identify the original replay for release')
        source.rename(tombstone)
        sync(parent)
    if tombstone.exists() or tombstone.is_symlink():
        check_mounts(tombstone)
        if identity(tombstone) != record['replay_identity']:
            raise ValueError('Rolling retention cleanup path identity changed')
        shutil.rmtree(tombstone)
        sync(parent)
    return record
