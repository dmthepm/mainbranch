"""`mb connect remove`: confirm, delete metadata and credential, fail closed."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from mb import cli
from mb import connect as c
from mb.cli import app
from mb.credential_store import CredentialStoreError, SecretStore

runner = CliRunner()
SECRET = "acme-candles-fixture-credential"


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    target = tmp_path / "acme-candles"
    target.mkdir()
    return target


def connect(repo: Path, scope: str = "repo") -> str:
    result = c.connect_provider("cloudflare", repo=repo, token=SECRET, scope=scope)
    entry = c._read_config(repo)["providers"].get("cloudflare") or c._user_scope_provider_entry(
        c._read_config(repo)["repo_id"], "cloudflare"
    )
    assert result["ok"]
    assert entry is not None
    return str(entry["secrets"]["api_token"]["ref"])


def stored(ref: str) -> bool:
    return SecretStore("local-file").probe(ref).present


def remove(repo: Path, *args: str, tty: bool = False, answer: str = "") -> Any:
    with patch.object(cli, "_stdin_is_tty", lambda: tty):
        return runner.invoke(
            app, ["connect", "remove", "cloudflare", "--repo", str(repo), *args], input=answer
        )


def _foreign_ref(value: str = "rowan-vale-other-business-credential") -> str:
    ref = c._secret_ref("other-business-repo-id", "cloudflare", "api_token")
    SecretStore("local-file").set(ref, value)
    return ref


def _delete_then_lose_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    real_delete = SecretStore.delete

    def delete_then_raise(self: SecretStore, target: str, *args: Any, **kwargs: Any) -> None:
        real_delete(self, target, *args, **kwargs)
        raise CredentialStoreError("credential_store_timeout")

    monkeypatch.setattr(SecretStore, "delete", delete_then_raise)


def _write_then_raise_once(monkeypatch: pytest.MonkeyPatch, *, restore_fails: bool) -> None:
    """The first config write lands and still raises; a later one works or is lost."""
    real_write = c._write_config
    calls: list[int] = []

    def write(repo: Path, config: dict[str, Any]) -> Path:
        calls.append(1)
        if len(calls) == 1:
            real_write(repo, config)
            raise OSError("acknowledgement lost")
        if restore_fails:
            raise OSError("disk full")
        return real_write(repo, config)

    monkeypatch.setattr(c, "_write_config", write)
