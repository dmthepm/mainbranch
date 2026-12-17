"""Credential release decisions through the CLI, using synthetic local state."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mb import connect
from mb.cli import app

runner = CliRunner()
SECRET = "fixture-credential-only"
FIELDS = {
    "ts",
    "verb",
    "provider",
    "repo_id",
    "scope",
    "result",
    "reason",
    "exit_code",
    "pid",
    "ppid",
    "parent",
    "caller",
    "policy",
    "flags",
}


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for provider in connect.PROVIDERS:
        for name in provider.env_vars:
            monkeypatch.delenv(name, raising=False)
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    target = tmp_path / "repo"
    target.mkdir()
    connect.connect_provider("cloudflare", repo=target, token=SECRET)
    return target


def invoke(repo: Path, verb: str, *args: Any) -> Any:
    return runner.invoke(app, ["connect", verb, "cloudflare", "--repo", str(repo), *args])


def entries() -> list[dict[str, Any]]:
    return [json.loads(line) for line in connect.audit_path().read_text().splitlines()]


def test_audit_scrubs_all_string_fields(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connect, "_audit_parent", lambda: "Bearer fixture-token-for-scrubbing")
    connect.write_release_audit(
        "token",
        "Bearer fixture-token-for-scrubbing",
        repo,
        result="refused",
        flags=[],
        reason="token_print",
        exit_code=3,
    )
    text = connect.audit_path().read_text()
    assert "fixture-token-for-scrubbing" not in text


def test_audit_refuses_fifo_with_a_reader(repo: Path) -> None:
    path = connect.audit_path()
    path.parent.mkdir(parents=True)
    os.mkfifo(path)
    path.chmod(0o640)
    # A waiting reader lets the open succeed, so only the regular-file check can refuse.
    reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(connect.ConnectRefusal, match="audit_unavailable"):
            connect.write_release_audit(
                "token", "cloudflare", repo, result="refused", reason="example", flags=[]
            )
        assert os.read(reader, 1) == b""
    finally:
        os.close(reader)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_concurrent_audit_appends_are_complete_jsonl(repo: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def append(index: int) -> None:
        connect.write_release_audit(
            "token", "cloudflare", repo, result="refused", reason=f"example-{index}", flags=[]
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(40)))
    rows = entries()
    assert len(rows) == 40
    assert {row["reason"] for row in rows} == {f"example-{index}" for index in range(40)}
    assert all(row["provider"] == "cloudflare" for row in rows)
