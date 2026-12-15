"""The actual Live login shell, on both mount modes, with no provider or evaluator."""
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

from contractedge.graph_repair.harness import common_runtime as rt
from contractedge.graph_repair.harness.common_checks import source_tree_sha

IMAGE = "sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d"
POLICY = "pinned-go-tools-v1"


def environment(tmp_path, *, writable=True, image=IMAGE, settings=None):
    source, inputs, out = (tmp_path / name for name in ("source", "inputs", "out"))
    for folder in source, inputs, out:
        folder.mkdir()
    deadline = time.monotonic() + 120
    return rt.CommonEnvironment(
        image=image, source=source, inputs=inputs, runner=None, workspace=tmp_path, out=out,
        shell_env={}, action_deadline=deadline, final_deadline=deadline, source_writable=writable,
        profile={"tools": {"public_seconds": 20, "shell_seconds": 80, **(settings or {})},
                 "resources": {"memory_bytes": 1024**3, "cpus": 1, "pids": 128}},
    )


@pytest.mark.parametrize("image, policy", [(IMAGE, "other"), (IMAGE, None),
                                           ("sha256:" + "c" * 64, POLICY)])
def test_reject_unregistered_shell(tmp_path, image, policy):
    with pytest.raises(ValueError, match="shell environment"):
        environment(tmp_path, image=image, settings={"shell_environment": policy})


@pytest.mark.parametrize("enabled", [False, True])
def test_dispatch_preserves_model_command_and_public_route(monkeypatch, tmp_path, enabled):
    env = environment(tmp_path, settings={"shell_environment": POLICY} if enabled else {})
    env.accepting = True
    calls = []
    def capture(self, command, cwd, *, timeout):
        calls.append(command)
        return {"returncode": 2, "output": "fixture"}
    monkeypatch.setattr(rt.DockerEnvironment, "execute", capture)
    monkeypatch.setattr(env, "public_check", lambda *args: {"output": "public", "returncode": 0})
    cmd = "printf '%s\\n' '$(false)'\nexit 2"
    assert env.execute(cmd)["returncode"] == 2
    assert env.execute("ce-public")["output"] == "public"
    assert len(calls) == 1
    rows = [json.loads(line) for line in (env.out / "tools.jsonl").read_text().splitlines()]
    assert [row["command"] for row in rows] == [cmd, "ce-public"]
    assert "shell_environment" not in rows[1]
    if enabled:
        assert rows[0]["shell_environment"] == POLICY
        assert calls[0] == 'export PATH="/usr/local/go/bin:$PATH"\n' + cmd
        assert env.config.env["GOMODCACHE"] == "/tmp/go-mod"
        assert env.config.env["GOCACHE"] == "/tmp/go-build-cache"
    else:
        assert "shell_environment" not in rows[0]
        assert calls == [cmd]
        assert "GOMODCACHE" not in env.config.env


@pytest.mark.skipif(os.getenv("CE_TEST_PAIRED_GO") != "1", reason="requires the pinned rootless Go image")
@pytest.mark.parametrize("writable", [True, False])
def test_offline_go_uses_the_same_sandbox_and_leaves_no_source_residue(tmp_path, writable):
    env = environment(tmp_path, writable=writable, settings={"shell_environment": POLICY})
    subprocess.run(["git", "init", "-q", str(env.source)], check=True)
    (env.source / "go.mod").write_text("module example.org/isolated\n\ngo 1.23\n")
    (env.source / "small.go").write_text("package small\n\nconst Value = 7\n")
    before = source_tree_sha(env.source)
    try:
        env.start()
        command = """set -eu
test "$(command -v go)" = /usr/local/go/bin/go
test "$(command -v gofmt)" = /usr/local/go/bin/gofmt
test "$(go env GOMODCACHE)" = /tmp/go-mod
test "$(go env GOCACHE)" = /tmp/go-build-cache
test "$(stat -f -c '%S %b' /tmp)" = "4096 65536"
mkdir -p "$(go env GOMODCACHE)"
touch "$(go env GOMODCACHE)/writable"
test -z "$(gofmt -l small.go)"
go version
GOPROXY=off go test -vet=off ./...
"""
        result = env.execute(command)
        assert result["returncode"] == 0, result["output"]
        assert "go1.26.8" in result["output"]
        assert "example.org/isolated" in result["output"]
        assert env.execute("command -v go")["output"].strip() == "/usr/local/go/bin/go"
    finally:
        assert env.stop()["status"] == "CONFIRMED"
    assert source_tree_sha(env.source) == before
