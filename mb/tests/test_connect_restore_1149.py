"""Storing a secret again keeps the provider's metadata and account label (#1149)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from typer.testing import CliRunner

from mb import connect as connect_mod
from mb import google_connect as google_connect_mod
from mb.cli import app

runner = CliRunner()


def _env(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    for provider in connect_mod.PROVIDERS:
        for env_var in provider.env_vars:
            monkeypatch.delenv(env_var, raising=False)
    repo = tmp_path / "biz"
    repo.mkdir()
    return repo


def _store(
    repo: Path, provider: str, *extra: str, custom: bool = False, token: str = "new-token"
) -> dict[str, Any]:
    args = ["connect", provider, "--repo", str(repo), "--token", token, "--json", *extra]
    if custom:
        args.append("--custom")
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert token not in result.output
    payload: dict[str, Any] = json.loads(result.stdout)
    return payload


def _entry(repo: Path, provider: str) -> dict[str, Any]:
    data = yaml.safe_load((repo / ".mb" / "connect.yaml").read_text(encoding="utf-8"))
    entry: dict[str, Any] = data["providers"][provider]
    return entry


def _first(repo: Path, provider: str, *, custom: bool = False) -> dict[str, Any]:
    return _store(
        repo,
        provider,
        "--account",
        "Example Co",
        "--metadata",
        "account_id=acct-1",
        "--metadata",
        "api_user=svc",
        custom=custom,
        token="first-token",
    )


def test_user_scope_restore_keeps_record_from_another_workspace(tmp_path, monkeypatch) -> None:
    repo = _env(monkeypatch, tmp_path)
    other = tmp_path / "workspace"
    other.mkdir()
    monkeypatch.setattr(
        connect_mod,
        "_git_output",
        lambda _repo, args: (
            "git@github.com:acme/business.git"
            if args == ["config", "--local", "--get", "remote.origin.url"]
            else ""
        ),
    )
    connect_mod.connect_provider(
        "examplehook",
        repo,
        token="first-token",
        account_label="Example Co",
        metadata_pairs=["account_id=acct-1"],
        scope="user",
        custom=True,
    )
    result = connect_mod.connect_provider(
        "examplehook", other, token="new-token", scope="user", custom=True
    )
    entry = _entry(other, "examplehook")
    assert entry["account_label"] == "Example Co"
    assert entry["metadata"] == {"account_id": "acct-1"}
    assert result["reconnect"]["account_label"] == "kept"
    # The same repo, scope user, keeps its own record too.
    connect_mod.connect_provider("examplehook", repo, token="third-token", scope="user")
    assert _entry(repo, "examplehook")["metadata"] == {"account_id": "acct-1"}


def _edit(repo: Path, *args: str, ok: bool = True) -> dict[str, Any]:
    result = runner.invoke(app, ["connect", "examplehook", "--repo", str(repo), "--json", *args])
    assert (result.exit_code == 0) == ok, result.output
    payload: dict[str, Any] = json.loads(result.stdout)
    return payload


def _restore_refusal(repo: Path, kept_mode: str, key_prefix: str) -> dict[str, Any]:
    other = "test" if kept_mode == "live" else "live"
    _store(repo, "stripe", "--metadata", f"mode={kept_mode}", token=f"sk_{kept_mode}_" + "a" * 24)
    result = runner.invoke(
        app,
        ["connect", "stripe", "--repo", str(repo), "--token", key_prefix + "a" * 24, "--json"],
    )
    assert result.exit_code != 0
    assert _entry(repo, "stripe")["metadata"] == {"mode": kept_mode}
    assert f"sk_{other}_" + "a" * 24 not in result.output
    payload: dict[str, Any] = json.loads(result.stdout)
    return payload


def test_reconnect_lists_drop_secret_shaped_keys_in_every_list() -> None:
    sentinel = "ghp_" + "B" * 36
    other = "ghp_" + "C" * 36
    changes = connect_mod._reconnect_changes(
        {"metadata": {sentinel: "x", other: "y", "account_id": "a"}},
        "",
        {sentinel: "x", "ghp_" + "D" * 36: "z", "account_id": "b"},
    )
    assert changes["metadata"] == {"kept": [], "set": ["account_id"], "removed": []}


def test_google_merge_unchanged() -> None:
    merged = google_connect_mod.merge_oauth_metadata(
        {"ga4_property_id": "123456789", "search_console_site": "sc-domain:example.com", "x": ""},
        {"ga4_property_id": "", "search_console_site": "sc-domain:other.example"},
    )
    assert merged == {"search_console_site": "sc-domain:other.example"}
