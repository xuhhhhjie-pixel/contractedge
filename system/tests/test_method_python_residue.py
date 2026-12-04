"""A real frozen method image must keep implicit Python caches out of the candidate."""
import os
from pathlib import Path
import subprocess
import time

import pytest

from contractedge.graph_repair.harness.common_checks import source_tree_sha
from contractedge.graph_repair.harness.common_runtime import CommonEnvironment


@pytest.mark.skipif(os.environ.get("CE_TEST_METHOD_PYTHON_RESIDUE") != "1",
                    reason="requires the frozen rootless method image")
@pytest.mark.parametrize("source_writable", [True, False])
def test_method_python_import_preserves_candidate_tree(tmp_path, source_writable):
    source, inputs, out = [tmp_path / name for name in ("source", "inputs", "out")]
    for path in (source,inputs,out):
        path.mkdir()
    subprocess.run(["git","init","-q",source], check=True)
    (source / "local_module.py").write_text("def emit():\n    return 'fixture import ok'\n")
    before = source_tree_sha(source)
    deadline = time.monotonic() + 70
    env = CommonEnvironment(
        image=os.environ["CE_TEST_METHOD_IMAGE"], source=source, inputs=inputs, runner=None,
        workspace=tmp_path, out=out, shell_env={}, action_deadline=deadline, final_deadline=deadline,
        profile={"tools":{"public_seconds":20,"shell_seconds":15},
                 "resources":{"memory_bytes":512*1024**2,"cpus":1,"pids":128}},
        source_writable=source_writable,
    )
    try:
        env.start()
        result=env.execute("python3 -c 'import local_module; print(local_module.emit())'")
        assert result["returncode"] == 0, result["output"]
        assert "fixture import ok" in result["output"]
    finally:
        assert env.stop()["status"] == "CONFIRMED"
    caches=list(source.rglob("*.pyc"))
    assert not caches, f"Implicit Python import created candidate bytecode: {caches}"
    assert source_tree_sha(source)==before
