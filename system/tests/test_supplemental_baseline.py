"""A Broken HEAD is insufficient if its physical tree is a candidate replay."""
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
try:
    import supplemental_baseline as baseline
finally:
    sys.path.pop(0)


@pytest.fixture
def pristine(tmp_path):
    tree=tmp_path/'actual'
    tree.mkdir()
    (tree/'regular').write_text('before\n')
    (tree/'tool').write_text('script\n')
    (tree/'regular').chmod(0o644)
    (tree/'tool').chmod(0o755)
    (tree/'link').symlink_to('regular')
    tar=tmp_path/'source.tar'
    with tarfile.open(tar,'w') as t:
        t.add(tree,arcname='source')
    return tree,tar


def test_archive_identity_preserves_links_and_executable_bits(pristine):
    tree,tar=pristine
    before=baseline.inventory(tree)
    expected=baseline.archive_inventory(tar)
    baseline.require_identity(expected,before,'Broken')
    assert before['tool']['mode']==0o755
    assert before['link']['content']=='regular'
    assert baseline.inventory(tree)==before


def test_same_head_with_replayed_bytes_is_rejected(pristine,tmp_path):
    tree,tar=pristine
    replay=tmp_path/'replay'
    shutil.copytree(tree,replay,symlinks=True)
    subprocess.run(['git','init','-q'],cwd=replay,check=True)
    subprocess.run(['git','add','-A'],cwd=replay,check=True)
    subprocess.run(['git','-c','user.email=fixture@example.test','-c','user.name=Fixture',
                    'commit','-qm','Broken'],cwd=replay,check=True)
    head=subprocess.check_output(['git','rev-parse','HEAD^{tree}'],cwd=replay)
    subprocess.run(['git','apply','--index','-'],cwd=replay,check=True,input=b'diff --git a/regular b/regular\n--- a/regular\n+++ b/regular\n@@ -1 +1 @@\n-before\n+after\n',umask=0o022)
    assert subprocess.check_output(['git','rev-parse','HEAD^{tree}'],cwd=replay)==head
    before=baseline.inventory(replay)
    with pytest.raises(ValueError,match='regular'):
        baseline.require_identity(baseline.archive_inventory(tar),before,'Broken')
    assert baseline.inventory(replay)==before


@pytest.mark.parametrize('change,needle',[('missing','regular'),('extra','extra'),('content','regular'),
                                          ('type','link'),('mode','tool')])
def test_strict_path_content_type_and_mode_checks(pristine,change,needle):
    tree,tar=pristine
    if change=='missing':
        (tree/'regular').unlink()
    elif change=='extra':
        (tree/'extra').touch()
    elif change=='content':
        (tree/'regular').write_text('different\n')
    elif change=='type':
        (tree/'link').unlink()
        (tree/'link').mkdir()
    else:
        (tree/'tool').chmod(0o644)
    with pytest.raises(ValueError,match=needle):
        baseline.require_identity(baseline.archive_inventory(tar),baseline.inventory(tree),'Broken')


def test_archive_identity_unwraps_an_implicit_single_root(pristine, tmp_path):
    tree, _ = pristine
    archive = tmp_path/'implicit-root.tar'
    with tarfile.open(archive, 'w') as writer:
        for name in ('regular', 'tool', 'link'):
            writer.add(tree/name, arcname=f'source/{name}')
    baseline.require_identity(baseline.archive_inventory(archive), baseline.inventory(tree), 'Broken')


def test_archive_identity_keeps_exact_link_target_text(pristine):
    tree, tar = pristine
    link = tree/'link'
    link.unlink()
    link.symlink_to('./regular')
    with tarfile.open(tar, 'w') as writer:
        writer.add(tree, arcname='source')
    expected = baseline.archive_inventory(tar)
    baseline.require_identity(expected, baseline.inventory(tree), 'Broken')

    link.unlink()
    link.symlink_to('regular')
    with pytest.raises(ValueError, match='link'):
        baseline.require_identity(expected, baseline.inventory(tree), 'Broken')
