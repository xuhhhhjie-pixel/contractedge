"""Exercise the unmodified maintenance route against local synthetic delegates."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
from native_release_score import ROUTE_SCHEMA, run


CASE = "SYNTHETIC-CASE"
WRAPPER_FILE = Path(__file__).resolve().parents[1] / "release/native_file_envelope.py"


def json_to(path, data):
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def asset(root, path):
    return {"path": path.relative_to(root).as_posix(), "sha256": sha(path)}


def prepare(root, old_file_route=False, missing_owner=False, bad_result=False, native_status="PASS", native_exit=0,
            missing_raw=False, hangs=False, timeout_seconds=15):
    root.mkdir()
    incoming = root / "source-native"
    incoming.mkdir()
    adapter = incoming / "adapter.json"
    json_to(adapter, {})
    broken = incoming / "broken"
    broken.write_bytes(b"Synthetic identity")
    patch = root / "candidate.patch"
    patch.write_bytes(b"Synthetic patch identity")
    native_raw = {
        "schema_version": "synthetic.native.file.v1", "case_id": CASE,
        "adapter_sha256": sha(adapter), "patch_sha256": sha(patch) if not bad_result else "0" * 64,
        "source_sha256": sha(broken), "status": native_status, "reason_code": "OBSERVED",
    }
    native_bytes = (json.dumps(native_raw) + "\n").encode()
    runner = incoming / "delegate.py"
    runner.write_text(
        """import argparse, os
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--patch');p.add_argument('--output',type=Path)
out=p.parse_args().output
owner_root=Path(os.environ.get('CE_SCORE_MANAGED_RUNTIME_ROOT',out.parent))
"""
        + ("" if missing_owner else "(owner_root/'owned-container-stage.json').write_text('{}')\n")
        + (("import time\n(owner_root/'fixture-pid').write_text(str(os.getpid()))\ntime.sleep(120)\n") if hangs else "")
        + ("" if missing_raw else f"out.write_bytes({native_bytes!r})\n")
        + f"raise SystemExit({native_exit})\n", encoding="utf-8",
    )
    binding = incoming / "NATIVE.json"
    json_to(binding, {"schema_version": "contractedge.native_file_envelope.v1", "entry": "delegate.py",
                      "assets": {"delegate.py": sha(runner)}})
    envelope = incoming / "envelope.py"
    shutil.copyfile(WRAPPER_FILE, envelope)
    cleanup = incoming / "cleanup.py"
    cleanup.write_text(
        """import argparse,json
from pathlib import Path
p=argparse.ArgumentParser(); p.add_argument('--root',type=Path); root=p.parse_args().root
print(json.dumps({'failures': [], 'reports': [{'status': 'ALREADY_REMOVED', 'state': str(x)} for x in root.rglob('owned-container-*')]}))
""", encoding="utf-8",
    )
    release = root / "native-release-routes"
    release.mkdir()
    json_to(release / (CASE + ".json"), {
        "schema_version": ROUTE_SCHEMA, "case_id": CASE, "broken": asset(root, broken),
        "native_adapter": asset(root, adapter),
        "runner": asset(root, runner if old_file_route else envelope),
        "runner_binding": asset(root, binding), "managed_cleanup": asset(root, cleanup),
        "timeout_seconds": timeout_seconds, "output_kind": "file" if old_file_route else "directory",
        "result": {"schema_version": native_raw["schema_version"],
                   "bindings": {"case_id": "case", "patch_sha256": "patch", "adapter_sha256": "adapter",
                                "source_sha256": "broken"},
                   "statuses": {status: {"reason_codes": ["OBSERVED"], "exit_codes": [exit_code]}
                                for status, exit_code in (("PASS", 0), ("SEMANTIC_FAIL", 1), ("BUILD_FAIL", 1))}},
    })
    return patch, root / "score"


def test_file_output_cannot_deliver_managed_closure(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root, old_file_route=True)
    with pytest.raises(ValueError, match="No native runtime closure"):
        run(root, CASE, patch, output)
    assert json.loads((output / "native-closure.json").read_bytes())["reports"] == []


@pytest.mark.parametrize(("status", "exit_code"), [("PASS", 0), ("SEMANTIC_FAIL", 1), ("BUILD_FAIL", 1)])
def test_directory_envelope_preserves_classification_and_raw_bytes(tmp_path, status, exit_code):
    root = tmp_path / "release"
    patch, output = prepare(root, native_status=status, native_exit=exit_code)
    assert run(root, CASE, patch, output) == exit_code
    assert (output / "native/score.json").read_bytes() == (output / "native/original-native-score.json").read_bytes()
    assert json.loads((output / "score.json").read_bytes())["status"] == status
    assert len(json.loads((output / "native-closure.json").read_bytes())["reports"]) == 1


def test_envelope_does_not_forge_closure(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root, missing_owner=True)
    with pytest.raises(ValueError, match="No native runtime closure"):
        run(root, CASE, patch, output)
    assert not (output / "score.json").exists()


def test_envelope_keeps_no_result_after_process_failure(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root, missing_raw=True, native_exit=2)
    with pytest.raises(FileNotFoundError, match="/native/score.json"):
        run(root, CASE, patch, output)
    assert not (output / "score.json").exists()


def test_envelope_preserves_identity_rejection(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root, bad_result=True)
    with pytest.raises(ValueError, match="Native score result identity mismatch"):
        run(root, CASE, patch, output)
    assert not (output / "score.json").exists()


def test_tampered_delegate_is_rejected(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root)
    (root / "source-native/delegate.py").write_bytes(b"print('mutated delegate')\n")
    with pytest.raises(ValueError, match="Native score output is not the registered"):
        run(root, CASE, patch, output)
    assert not (output / "native").exists()

def test_interruption_kills_native_group_and_preserves_cleanup_root(tmp_path):
    root = tmp_path / "release"
    patch, output = prepare(root, hangs=True, timeout_seconds=2)
    with pytest.raises(subprocess.TimeoutExpired):
        run(root, CASE, patch, output)
    assert json.loads((output / "native-timeout.json").read_bytes())["status"] == "SCORER_TIMEOUT"
    assert len(json.loads((output / "native-closure.json").read_bytes())["reports"]) == 1
    assert not (output / "score.json").exists()
    pid = int((output / "native/fixture-pid").read_text())
    try:
        info = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        pass
    else:
        assert info.rsplit(")", 1)[1].split()[0] == "Z", "Delegate survived process-group interruption"
