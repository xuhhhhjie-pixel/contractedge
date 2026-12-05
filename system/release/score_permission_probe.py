"""Original official permission probe, plus a frozen public read sample for empty delivery."""
from pathlib import Path, PurePosixPath
import shlex
import sys

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0,str(SCRIPTS))
import supplemental_score_preflight as preflight


if __name__=='__main__':
    plan = preflight.read(Path(sys.argv[2] if sys.argv[1]=='--recovery-check' else sys.argv[1]))
    if not plan['changed_paths']:
        sample = PurePosixPath(plan['empty_patch_read_sample']['path'])
        digest = plan['empty_patch_read_sample']['sha256']
        if (sample.is_absolute() or '..' in sample.parts or not sample.parts
                or len(digest)!=64 or any(x not in '0123456789abcdef' for x in digest)):
            raise ValueError('A bound public file is required for the empty-patch read probe')
        name = shlex.quote('/work/'+str(sample))
        preflight.PROBE += (
            '\ntest -x /work && test -r '+name+
            '\nactual=$(sha256sum -- '+name+')\ntest "${actual%% *}" = '+shlex.quote(digest)+
            '\nprintf \'SOURCE_SAMPLE_SHA %s\\n\' "$actual"\n')
    raise SystemExit(preflight.main())
