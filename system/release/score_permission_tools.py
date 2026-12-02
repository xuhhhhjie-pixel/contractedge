"""Select only the adapter/tooling bound by a post-seal score freeze."""
from pathlib import Path
import json
import sys


def tools():
    plan=json.loads(Path(sys.argv[1]).read_bytes())
    entry=Path(plan['argv'][1]).resolve(strict=True)
    adapter_path=Path(plan['adapter_path']).resolve(strict=True)
    sys.path.insert(0,str(entry.parent))
    from scorer import artifact_adapter, executor, isolation, patches, model
    for module in (artifact_adapter,executor,isolation,patches,model):
        assert Path(module.__file__).resolve().is_relative_to(entry.parent/'scorer')
    return artifact_adapter.load_artifact_adapter(adapter_path), executor, isolation, patches, model
