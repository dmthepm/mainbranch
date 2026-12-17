"""Caller-policy contracts with synthetic credentials and process ancestry."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from mb import connect
from mb.cli import app

runner = CliRunner()
SECRET = "sk_test_synthetic_caller_policy_secret"


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in (
        "HOME",
        "XDG_STATE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "XDG_RUNTIME_DIR",
    ):
        monkeypatch.setenv(name, str(tmp_path / name))
    for provider in connect.PROVIDERS:
        for name in provider.env_vars:
            monkeypatch.delenv(name, raising=False)
    target = tmp_path / "repo"
    target.mkdir()
    for provider_id in ("stripe", "cloudflare"):
        connect.connect_provider(provider_id, repo=target, token=SECRET)
    ancestry(monkeypatch, "claude")
    monkeypatch.chdir(target)
    return target


def ancestry(monkeypatch: pytest.MonkeyPatch, parent: str) -> None:
    table = {os.getppid(): (12345678, "bash"), 12345678: (0, parent)}
    monkeypatch.setattr(connect, "_process_info", lambda pid: table[pid])


def policy(repo: Path, value: Any) -> None:
    config = connect._read_config(repo)
    config["caller_policy"] = value
    connect._write_config(repo, config)


def invoke(repo: Path, verb: str, provider: str = "stripe", *extra: str) -> Any:
    args = ["connect", verb, provider, "--repo", str(repo)]
    args += ["--print"] if verb == "token" else ["--", sys.executable, "-c", "pass"]
    return runner.invoke(app, [*args, *extra])


def rows() -> list[dict[str, Any]]:
    text = connect.audit_path().read_text()
    for value in (SECRET, hashlib.sha256(SECRET.encode()).hexdigest(), "private-env-value"):
        assert value not in text
    return [json.loads(line) for line in text.splitlines()]


def assert_refused(result: Any, rule: str, code: int = 3) -> None:
    assert result.exit_code == code, result.output
    assert result.stdout == ""
    assert rule in result.stderr
    assert "mb connect policy" in result.stderr
    assert "docs/connect.md" in result.stderr
    assert len(rows()) == 1
    assert rows()[0]["result"] == "refused"
    assert rows()[0]["reason"] == rule
    assert rows()[0]["exit_code"] == code
    assert rows()[0]["policy"] == "refused"


def test_caller_resolution() -> None:
    start = os.getppid()
    table = {
        start: (10000001, "/bin/bash"),
        10000001: (10000002, "/opt/claude"),
        10000002: (0, "codex"),
    }
    assert (
        connect.resolve_caller({"claude": [], "codex": []}, process_table=table.__getitem__)
        == "claude"
    )
    assert connect.resolve_caller({}, process_table=table.__getitem__) == "bash"
    assert (
        connect.resolve_caller({}, process_table=lambda _: (_ for _ in ()).throw(OSError())) == ""
    )
    calls = []

    def deep(pid: int) -> tuple[int, str]:
        calls.append(pid)
        return pid + 1, "bash"

    assert connect.resolve_caller({"claude": []}, process_table=deep) == "bash"
    assert len(calls) == 8


def test_process_info_platforms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    run = Mock(return_value=subprocess.CompletedProcess([], 0, " 12 /opt/example/claude\n"))
    monkeypatch.setattr(subprocess, "run", run)
    assert connect._process_info(99) == (12, "/opt/example/claude")
    assert run.call_args.args[0] == ["ps", "-o", "ppid=,comm=", "-p", "99"]
    monkeypatch.setattr(sys, "platform", "linux")
    read_text = Mock(side_effect=["99 (name with ) parens) S 12 1 1", "claude\n"])
    monkeypatch.setattr(Path, "read_text", read_text)
    assert connect._process_info(99) == (12, "claude")
