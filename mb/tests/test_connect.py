"""``mb connect`` provider and credential foundation."""

from __future__ import annotations

import email.message
import hashlib
import io
import json
import os
import random
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from typer.testing import CliRunner

from mb import codex as codex_mod
from mb import connect as connect_mod
from mb import credential_store as credential_store_mod
from mb import http_safe as http_safe_mod
from mb.cli import app
from tests.connect_binding import bind_folder

runner = CliRunner()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _local_secret_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    for provider in connect_mod.PROVIDERS:
        for env_var in provider.env_vars:
            monkeypatch.delenv(env_var, raising=False)


def _connect_meta_ready_prereqs(monkeypatch) -> None:
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")


def _fake_meta_which(name: str) -> str | None:
    if name in {"meta", "python3.12"}:
        return f"/usr/bin/{name}"
    return None


def test_meta_status_preserves_stale_metadata_but_reports_missing_secret(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    repo = tmp_path / "biz"
    repo.mkdir()
    config_path = repo / ".mb" / "connect.yaml"
    config_path.parent.mkdir()
    config_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "repo_id": "repo",
                "providers": {
                    "meta": {
                        "provider": "meta",
                        "connected": True,
                        "account_label": "Old Meta",
                        "metadata": {"ad_account_id": "act_123"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    bind_folder(repo, "repo")
    status = connect_mod.status_provider("meta", repo)

    assert status["state"] == "missing_secret"
    assert status["connected"] is True
    assert status["repair_command"] == ("mb connect meta --metadata ad_account_id=<act_id>")
    assert status["metadata"] == {"ad_account_id": "act_123"}

    aggregate = connect_mod.status_all(repo)
    assert aggregate["ok"] is False
    assert aggregate["summary"]["configured"] == 1
    assert aggregate["summary"]["needs_repair"] == 1
    assert aggregate["providers"][0]["state"] == "missing_secret"

    check = connect_mod.doctor_check(repo, status=aggregate)
    assert check["ok"] is False
    assert "meta" in check["detail"]


def test_connect_test_meta_missing_cli_has_python312_repair(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test"],
    )

    result = connect_mod.test_provider(
        "meta",
        repo,
        which_func=lambda name: "/usr/bin/python3.12" if name == "python3.12" else None,
        command_runner=lambda args, cwd=None, timeout=5.0: {
            "ok": True,
            "returncode": 0,
            "stdout": "3.12\n",
            "stderr": "",
        },
    )

    assert result["ok"] is False
    assert result["status"]["state"] == "missing_cli"
    assert result["status"]["repair_command"] == (
        "pipx install --python <python3.12-or-newer> meta-ads"
    )


def test_connect_test_meta_uses_installed_cli_before_python_repair(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "version_info", (3, 11))
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test"],
    )
    calls: list[list[str]] = []

    def fake_run(
        args: list[str],
        cwd: Path | None = None,
        timeout: float = 5.0,
        *,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        calls.append(args)
        if args == ["meta", "--version"]:
            return {"ok": True, "returncode": 0, "stdout": "meta 1.0.1\n", "stderr": ""}
        return {"ok": True, "returncode": 0, "stdout": "{}\n", "stderr": ""}

    result = connect_mod.test_provider(
        "meta",
        repo,
        which_func=lambda name: "/opt/pipx/bin/meta" if name == "meta" else None,
        command_runner=fake_run,
    )

    assert result["ok"] is True
    assert result["status"]["state"] == "ready"
    assert calls[0] == ["meta", "--version"]
    assert all("python" not in call[0] for call in calls)


def test_connect_test_meta_read_only_smoke_passes_with_sanitized_env(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test", "business_id=biz_test"],
    )
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(
        args: list[str],
        cwd: Path | None = None,
        timeout: float = 5.0,
        *,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if args == ["meta", "--version"]:
            return {"ok": True, "returncode": 0, "stdout": "meta 1.0.1\n", "stderr": ""}
        calls.append((args, env or {}))
        return {"ok": True, "returncode": 0, "stdout": "{}\n", "stderr": ""}

    result = connect_mod.test_provider(
        "meta",
        repo,
        which_func=_fake_meta_which,
        command_runner=fake_run,
    )

    assert result["ok"] is True
    assert result["status"]["state"] == "ready"
    assert [call[0] for call in calls] == [
        ["meta", "auth", "status"],
        ["meta", "-o", "json", "ads", "adaccount", "list"],
        ["meta", "-o", "json", "ads", "campaign", "list"],
        [
            "meta",
            "-o",
            "json",
            "ads",
            "insights",
            "get",
            "--fields",
            "spend,impressions,clicks,ctr,cpc",
        ],
        ["meta", "-o", "json", "ads", "dataset", "list"],
    ]
    assert calls[0][1]["ACCESS_TOKEN"] == "meta-secret-token"
    assert calls[0][1]["AD_ACCOUNT_ID"] == "act_test"
    assert calls[0][1]["BUSINESS_ID"] == "biz_test"
    assert "meta-secret-token" not in json.dumps(result)


def test_connect_test_meta_admin_approval_state(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test"],
    )

    def fake_run(
        args: list[str],
        cwd: Path | None = None,
        timeout: float = 5.0,
        *,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if args == ["meta", "--version"]:
            return {"ok": True, "returncode": 0, "stdout": "meta 1.0.1\n", "stderr": ""}
        return {
            "ok": False,
            "returncode": 1,
            "stdout": "",
            "stderr": "Waiting for another business admin approval.",
        }

    result = connect_mod.test_provider(
        "meta",
        repo,
        which_func=_fake_meta_which,
        command_runner=fake_run,
    )

    assert result["ok"] is False
    assert result["status"]["state"] == "waiting_for_admin_approval"
    assert result["status"]["summary"] == (
        "Meta needs another business admin to approve this connection."
    )
    assert result["status"]["repair"] == (
        "Meta needs another business admin to approve this connection. Nothing is broken locally."
    )


def test_connect_test_meta_read_smoke_failure_state(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test"],
    )
    calls: list[list[str]] = []

    def fake_run(
        args: list[str],
        cwd: Path | None = None,
        timeout: float = 5.0,
        *,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if args == ["meta", "--version"]:
            return {"ok": True, "returncode": 0, "stdout": "meta 1.0.1\n", "stderr": ""}
        calls.append(args)
        ok = args == ["meta", "auth", "status"]
        return {
            "ok": ok,
            "returncode": 0 if ok else 1,
            "stdout": "{}\n" if ok else "",
            "stderr": "" if ok else "permission denied",
        }

    result = connect_mod.test_provider(
        "meta",
        repo,
        which_func=_fake_meta_which,
        command_runner=fake_run,
    )

    assert result["ok"] is False
    assert result["status"]["state"] == "read_smoke_failed"
    assert calls == [
        ["meta", "auth", "status"],
        ["meta", "-o", "json", "ads", "adaccount", "list"],
    ]


def test_status_peek_exposes_meta_integration_state(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "meta",
        repo=repo,
        token="meta-secret-token",
        metadata_pairs=["ad_account_id=act_test"],
    )

    result = runner.invoke(app, ["status", str(repo), "--json", "--peek"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    meta = payload["integrations"]["providers"][0]
    assert meta["provider"] == "meta"
    assert meta["state"] == "unvalidated"
    assert meta["repair_command"] == "mb connect test meta"
    assert "meta-secret-token" not in result.stdout


def test_connect_status_filters_hand_edited_secret_like_metadata(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "cloudflare",
        repo=repo,
        token="cf-test-token",
        account_label="Acme CF",
        metadata_pairs=["account_id=acct_123"],
    )
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["providers"]["cloudflare"]["account_label"] = "sk-live-label-secret"
    config["providers"]["cloudflare"]["metadata"]["api_key"] = "sk-live-metadata-secret"
    config["providers"]["cloudflare"]["metadata"]["zone_id"] = "zone_456"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

    status = connect_mod.status_provider("cloudflare", repo=repo)

    assert status["safe_to_share"] is True
    assert status["account_label"] == connect_mod.SECRET_REPLACEMENT
    assert status["metadata"] == {"account_id": "acct_123", "zone_id": "zone_456"}
    assert "sk-live" not in json.dumps(status)
    assert "api_key" not in status["metadata"]


def test_connect_repo_identity_is_stable_across_worktrees(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    first = tmp_path / "biz-one"
    second = tmp_path / "biz-two"
    first.mkdir()
    second.mkdir()

    def fake_git(repo: Path, args: list[str]) -> str:
        if args == ["config", "--local", "--get", "remote.origin.url"]:
            return "git@github.com:acme/business.git"
        return ""

    monkeypatch.setattr(connect_mod, "_git_output", fake_git)

    connect_mod.connect_provider("cloudflare", repo=first, token="first-token")
    connect_mod.connect_provider("cloudflare", repo=second, token="second-token")

    first_config = yaml.safe_load((first / ".mb" / "connect.yaml").read_text(encoding="utf-8"))
    second_config = yaml.safe_load((second / ".mb" / "connect.yaml").read_text(encoding="utf-8"))
    assert first_config["repo_id"] == second_config["repo_id"]
    assert first_config["repo_identity"]["source"] == "git_remote"
    assert (
        first_config["providers"]["cloudflare"]["secrets"]["api_token"]["ref"]
        == second_config["providers"]["cloudflare"]["secrets"]["api_token"]["ref"]
    )


def test_connect_normalizes_common_remote_protocol_variants() -> None:
    assert connect_mod._normalized_remote("git@gitlab.com:team/business.git") == (
        "https://gitlab.com/team/business"
    )
    assert connect_mod._normalized_remote("ssh://git@gitlab.com/team/business.git") == (
        "https://gitlab.com/team/business"
    )
    assert connect_mod._normalized_remote("https://gitlab.com/team/business.git") == (
        "https://gitlab.com/team/business"
    )


def test_connect_redacts_secret_material_from_provider_errors() -> None:
    codes, messages = connect_mod._extract_upstream_errors(
        {
            "errors": [
                {
                    "code": "bad_auth",
                    "message": "Invalid access token cf-secret-token for request",
                },
                {"message": "Authorization: Bearer sk-live-secret"},
                {"message": "api_key=plain-secret-value"},
            ]
        },
        secret_values=("cf-secret-token", "sk-live-secret", "plain-secret-value"),
    )

    serialized = json.dumps({"codes": codes, "messages": messages})
    assert "cf-secret-token" not in serialized
    assert "sk-live-secret" not in serialized
    assert "plain-secret-value" not in serialized
    assert messages == [
        "Invalid access token <redacted> for request",
        "Authorization: Bearer <redacted>",
        "api_key=<redacted>",
    ]


def test_github_context_distinguishes_missing_remote(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        connect_mod.shutil,  # type: ignore[attr-defined]
        "which",
        lambda name: "/usr/bin/gh" if name == "gh" else "",
    )

    def fake_run(args: list[str], cwd: Path | None = None, timeout: float = 5.0) -> dict[str, Any]:
        if args[:3] == ["gh", "auth", "status"]:
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        if args[:3] == ["git", "rev-parse", "--is-inside-work-tree"]:
            return {"ok": True, "returncode": 0, "stdout": "true\n", "stderr": ""}
        if args[:4] == ["git", "config", "--get", "remote.origin.url"]:
            return {"ok": False, "returncode": 1, "stdout": "", "stderr": ""}
        raise AssertionError(args)

    monkeypatch.setattr(connect_mod, "_run_command", fake_run)

    context = connect_mod.github_context(tmp_path)

    assert context["ok"] is False
    assert context["state"] == "missing_github_remote"
    assert context["repair_command"] == "gh repo create --source . --remote origin --push"


def test_github_context_trusts_repo_view_when_auth_status_is_stale(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        connect_mod.shutil,  # type: ignore[attr-defined]
        "which",
        lambda name: "/usr/bin/gh" if name == "gh" else "/usr/bin/git",
    )

    def fake_run(args: list[str], cwd: Path | None = None, timeout: float = 5.0) -> dict[str, Any]:
        if args[:3] == ["git", "rev-parse", "--is-inside-work-tree"]:
            return {"ok": True, "returncode": 0, "stdout": "true\n", "stderr": ""}
        if args[:4] == ["git", "config", "--get", "remote.origin.url"]:
            return {
                "ok": True,
                "returncode": 0,
                "stdout": "https://github.com/dmthepm/acme.git\n",
                "stderr": "",
            }
        if args[:3] == ["gh", "auth", "status"]:
            return {"ok": False, "returncode": 1, "stdout": "", "stderr": "stale token"}
        if args[:3] == ["gh", "repo", "view"]:
            return {
                "ok": True,
                "returncode": 0,
                "stdout": '{"nameWithOwner":"dmthepm/acme"}\n',
                "stderr": "",
            }
        raise AssertionError(args)

    monkeypatch.setattr(connect_mod, "_run_command", fake_run)

    context = connect_mod.github_context(tmp_path)

    assert context["ok"] is True
    assert context["state"] == "ready_reachable"
    assert context["repo"] == "dmthepm/acme"
    assert context["auth_status_ok"] is False
    assert context["repo_view_ok"] is True


def test_status_all_reuses_supplied_github_context(monkeypatch, tmp_path: Path) -> None:
    context = {
        "ok": True,
        "state": "ready",
        "summary": "cached GitHub context",
        "repair": "",
        "repair_command": "",
        "safe_to_share": True,
    }

    def fail_context(repo: Path) -> dict[str, Any]:
        raise AssertionError("github_context should not be recomputed")

    monkeypatch.setattr(connect_mod, "github_context", fail_context)

    status = connect_mod.status_all(tmp_path, github=context)

    assert status["github"] == context


def test_checked_connect_config_path_rejects_outside_boundary(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "biz"
    outside = tmp_path / "outside" / "connect.yaml"
    repo.mkdir()
    outside.parent.mkdir()
    monkeypatch.setattr(connect_mod, "_config_path", lambda repo: outside)

    with pytest.raises(connect_mod.ConfigBoundaryError) as exc_info:
        connect_mod.status_all(repo)

    assert str(exc_info.value) == (
        "Refusing to use .mb/connect.yaml because it is outside the selected repo boundary."
    )
    assert str(tmp_path) not in str(exc_info.value)


def test_checked_connect_config_path_rejects_invalid_local_state_directory(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "biz"
    repo.mkdir()
    (repo / ".mb").write_text("not a directory", encoding="utf-8")

    with pytest.raises(connect_mod.ConfigBoundaryError, match="local state directory is invalid"):
        connect_mod.status_all(repo)


def test_doctor_and_status_include_integration_state(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "hledger",
        repo=repo,
        metadata_pairs=[
            "journal_path=.mb/private/books/main.journal",
            "vault_path=.mb/private/books/",
        ],
    )

    doctor_report = runner.invoke(app, ["doctor", str(repo), "--json"])
    doctor_payload = json.loads(doctor_report.stdout)
    assert doctor_payload["integrations"]["summary"]["configured"] == 1
    assert "integration-credentials" in {check["name"] for check in doctor_payload["checks"]}

    status_report = runner.invoke(app, ["status", str(repo), "--json"])
    assert status_report.exit_code == 0
    status_payload = json.loads(status_report.stdout)
    assert status_payload["integrations"]["summary"]["healthy"] == 1


def _fake_native_store(monkeypatch, state: str) -> None:
    monkeypatch.setattr(credential_store_mod.platform, "system", lambda: "Darwin")  # type: ignore[attr-defined]
    monkeypatch.setattr(
        credential_store_mod,
        "_run_helper",
        lambda backend, action, **kwargs: {"state": state},
    )


def test_macos_keychain_write_failure_reports_sanitized_auth_classification(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "macos-keychain")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    _fake_native_store(monkeypatch, "auth-failed")
    repo = tmp_path / "biz"
    repo.mkdir()

    with pytest.raises(connect_mod.KeychainError) as excinfo:
        connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")

    message = str(excinfo.value)
    assert excinfo.value.reason == "keychain_auth_failed"
    assert "rejected credential access" in message
    assert "Nothing was stored" in message
    assert "Do not reset or delete the login keychain" in message
    assert "re_secret_token" not in message
    assert "auth-failed" not in message


def test_locked_keychain_status_distinguishes_backend_failure_from_missing_secret(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["providers"]["resend"]["secrets"]["api_key"]["backend"] = "macos-keychain"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _fake_native_store(monkeypatch, "auth-failed")

    status = connect_mod.status_provider("resend", repo)

    assert status["state"] == "backend_unavailable"
    assert status["ok"] is False
    assert status["secrets"]["api_key"]["backend_ok"] is False
    assert status["secrets"]["api_key"]["backend_state"] == "keychain_auth_failed"
    assert "Do not reset or delete the login keychain" in status["repair"]
    # The old advice — rerun the same connect command — cannot work here.
    assert "--token-stdin" not in status["repair_command"]


def test_missing_keychain_item_still_reports_missing_secret(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["providers"]["resend"]["secrets"]["api_key"]["backend"] = "macos-keychain"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _fake_native_store(monkeypatch, "missing")

    status = connect_mod.status_provider("resend", repo)

    assert status["state"] == "missing_secret"
    assert status["secrets"]["api_key"]["backend_ok"] is True


def test_status_briefing_leads_with_backend_failure(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["providers"]["resend"]["secrets"]["api_key"]["backend"] = "macos-keychain"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _fake_native_store(monkeypatch, "auth-failed")

    check = connect_mod.doctor_check(repo)

    assert check["ok"] is False
    assert "credential backend is unhealthy" in check["detail"]
    assert "Do not reset or delete the login keychain" in check["repair"]


def test_keychain_health_reports_locked_without_raw_output(monkeypatch) -> None:
    _fake_native_store(monkeypatch, "locked")

    health = connect_mod.credential_backend_health("macos-keychain")

    assert health["ok"] is False
    assert health["state"] == "keychain_locked"
    assert health["repair_command"].startswith("security unlock-keychain")
    assert "remote session" in health["repair"]


def _token_subprocess_env(tmp_path: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not any(key in provider.env_vars for provider in connect_mod.PROVIDERS)
    }
    env["MB_CONNECT_SECRET_BACKEND"] = "local-file"
    env["MAINBRANCH_HOME"] = str(tmp_path / "home")
    env["MB_FEEDBACK_LOG"] = "0"
    return env


def test_refuse_raises_named_rule() -> None:
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        connect_mod._refuse("example_rule", "do the other thing")

    assert caught.value.rule == "example_rule"
    assert str(caught.value) == "do the other thing"
    assert isinstance(caught.value, ValueError)


def _env_probe(name: str, expected: str) -> list[str]:
    """A child that exits 0 only when ``name`` holds ``expected``, printing nothing.

    It compares digests: exec refuses a child with the credential in its arguments.
    """
    digest = hashlib.sha256(expected.encode()).hexdigest()
    return [
        sys.executable,
        "-c",
        "import hashlib, os, sys; "
        f"value = os.environ.get({name!r}, '').encode(); "
        f"sys.exit(0 if hashlib.sha256(value).hexdigest() == {digest!r} else 3)",
    ]


def test_connect_metadata_only_skips_key_shape_check(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()

    result = connect_mod.connect_provider(
        "stripe", repo=repo, metadata_pairs=["account_id=acct_fixture"]
    )

    assert result["ok"] is False or result["status"]["state"] == "missing_secret"


# --- credential hygiene (mb connect hygiene) -------------------------------

# A sentinel that must NEVER appear in any hygiene output (value redaction).
_SECRET_SENTINEL = "fal-SUPERSECRETVALUE0123456789abcdef"


def _write_claude_config(home: Path) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    config = {
        "mcpServers": {
            "google-ads-mcp": {
                "env": {
                    # plaintext, secret-named key -> flagged
                    "GOOGLE_ADS_DEVELOPER_TOKEN": "abc123DEVTOKENplaintext",
                    # correctly externalized -> NOT flagged
                    "GOOGLE_ADS_CLIENT_ID": "${GOOGLE_ADS_CLIENT_ID}",
                },
            },
            "fal-ai": {
                # plaintext by value-prefix, even though key isn't "secret" named
                "env": {"FAL_KEY": _SECRET_SENTINEL},
            },
            "safe-server": {
                "command": "node",
                "args": ["server.js"],
                "env": {"PORT": "8080", "API_KEY": "${MY_API_KEY}"},
            },
        }
    }
    path = home / ".claude.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


# --- canonical business identity (mb connect identity) ---------------------


# A setting or URL is never a placeholder, however it is encoded or wrapped,
# so `your_token=<secret>` still reads as a plaintext secret. Synthetic values.
@pytest.mark.parametrize(
    "value",
    [
        "your_token=FixtureSecret123",
        "XXX token=FixtureSecret123",
        "YoUr_token=FixtureSecret123",
        "  xXx token=FixtureSecret123  ",
        "your_token%3DFixtureSecret123",
        "xxx token%253DFixtureSecret123",
        "<your_token=FixtureSecret123>",
        "[your_token=FixtureSecret123]",
        '"your_token=FixtureSecret123"',
        "'<[your_token%3DFixtureSecret123]>'",
    ],
)
def test_hygiene_placeholder_shape_does_not_hide_a_setting(value: str) -> None:
    flagged, reason = connect_mod._classify_credential_value("api_key", value)
    assert flagged, value
    assert "FixtureSecret123" not in reason


@pytest.mark.parametrize("value", ["your_token", "<your password>", "xxx", "  YoUr-api-key "])
def test_hygiene_still_spares_plain_placeholders(value: str) -> None:
    assert connect_mod._classify_credential_value("api_key", value) == (False, "")


# --- stored vs verified (issue 962) ----------------------------------------
#
# `stored`, `provider_verified`, and `verified_at` are three separate facts.
# Every simulated provider response below is a local stub; no test in this
# block makes a real network call or reads a real credential.


def _simulated_passing_probe(monkeypatch) -> list[str]:
    """Stub a successful provider probe. Simulated: never calls the network."""
    calls: list[str] = []

    def fake_http(url: str, headers=None, **kwargs) -> dict[str, Any]:
        calls.append(url)
        return {
            "ok": True,
            "state": "ready",
            "summary": "Cloudflare credential validated with provider (simulated).",
            "safe_to_share": True,
            "upstream": {
                "endpoint_family": kwargs["endpoint_family"],
                "http_status": 200,
                "response_received": True,
                "error_codes": [],
                "error_messages": [],
                "safe_to_share": True,
            },
        }

    monkeypatch.setattr(connect_mod, "_http_get_json", fake_http)
    return calls


def _simulated_failing_probe(monkeypatch) -> None:
    """Stub a rejected provider probe. Simulated: never calls the network."""

    def fake_http(url: str, headers=None, **kwargs) -> dict[str, Any]:
        return {
            "ok": False,
            "state": "invalid",
            "summary": "Cloudflare rejected the credential (simulated).",
            "repair": "Replace the credential.",
            "repair_command": "mb connect cloudflare",
            "safe_to_share": True,
            "upstream": {
                "endpoint_family": kwargs["endpoint_family"],
                "http_status": 401,
                "response_received": True,
                "error_codes": [1000],
                "error_messages": [],
                "safe_to_share": True,
            },
        }

    monkeypatch.setattr(connect_mod, "_http_get_json", fake_http)


def test_connect_status_not_connected_provider_reports_nothing_stored(
    tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()

    status = connect_mod.status_provider("resend", repo)

    assert status["state"] == "not_connected"
    assert status["stored"] is False
    assert status["provider_verified"] is False
    assert status["verified_at"] == ""


def _legacy_ready_entry(repo: Path, provider_id: str) -> None:
    """Write a 0.5.2-shaped entry: `validation.state: ready`, no verified facts."""
    config = yaml.safe_load((repo / ".mb" / "connect.yaml").read_text(encoding="utf-8"))
    config["providers"][provider_id]["validation"] = {
        "state": "ready",
        "checked_at": "2026-09-01T00:00:00+00:00",
        "summary": "legacy 0.5.2 validation entry",
        "safe_to_share": True,
    }
    config["providers"][provider_id]["last_checked_at"] = "2026-09-01T00:00:00+00:00"
    (repo / ".mb" / "connect.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")


# --- exit-code contract -----------------------------------------------------
#
# An exit code means "there is something you can act on". A red nobody can
# clear gets ignored, and a probe-less provider can never turn green until a
# probe exists upstream.


def _simulate_ready_github(monkeypatch) -> None:
    """Stub GitHub context so doctor exit codes isolate the provider rule."""
    monkeypatch.setattr(
        connect_mod,
        "github_context",
        lambda repo, **kwargs: {
            "ok": True,
            "state": "ready",
            "summary": "simulated GitHub context",
            "repair": "",
            "repair_command": "",
            "safe_to_share": True,
        },
    )


def test_probe_provider_set_matches_validate_with_provider(tmp_path: Path, monkeypatch) -> None:
    """`PROBE_PROVIDERS` must match what `_validate_with_provider` really probes.

    The exit-code contract turns on this set. Drift either hides a provider
    behind a permanent exit 0 or raises a red nobody can clear.
    """
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        lambda url, headers=None, **kwargs: {
            "ok": True,
            "state": "ready",
            "summary": "simulated provider response",
            "safe_to_share": True,
            "upstream": {
                "endpoint_family": kwargs["endpoint_family"],
                "safe_to_share": True,
            },
        },
    )
    monkeypatch.setattr(connect_mod, "_meta_prerequisite_state", lambda **kwargs: "")

    def fake_run(args, cwd=None, timeout=5.0, *, env=None):
        return {"ok": True, "returncode": 0, "stdout": "{}\n", "stderr": ""}

    for provider in connect_mod.PROVIDERS:
        if not provider.required_secrets:
            continue
        result = connect_mod._validate_with_provider(
            provider,
            "simulated-token",
            {"ad_account_id": "act_test", "account_id": "0" * 32},
            repo=tmp_path,
            which_func=_fake_meta_which,
            command_runner=fake_run,
        )
        probed = result["state"] != connect_mod.UNVERIFIED_STATE
        assert probed is connect_mod.has_provider_probe(provider.id), provider.id

    # Every id in the set is a real registered provider.
    assert connect_mod.PROBE_PROVIDERS.issubset({p.id for p in connect_mod.PROVIDERS})

    # Custom providers are never in the set.
    assert connect_mod.has_provider_probe("mercury") is False

    # The conditional set: `google` is probed only when its entry records an
    # OAuth grant (`mb/google_probe.py` runs then, not `_validate_with_provider`,
    # which the loop above shows stays probe-less for it).
    assert frozenset({"google"}) == connect_mod.CONDITIONAL_PROBE_PROVIDERS
    assert not connect_mod.CONDITIONAL_PROBE_PROVIDERS & connect_mod.PROBE_PROVIDERS
    assert connect_mod.CONDITIONAL_PROBE_PROVIDERS.issubset({p.id for p in connect_mod.PROVIDERS})
    legacy = {"secrets": {"access_token": {"ref": "ref-1", "backend": "local-file"}}}
    oauth = {
        "secrets": {
            "access_token": {"ref": "ref-1", "backend": "local-file"},
            "oauth_grant": {"ref": "ref-2", "backend": "local-file"},
        }
    }
    unrecorded = {"secrets": {**legacy["secrets"], "oauth_grant": {"ref": ""}}}
    for provider_id in connect_mod.CONDITIONAL_PROBE_PROVIDERS:
        assert connect_mod.has_provider_probe(provider_id) is False
        assert connect_mod.has_provider_probe(provider_id, legacy) is False
        assert connect_mod.has_provider_probe(provider_id, unrecorded) is False
        assert connect_mod.has_provider_probe(provider_id, oauth) is True
    for provider_id in connect_mod.PROBE_PROVIDERS:
        assert connect_mod.has_provider_probe(provider_id, legacy) is True
    # Recording the slot gives a probe only to the provider that has one.
    assert connect_mod.has_provider_probe("resend", oauth) is False
    assert connect_mod.has_provider_probe("mercury", oauth) is False


def test_provider_needs_action_splits_on_whether_a_probe_exists() -> None:
    unverified = {"ok": False, "state": connect_mod.UNVERIFIED_STATE}

    # Actionable: a probe exists, so `mb connect test` is a real next step.
    assert connect_mod.provider_needs_action({**unverified, "provider": "cloudflare"}) is True
    assert connect_mod.provider_needs_action({**unverified, "provider": "apify"}) is True
    assert connect_mod.provider_needs_action({**unverified, "provider": "meta"}) is True

    # Not actionable: nothing the operator runs can verify these.
    assert connect_mod.provider_needs_action({**unverified, "provider": "resend"}) is False
    assert connect_mod.provider_needs_action({**unverified, "provider": "mercury"}) is False

    # Every other unhealthy state stays actionable.
    for state in ("unvalidated", "invalid", "missing_secret", connect_mod.BACKEND_FAILURE_STATE):
        assert (
            connect_mod.provider_needs_action({"ok": False, "state": state, "provider": "resend"})
            is True
        ), state

    assert connect_mod.provider_needs_action({"ok": True, "state": "ready"}) is False

    # A status item's own `has_probe` wins: that is how a conditional probe
    # (an OAuth-mode `google`) reaches the exit code.
    google = {**unverified, "provider": "google"}
    assert connect_mod.provider_needs_action(google) is False
    assert connect_mod.provider_needs_action({**google, "has_probe": False}) is False
    assert connect_mod.provider_needs_action({**google, "has_probe": True}) is True


# Fake values in the shape of each rule. None of these is a real credential.
FAKE_SECRET_VALUES = {
    "credential_prefix:sk_": "sk_test_" + "F4k3v4lu3F4k3",
    "credential_prefix:rk_": "rk_live_" + "F4k3v4lu3F4k3",
    "credential_prefix:pk_live_": "pk_live_" + "F4k3v4lu3F4k3",
    "credential_prefix:ghp_": "ghp_" + "F4k3" * 9,
    "credential_prefix:github_pat_": "github_pat_" + "11F4K3_f4k3v4lu3",
    "credential_prefix:xox": "xoxb-" + "1111-2222-f4k3",
    "credential_prefix:AKIA": "AKIA" + "F4K3F4K3F4K3F4K3",
    "jwt_shape": "eyJhbGciOiJub25lIn0.eyJzdWIiOiJmYWtlIn0.",
    "high_entropy": "Q2hhbmdlTWVQbGVhc2U4ZjNrMjlYcVdlUnR5VWlPcA",
    "bearer_credential": "Bearer f4k3",
}


@pytest.mark.parametrize(
    "value",
    [
        "0" * 32,
        "3f2a9c1e7b4d4e0f9a8b7c6d5e4f3a2b",
        "123e4567-e89b-12d3-a456-426614174000",
        "act_1234567890",
        "123456789",
        "op://Business/Stripe restricted/credential",
        "https://example.com/Path/To/Thing123",
        "owner@example.com",
        "Main Stripe restricted key",
        "core/finance/books.journal",
        "re_engagement",
        "AcmeCorpProductionWorkspace01",
        "pk_test_publishable",
        "${STRIPE_API_KEY}",
        "2026-10-03",
        "AcmeProductionWorkspace2026",
        "UsEuUkCaAuNzApiKeyName2026",
        "UsCaMxBrArClPeCoLatamRegionKey",
        "HTTPSRedirectCheckerProdV2",
        "SpringLaunchCampaign2026Q2EU",
        "AbTestVariantBHeadlineShortV2",
        "MyAPIKeyForStagingEnvironment",
        "owner@example.invalid",
        "https://example.invalid/Path/To/Thing123",
        "op://ReviewVault/ExampleItem/credential",
        "2026-10-03T12:00:00Z",
        "Main restricted key",
        "Main bearer token reader",
        "note: renewed after the October audit",
        "re_engagement_campaign_2026",
        "CloudflareR2StorageBucket",
        "B2BMarketingCampaignOctober2026",
        "S3ProductionBucketUsWest2",
        "https://example.invalid/?campaign=CloudflareR2StorageBucket",
        "https://example.invalid/?campaign=SpringLaunch&region=us-west-2#top",
        "note: https://example.invalid/?campaign=CloudflareR2StorageBucket",
    ],
)
def test_metadata_accepts_ids_labels_and_references(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


# Fake values only. Each was missed before the provider grammars, the word
# split and the segment heuristic.
@pytest.mark.parametrize(
    ("value", "rule"),
    [
        ("ghp_" + "f4k3" * 9, "credential_prefix:ghp_"),
        ("ghp_" + "a" * 36, "credential_prefix:ghp_"),
        ("note: " + "sk_live_" + "F4k3v4lu3F4k3", "credential_prefix:sk_"),
        ("note:" + "ghp_" + "f4k3" * 9, "credential_prefix:ghp_"),
        ("key for ci " + "Qx7Lm2Pz9Rt4Vb8Nc1Kd6Hs3", "high_entropy"),
        ("old key, " + "Bearer " + "F4k3T0k3nV4lu3F4k3T0k3n", "bearer_credential"),
        ("QwErTyUiOpAsDfGhJkLzXcVbNmQwErTyUiOpAsDf", "high_entropy"),
        ("re_" + "F4k3ab12" + "_" + "F4k3v4lu3F4k3v4lu3", "credential_prefix:re_"),
    ],
)
def test_metadata_refuses_previous_blind_spots(value: str, rule: str) -> None:
    assert connect_mod.metadata_value_rule(value) == rule


# A password in a URL is a credential however short it is.
@pytest.mark.parametrize(
    "value",
    [
        "https://rowan:hunter2@example.invalid/shop",
        "note: https://rowan:pw@example.invalid/",
        "postgres://acme:s3cret@db.example.invalid:5432/candles",
        "https://example.invalid/?next=https://rowan:pw@other.example.invalid/",
    ],
)
def test_metadata_refuses_password_inside_url(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


@pytest.mark.parametrize(
    "value",
    [
        "//rowan:hunter2@db.example.invalid:5432/candles",
        "rowan:hunter2@db.example.invalid",
        "rowan:hunter2@db.example.invalid:5432/candles",
        "note: //rowan:pw@db.example.invalid/x",
        "see rowan:pw@db.example.invalid",
        "https://example.invalid/?next=//rowan:pw@db.example.invalid/x",
    ],
)
def test_metadata_refuses_password_in_a_url_without_a_scheme(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


# Every candidate authority is judged, so none of these hides a password.
@pytest.mark.parametrize(
    "value",
    [
        "//:pw@host.example.invalid",
        "https://ok.example.invalid/?next=//rowan:p%2Fw@host.example.invalid",
        "https://ok.example.invalid/?next=//rowan:p%3Fw@host.example.invalid",
        "https://ok.example.invalid/?next=//rowan:p%23w@host.example.invalid",
        "https://ok.example.invalid/?next=rowan:pw@host.example.invalid",
        "//rowan:pw@host.example.invalid?x=https://ok.example.invalid",
        "//rowan%3Apw%40host.example.invalid",
        "rowan%3Apw%40host.example.invalid",
        "prefix/rowan:pw@host.example.invalid",
        "https://ok.example.invalid/?next=" + "%25" * 6 + "rowan:pw@host",
    ],
)
def test_metadata_refuses_every_password_bypass(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


# A comma, semicolon, ampersand or tab can sit inside a password; the scheme-aware
# check reads it as urllib does, so none of these may pass.
_SEPARATOR_PASSWORDS = [
    "p,w",
    "p;w",
    "p&w",
    "p\tw",
    "p\nw",
    "p\rw",
    "p%2Cw",
    "p%3Bw",
    "p%26w",
    "p%09w",
]


@pytest.mark.parametrize("password", _SEPARATOR_PASSWORDS)
@pytest.mark.parametrize(
    "shape",
    [
        "https://rowan:{}@host.example.invalid",
        "note=https://rowan:{}@host.example.invalid",
        "//rowan:{}@host.example.invalid",
        "rowan:{}@host.example.invalid",
        "https://ok.example.invalid/?next=https://rowan:{}@host.example.invalid",
        "https://ok.example.invalid/?next=//rowan:{}@host.example.invalid",
        "https://[bad/?next=https://rowan:{}@host.example.invalid",
    ],
)
def test_metadata_refuses_separators_inside_a_password(shape: str, password: str) -> None:
    assert connect_mod.metadata_value_rule(shape.format(password)) == "url_password"


@pytest.mark.parametrize("password", ["p,w", "p;w", "p&w", "p\tw", "p\nw", "p\rw"])
def test_metadata_refuses_whatever_urllib_reads_as_a_password(password: str) -> None:
    value = f"https://rowan:{password}@host.example.invalid"
    assert urllib.parse.urlsplit(value).password
    assert connect_mod.metadata_value_rule(value) == "url_password"
    assert connect_mod.metadata_value_rule(urllib.parse.quote(value, safe="")) == "url_password"


@pytest.mark.parametrize(
    "value",
    [
        "https://host.example.invalid/db?password=hunter2",
        "https://host.example.invalid/db?user=rowan&PASS=hunter2",
        "https://host.example.invalid/db?Pwd=hunter2&x=1",
        "https://host.example.invalid/db?%70assword=hunter2",
        "https://host.example.invalid/db?password%3Dhunter2",
        "jdbc:postgresql://host.example.invalid:5432/shop?user=rowan&password=hunter2",
        "jdbc:sqlserver://host.example.invalid;user=rowan;password=hunter2;",
        "host=host.example.invalid;password=hunter2",
        "host=host.example.invalid user=rowan password=hunter2",
        "Server=host.example.invalid;Password=hunter2",
    ],
)
def test_metadata_refuses_a_password_given_as_a_named_setting(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


@pytest.mark.parametrize(
    "value",
    [
        "rowan@example.invalid",
        "git@github.com:example-org/example-repo.git",
        "host.example.invalid:5432",
        "https://[2001:db8::1]:8443/shop",
        "https://host.example.invalid/db?bypass=1&compass=north",
        "host=host.example.invalid bypass=1 compass = north",
        "https://host.example.invalid/db?password_hint_url=https://help.example.invalid",
        "https://host.example.invalid/db?passport=1&passage=2&pwdx=3",
        "the password goes in the owner terminal",
    ],
)
def test_metadata_passes_values_with_no_named_password(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


# Fake values only. A placeholder-looking wrapper or prefix must not hide a
# password; plain placeholders still pass.
@pytest.mark.parametrize(
    "value",
    [
        "<postgres://rowan:hunter2-fake@db.example.invalid/shop>",
        "<host=db.example.invalid;password=hunter2-fake>",
        "xxx postgres://rowan:hunter2-fake@db.example.invalid",
        "your_password=hunter2-fake",
        "your-db rowan:hunter2-fake@db.example.invalid",
    ],
)
def test_metadata_placeholder_shape_does_not_hide_a_password(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


# The placeholder exemption ran before percent-decoding and the token-shape
# checks; now every secret check runs first. Synthetic values only.
@pytest.mark.parametrize(
    ("value", "rule"),
    [
        ("<password%3Dfixture-secret>", "url_password"),
        ("XXX password%3Dfixture-secret", "url_password"),
        (" YoUr_password%3Dfixture-secret", "url_password"),
        ("<postgres%3A%2F%2Frowan%3Afixture-secret%40db.example.invalid>", "url_password"),
        ("<sk-proj-" + "aB3c" * 12 + ">", "credential_prefix:sk-"),
    ],
)
def test_metadata_placeholder_shape_does_not_skip_decoding_or_token_checks(
    value: str, rule: str
) -> None:
    assert connect_mod.metadata_value_rule(value) == rule
    with pytest.raises(ValueError):
        connect_mod._parse_metadata([f"note={value}"])


# Token shapes are judged on each word raw and percent-decoded (up to the
# named-setting decoder's passes), with brackets and quotes stripped.
_ENCODED_SK = "%73%6b%2dproj-" + "aB3c" * 12
_TWICE_ENCODED_SK = "%2573%256b%252dproj-" + "aB3c" * 12


@pytest.mark.parametrize(
    "value",
    [
        _ENCODED_SK,
        _TWICE_ENCODED_SK,
        f"<{_ENCODED_SK}>",
        f"xxx {_ENCODED_SK}",
        f"  YoUr_token {_TWICE_ENCODED_SK}  ",
        f"[{_ENCODED_SK}]",
        f'"{_ENCODED_SK}"',
        f"'({_TWICE_ENCODED_SK})'",
        f"<[`{_ENCODED_SK}`]>",
        f"%3C{_ENCODED_SK}%3E",
        f"note: <{_ENCODED_SK}>",
    ],
)
def test_metadata_refuses_encoded_or_wrapped_token_shapes(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "credential_prefix:sk-"
    with pytest.raises(ValueError):
        connect_mod._parse_metadata([f"note={value}"])


# An encoded separator decodes to a word boundary, so it cannot glue a label
# to the key and hide it from the whole-word checks.
_PLAIN_SK = "sk-proj-" + "aB3c" * 12


@pytest.mark.parametrize(
    "value",
    [
        f"xxx%20{_PLAIN_SK}",
        f"xxx%2520{_PLAIN_SK}",
        f"xxx%09{_PLAIN_SK}",
        f"note:%20{_PLAIN_SK}",
        f"xxx%20{_ENCODED_SK}",
        f"<[`xxx%20{_PLAIN_SK}`]>",
        f"%3C%60xxx%2520{_PLAIN_SK}%60%3E",
        f"xxx%0A{_PLAIN_SK}",
        f"xxx%2C{_PLAIN_SK}",
        f"xxx%3B{_PLAIN_SK}",
        f"xxx %20%3C{_PLAIN_SK}%3E",
        f"xxx%C2%A0{_PLAIN_SK}",
        f"xxx|{_PLAIN_SK}",
        f"xxx/{_PLAIN_SK}",
        f"xxx+{_PLAIN_SK}",
        f"xxx%7C{_PLAIN_SK}",
        f"xxx.{_PLAIN_SK}",
        f"<xxx|{_PLAIN_SK}>",
    ],
)
def test_metadata_refuses_token_behind_encoded_separator(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "credential_prefix:sk-"
    with pytest.raises(ValueError):
        connect_mod._parse_metadata([f"note={value}"])


# One invented sample per credential grammar the module recognises, several
# holding the joiners `/ + = . _ -` inside the key itself.
_GRAMMAR_SAMPLES = {
    "credential_prefix:sk_": "sk_live_" + "F4k3v4lu3F4k3",
    "credential_prefix:rk_": "rk_test_" + "F4k3v4lu3F4k3",
    "credential_prefix:pk_live_": "pk_live_" + "F4k3v4lu3F4k3",
    "credential_prefix:whsec_": "whsec_" + "a" * 8 + "/" + "a" * 8 + "+b=",
    "credential_prefix:re_": "re_" + "F4k3v4lu" + "_" + "F4k3v4lu3F4k3F4k",
    "credential_prefix:sk-": "sk-proj-" + "F4k3_v4lu3-F4k3v4lu3",
    "credential_prefix:ghp_": "ghp_" + "F4k3" * 8,
    "credential_prefix:gho_": "gho_" + "F4k3" * 8,
    "credential_prefix:ghu_": "ghu_" + "F4k3" * 8,
    "credential_prefix:ghs_": "ghs_" + "F4k3" * 8,
    "credential_prefix:ghr_": "ghr_" + "F4k3" * 8,
    "credential_prefix:github_pat_": "github_pat_" + "11F4K3_f4k3v4lu3",
    "credential_prefix:glpat-": "glpat-" + "F4k3_v4lu3-F4k3v4lu3",
    "credential_prefix:xox": "xoxb-" + "1111-2222-f4k3",
    "credential_prefix:AKIA": "ASIA" + "F4K3F4K3F4K3F4K3",
    "credential_prefix:AIza": "AIza" + "F4k3_v4lu3-" * 3 + "F4",
    "credential_prefix:cfat_": "cfat_" + "F4k3_v4lu3-F4k3v4lu3",
    "jwt_shape": "eyJ" + "aaaa.aaaa.aaaa",
    "high_entropy": "Q2hhbmdlTWVQ.bGVhc2U4ZjNr+MjlYcVdlUnR5VWlPcA",
    "bearer_credential": "Bearer " + "F4k3v4lu3F4k3F4k3v4",
}
_JOINER_FRAMES = [
    "xxx|{}",
    "xxx/{}",
    "xxx+{}",
    "xxx.{}",
    "xxx={}",
    "xxx%7C{}",
    "xxx%257C{}",
    "<[xxx|{}]>",
    "note:{}",
    "xxx%20{}",
    "xxx|{}|yyy",
]


def test_grammar_samples_cover_every_grammar() -> None:
    rules = {f"credential_prefix:{prefix}" for prefix, _ in connect_mod.METADATA_SECRET_GRAMMARS}
    assert set(_GRAMMAR_SAMPLES) == rules | {"jwt_shape", "high_entropy", "bearer_credential"}
    for rule, sample in _GRAMMAR_SAMPLES.items():
        assert connect_mod.metadata_value_rule(sample) == rule


@pytest.mark.parametrize("frame", _JOINER_FRAMES)
@pytest.mark.parametrize("rule", sorted(_GRAMMAR_SAMPLES))
def test_metadata_refuses_every_grammar_behind_every_joiner(rule: str, frame: str) -> None:
    value = frame.format(_GRAMMAR_SAMPLES[rule])
    assert connect_mod.metadata_value_rule(value) == rule
    with pytest.raises(ValueError):
        connect_mod._parse_metadata([f"note={value}"])


@pytest.mark.parametrize(
    "value",
    [
        "<your password>",
        "<token>",
        "xxx",
        "your_token",
        "your-api-key",
        "<jo@example.org>",
        "Spring%20launch%2C%20week%202",
        "https://example.com/docs/setup?ref=launch#step-2",
        "repo:read|write/admin+billing",
        "AcmeProd2026/us-east-1",
    ],
)
def test_metadata_still_passes_plain_placeholders(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


_NAMED_SECRET_NAMES = [
    "password",
    "passwd",
    "pass",
    "pwd",
    "secret",
    "client_secret",
    "token",
    "access_token",
    "api_key",
    "apikey",
    "api-key",
    "pw",
    "passphrase",
    "credentials",
]
_NAMED_SECRET_SHAPES = [
    "{}: fixture_pw",
    '"{}": "fixture_pw"',
    '{{"{}":"fixture_pw"}}',
    "'{}' : 'fixture_pw'",
    "{}[]=fixture_pw",
    '"{}[]": "fixture_pw"',
    "{}=",
    "{}:",
    "host=db.example.invalid;{}=fixture_pw",
    "https://db.example.invalid/?{}=fixture_pw",
    "jdbc:postgresql://db.example.invalid/shop?{}=fixture_pw",
]


@pytest.mark.parametrize("name", _NAMED_SECRET_NAMES)
@pytest.mark.parametrize("shape", _NAMED_SECRET_SHAPES)
def test_metadata_refuses_named_secret_settings(name: str, shape: str) -> None:
    value = shape.format(name.upper())
    for encoded in (value, urllib.parse.quote(value, safe="")):
        assert connect_mod.metadata_value_rule(encoded) == "url_password"


@pytest.mark.parametrize(
    "value",
    [
        "rowan@example.invalid",
        "git@github.com:org/repo.git",
        "host:5432",
        "https://[2001:db8::1]:8443/shop",
        "bypass=",
        "compass=",
        "passenger=",
        "passwordless=",
        "password_hint=",
        "token_type=bearer",
        "secret_name=",
        "tokenizer=",
        "keyword:",
        "https://example.invalid/token/refresh",
        "a sentence with the word token",
        "secretary=",
        "tokens_used=",
        *_NAMED_SECRET_NAMES,
    ],
)
def test_metadata_passes_names_without_a_secret_setting(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


@pytest.mark.parametrize(
    "value",
    [
        r'{"to\u006ben":"fixture_pw"}',
        r"{\"token\":\"fixture_pw\"}",
        json.dumps('{"token":"fixture_pw"}'),
        r'{\u0022to\u006ben\u0022\u003a"fixture_pw"}',
        r"api\u005fkey\u003dfixture_pw",
        "token[0]=fixture_pw",
        "token[primary]=fixture_pw",
        "token[][]=fixture_pw",
        "token[a][b][][0]=fixture_pw",
        "token[" + "a" * 64 + "]=fixture_pw",
    ],
)
def test_metadata_review_bypasses_refused(value: str) -> None:
    for encoded in (value, "https://example.invalid/?data=" + urllib.parse.quote(value, safe="")):
        assert connect_mod.metadata_value_rule(encoded) == "url_password"
        with pytest.raises(ValueError, match="url_password"):
            connect_mod._parse_metadata(["details=" + encoded])


@pytest.mark.parametrize(
    "value",
    [
        "https://token:8443/",
        "https://my-token:8443/",
        "scope=token:read",
        "scope=secret:read",
        "project=example-token:prod",
        "https://example.invalid/token:refresh",
        "https://example.invalid/api-key:docs",
        "/token:refresh",
        "/api-key:docs",
    ],
)
def test_metadata_review_colon_values_pass(value: str) -> None:
    for encoded in (value, urllib.parse.quote(value, safe="")):
        assert connect_mod.metadata_value_rule(encoded) == ""
        assert connect_mod._parse_metadata(["details=" + encoded]) == {"details": encoded}


@pytest.mark.parametrize(
    "value",
    [
        '"token"[]=fixture_pw',
        "token [] =fixture_pw",
        "token[][][][][]=fixture_pw",
        "token[" + "a" * 65 + "]=fixture_pw",
        "token[a b]=fixture_pw",
        "token[[0]]=fixture_pw",
    ],
)
def test_metadata_review_array_limits(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


@pytest.mark.parametrize(
    "value",
    [
        "{token: fixture_pw}",
        "[token: fixture_pw]",
        "label,token: fixture_pw",
        "label;token: fixture_pw",
        "label\ntoken: fixture_pw",
        '"token":"fixture_pw"',
        "'token':fixture_pw",
        "account: pass: operations",
    ],
)
def test_metadata_review_colon_key_contexts_refused(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("se%09cret%253Afixture_pw", ""),
        ("cli%0Aent_secret%3Afixture_pw", ""),
        ("to\tken:fixture_pw", ""),
        ("api-\rkey[]=fixture_pw", "url_password"),
        ("se%09cret%253A%20fixture_pw", "url_password"),
        ("cli%0Aent_secret%3A%20fixture_pw", "url_password"),
        ("to\tken: fixture_pw", "url_password"),
    ],
)
def test_metadata_named_secrets_with_encoded_controls(value: str, expected: str) -> None:
    assert connect_mod.metadata_value_rule(value) == expected


# Generous on purpose: a backtracking scan of 400,000 characters takes minutes, a
# linear one well under a second, and loaded CI runners have taken 2.5 seconds.
_LINEAR_SCAN_LIMIT = 10


@pytest.mark.parametrize(
    "value, expected",
    [
        ("token" * 80000, ""),
        ("secret " * 57142 + "xxsecr", ""),
        ("token" + " " * 399994 + "?", ""),
        ("a" * (400000 - len('{"token":"fixture_pw"}')) + '{"token":"fixture_pw"}', "url_password"),
        ("token" + "[]" * 199997 + "?", ""),
        (r"\u0061" * 66666 + "tail", ""),
        ("token:" * 66666 + "tail", ""),
    ],
    ids=[
        "long-word",
        "repeated-name",
        "missing-separator",
        "late-json-setting",
        "repeated-brackets",
        "repeated-json-escapes",
        "colon-runs",
    ],
)
def test_metadata_named_secret_scan_handles_400k(value: str, expected: str) -> None:
    assert len(value) == 400_000
    start = time.perf_counter()
    assert connect_mod.metadata_value_rule(value) == expected
    assert time.perf_counter() - start < _LINEAR_SCAN_LIMIT


# Review qa0624-67e27da: shapes the first named-password check let through.
_NAMED_PASSWORD_SHAPES = [
    "host=db.example.invalid user=fixture password = fixture_pw",
    "host=db.example.invalid password= 'fixture_pw'",
    "Server=db.example.invalid;Password =fixture_pw;",
    "https://db.example.invalid/?password==fixture_pw",
    "https://db.example.invalid/?password=%3Dfixture_pw",
    "https://db.example.invalid/?password=/fixture_pw",
    "https://db.example.invalid/?password=%26fixture_pw",
    "https://db.example.invalid/?password=%3Bfixture_pw",
    "https://db.example.invalid/?password=%20fixture_pw",
    "host=db.example.invalid%20password%20%3D%20fixture_pw",
    "host%3Ddb.example.invalid%20password%20%3D%20fixture_pw",
    "host=db.example.invalid password=''",
    'Server=db.example.invalid;Password="";',
    "host=db.example.invalid password=",
    "https://db.example.invalid/?passwd=x",
    "https://db.example.invalid/?PWD=x",
    "host=db.example.invalid 'password' = x",
    "https://db.example.invalid/?db_password=x",
    "https://db.example.invalid/?password%253Dx",
    # A URL parser drops tab, CR and LF, so a control inside the name still
    # reads as the name.
    *[
        f"https://db.example.invalid/?{name}=fixture_pw"
        for name in ("pass\tword", "pass\rword", "pass\nword", "pass\twd", "pa\nss", "p\rwd")
    ],
    "https://db.example.invalid/?pass%09word=fixture_pw",
]


@pytest.mark.parametrize("value", _NAMED_PASSWORD_SHAPES)
def test_metadata_refuses_every_named_password_shape(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


@pytest.mark.parametrize(
    "value",
    _NAMED_PASSWORD_SHAPES
    + [shape.format(name) for name in _NAMED_SECRET_NAMES for shape in _NAMED_SECRET_SHAPES],
)
def test_connect_refuses_a_named_password_before_writing_config(
    value: str, tmp_path: Path, monkeypatch
) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()

    with pytest.raises(ValueError) as caught:
        connect_mod.connect_provider(
            "acme-db",
            repo=repo,
            custom=True,
            token="fixture-token",
            metadata_pairs=["dsn=" + value],
        )

    assert "url_password" in str(caught.value)
    assert "fixture_pw" not in str(caught.value)
    assert not (repo / ".mb" / "connect.yaml").exists()


def test_metadata_named_password_check_is_linear_time() -> None:
    import time

    value = "password" * 20000 + "=" * 20000
    start = time.perf_counter()
    connect_mod.metadata_value_rule(value)
    assert time.perf_counter() - start < _LINEAR_SCAN_LIMIT

    for hostile in ("pass" + " " * 200000, "pass " * 40000, "%25" * 60000 + "password"):
        start = time.perf_counter()
        connect_mod.metadata_value_rule(hostile)
        assert time.perf_counter() - start < _LINEAR_SCAN_LIMIT


def test_metadata_refuses_a_tab_inside_the_userinfo_split() -> None:
    assert connect_mod.metadata_value_rule("rowan\t:pw@host.example.invalid") == "url_password"


# The scheme-aware check of origin/main stays: nothing it refuses may pass.
def test_metadata_never_passes_what_the_scheme_aware_check_refuses() -> None:
    corpus = [
        "https://rowan:hunter2@example.invalid/shop",
        "https://example.invalid/?next=https://rowan:pw@other.example.invalid/",
        "https://rowan:pw@[bad]/",
        "https://[bad/?next=https://rowan:pw@example.invalid/",
        _BAD_WRAPPER * 5 + _FAKE_PASSWORD_URL,
        "https://example.invalid/?next=" * 5 + _FAKE_PASSWORD_URL,
        "https://:pw@example.invalid/",
        "HTTPS://rowan:pw@example.invalid/",
        *(f"https://rowan:{p}@host.example.invalid" for p in _SEPARATOR_PASSWORDS),
    ]
    for value in corpus:
        assert connect_mod._url_has_password(value), value
        assert connect_mod.metadata_value_rule(value) == "url_password", value


@pytest.mark.parametrize(
    "value",
    [
        "https://example.invalid/@name",
        "owner=rowan@example.invalid",
        "ssh://git@host.example.invalid:22/example-org/example-repo.git",
        "https://ok.example.invalid/?next=https://ok2.example.invalid/shop",
    ],
)
def test_metadata_allows_at_signs_without_a_password(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


@pytest.mark.parametrize(
    "value",
    [
        "git@github.com:example-org/example-repo.git",
        "rowan@host",
        "db.example.invalid:5432",
        "rowan@example.invalid",
        "//cdn.example.invalid/assets/logo.png",
        "owner=rowan@example.invalid",
        "https://example.invalid/shop/@name",
    ],
)
def test_metadata_allows_ordinary_values_that_look_a_little_like_a_login(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == ""


# A URL the parser rejects can still carry userinfo with a password.
@pytest.mark.parametrize(
    "value",
    [
        "https://rowan:pw@[bad]/",
        "note: https://rowan:pw@[bad]/",
        "https://example.invalid/?next=https://rowan:pw@[bad]/",
        # The outer URL is the one the parser rejects.
        "https://[bad/?next=https://rowan:pw@example.invalid/",
        "https://[bad/?next=https%3A%2F%2Frowan%3Apw%40example.invalid%2F",
    ],
)
def test_metadata_refuses_password_in_a_malformed_url(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"


# #1312: a malformed outer URL must not hide a nested URL's password.
def test_metadata_refuses_a_password_nested_in_a_malformed_outer_url() -> None:
    value = "https://[bad]/?next=https://rowan:pw@example.invalid/"
    assert connect_mod.metadata_value_rule(value) == "url_password"


_BAD_WRAPPER = "https://[bad/?next="
_FAKE_PASSWORD_URL = "https://rowan:pw@example.invalid/"


# Past the nesting limit a URL is not judged, so it is refused rather than let through.
@pytest.mark.parametrize("wrappers", [3, 4, 5, 50])
def test_metadata_refuses_a_password_hidden_behind_many_malformed_wrappers(wrappers: int) -> None:
    value = _BAD_WRAPPER * wrappers + _FAKE_PASSWORD_URL
    assert connect_mod.metadata_value_rule(value) == "url_password"


@pytest.mark.parametrize("wrappers", [4, 5])
def test_metadata_refuses_a_password_hidden_behind_many_parsed_wrappers(wrappers: int) -> None:
    value = "https://example.invalid/?next=" * wrappers + _FAKE_PASSWORD_URL
    assert connect_mod.metadata_value_rule(value) == "url_password"


def test_metadata_accepts_a_plain_url_with_no_nesting() -> None:
    assert connect_mod.metadata_value_rule("https://example.invalid/shop?page=2") == ""


def test_metadata_judges_a_long_nested_value_quickly() -> None:
    value = _BAD_WRAPPER * 5000 + "a" * 200_000 + _FAKE_PASSWORD_URL
    started = time.monotonic()
    assert connect_mod.metadata_value_rule(value) == "url_password"
    assert time.monotonic() - started < 2


def test_metadata_accepts_a_malformed_url_nesting_a_safe_url() -> None:
    value = "https://[bad/?next=https://rowan@example.invalid/shop"
    assert connect_mod.metadata_value_rule(value) == ""


def test_metadata_accepts_url_user_without_password() -> None:
    assert connect_mod.metadata_value_rule("https://rowan@example.invalid/shop") == ""


def test_metadata_accepts_a_malformed_url_without_userinfo() -> None:
    assert connect_mod.metadata_value_rule("https://[bad]/shop") == ""


# A fake 40-character token. Inside a URL it is judged on its own, wherever
# the URL puts it.
_URL_FAKE_TOKEN = "Qx7Lm2Pz9Rt4Vb8Nc1Kd6Hs3Wy5Jf0Gt8Rn2Ls4M"
_URL_PERCENT_TOKEN = "".join(f"%{ord(char):02X}" for char in _URL_FAKE_TOKEN)


@pytest.mark.parametrize(
    "value",
    [
        f"https://example.invalid/?token={_URL_FAKE_TOKEN}",
        f"https://example.invalid/?campaign=SpringLaunch&token={_URL_FAKE_TOKEN}",
        f"note: https://example.invalid/?token={_URL_FAKE_TOKEN}",
        f"https://example.invalid/callback#access_token={_URL_FAKE_TOKEN}",
        f"https://reader:{_URL_FAKE_TOKEN}@example.invalid/",
        f"https://example.invalid/{_URL_FAKE_TOKEN}",
        f"https://example.invalid/token={_URL_FAKE_TOKEN}",
        f"https://example.invalid/{_URL_PERCENT_TOKEN}",
        f"https://example.invalid/#token:{_URL_FAKE_TOKEN}",
        f"https://example.invalid/#{_URL_FAKE_TOKEN}",
        f"https://example.invalid/#{_URL_PERCENT_TOKEN}",
        f"https://example.invalid/#/access/{_URL_FAKE_TOKEN}",
        f"https://{_URL_FAKE_TOKEN}@example.invalid/",
        f"https://{_URL_PERCENT_TOKEN}@example.invalid/",
        f"https://{_URL_FAKE_TOKEN}:ordinary@example.invalid/",
        f"https://example.invalid/?{_URL_FAKE_TOKEN}=ordinary",
        f"https://example.invalid/?token={_URL_PERCENT_TOKEN}",
        f"https://example.invalid/?token=ordinary&token={_URL_FAKE_TOKEN}",
    ],
)
def test_metadata_refuses_token_inside_url(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "high_entropy"
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        connect_mod._parse_metadata([f"note={value}"])
    assert caught.value.rule == "metadata_secret_value"
    assert connect_mod._safe_status_metadata({"note": value}) == {}


@pytest.mark.parametrize(
    "value",
    [
        "https://example.invalid/" + "ghp_" + "a" * 36,
        "https://" + "ghp_" + "a" * 36 + "@example.invalid/",
        "https://example.invalid/#" + "ghp_" + "a" * 36,
    ],
)
def test_metadata_refuses_provider_token_inside_url(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "credential_prefix:ghp_"
    assert connect_mod._safe_status_metadata({"note": value}) == {}


def _percent(text: str) -> str:
    """Percent-encode every character, separators included."""
    return "".join(f"%{ord(char):02X}" for char in text)


_URL_GHP_TOKEN = "ghp_" + "a" * 36


# Each shape passed intake and stayed visible in status before URL parts
# were fully decoded before splitting, nested URLs and host labels judged.
@pytest.mark.parametrize(
    ("value", "rule"),
    [
        (
            "https://example.invalid/" + _percent("access/" + _URL_GHP_TOKEN),
            "credential_prefix:ghp_",
        ),
        (
            "https://example.invalid/?next=" + _percent("https://inner.invalid/" + _URL_GHP_TOKEN),
            "credential_prefix:ghp_",
        ),
        ("https://example.invalid/" + _percent(_URL_PERCENT_TOKEN), "high_entropy"),
        ("https://" + _percent(_URL_PERCENT_TOKEN) + "@example.invalid/", "high_entropy"),
        (f"https://{_URL_FAKE_TOKEN}.example.invalid/", "high_entropy"),
        (f"https://{_URL_FAKE_TOKEN}.example.invalid:bad/", "high_entropy"),
    ],
)
def test_metadata_refuses_encoded_nested_and_host_tokens(value: str, rule: str) -> None:
    assert connect_mod.metadata_value_rule(value) == rule
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        connect_mod._parse_metadata([f"note={value}"])
    assert caught.value.rule == "metadata_secret_value"
    assert connect_mod._safe_status_metadata({"note": value}) == {}


def test_metadata_url_with_bad_port_is_judged_from_raw_pieces() -> None:
    assert connect_mod._url_parts("https://example.invalid:bad/docs") == [
        "https:",
        "example.invalid:bad",
        "docs",
    ]
    value = "https://example.invalid:bad/docs/getting-started"
    assert connect_mod._parse_metadata([f"note={value}"]) == {"note": value}
    assert connect_mod._safe_status_metadata({"note": value}) == {"note": value}


@pytest.mark.parametrize(
    "value",
    [
        "https://example.invalid/docs/getting-started",
        "https://example.invalid/2026/10/launch",
        "https://owner@example.invalid/",
        "https://example.invalid/#section-two",
        "https://example.invalid/?campaign=CloudflareR2StorageBucket",
        "https://example.invalid/" + _percent("blog/how-we-cut-our-onboarding-time-in-half"),
        "https://example.invalid/?next=" + _percent("https://inner.invalid/docs/getting-started"),
        "https://[2001:db8::1]:8443/docs/getting-started",
        "https://192.0.2.10:8080/status",
        "https://xn--bcher-kva.example.invalid/docs",
        "https://a1b2.example.invalid/",
        "https://shop-eu-west-2.storefront.example.invalid/",
    ],
)
def test_metadata_url_labels_pass_intake_and_status(value: str) -> None:
    assert connect_mod._parse_metadata([f"note={value}"]) == {"note": value}
    assert connect_mod._safe_status_metadata({"note": value}) == {"note": value}


# Constructed pronounceable runs around a short code with a generated tail.
# A code counts as a word only when the rest of the value reads as words.
# Metadata detection is a heuristic: a value built only from invented
# pronounceable words still passes (see docs/connect.md).
@pytest.mark.parametrize("code", ["R2", "B2B", "S3"])
@pytest.mark.parametrize(
    ("left", "right"), [("Amoriavena", "Ulenavopira"), ("Evolinaroa", "Pavirelona")]
)
def test_metadata_refuses_code_between_words_with_generated_tail(
    code: str, left: str, right: str
) -> None:
    value = left + code + right + "Qe7Lo"
    assert connect_mod.metadata_value_rule(value) == "high_entropy"
    assert connect_mod._safe_status_metadata({"note": value}) == {}


def test_metadata_invented_words_around_a_code_are_a_known_pass() -> None:
    """Documented limit: invented pronounceable words read as a label."""
    assert connect_mod.metadata_value_rule("AmoriavenaR2UlenavopiraPavirelona") == ""


def _random_values(alphabet: str, length: int, count: int = 10_000) -> list[str]:
    rng = random.Random(987)
    return ["".join(rng.choice(alphabet) for _ in range(length)) for _ in range(count)]


def test_metadata_high_entropy_miss_rates_match_docs() -> None:
    """The miss rates published in docs/connect.md, measured with a fixed seed."""
    alnum = string.ascii_letters + string.digits
    measured = {
        "alnum24": _random_values(alnum, 24),
        "base64_24": _random_values(alnum + "+/", 24),
        "letters40": _random_values(string.ascii_letters, 40),
    }
    missed = {
        name: sum(1 for value in values if not connect_mod.metadata_value_rule(value))
        for name, values in measured.items()
    }

    assert missed == {"alnum24": 33, "base64_24": 37, "letters40": 168}
    docs = (Path(__file__).resolve().parents[2] / "docs" / "connect.md").read_text()
    assert "33 of 10,000" in docs
    assert "37 of 10,000" in docs
    assert "168 of 10,000" in docs


def test_metadata_key_names_alone_never_refuse(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()

    result = connect_mod.connect_provider(
        "stripe",
        repo=repo,
        token="sk_test_fixture",
        metadata_pairs=[
            "key_name=Main restricted key",
            "onepassword_item=Stripe restricted",
            "source=op://Business/Stripe/credential",
            "api_key_label=checkout",
            "mode=test",
        ],
    )

    stored = result["status"]["metadata"]
    assert stored["key_name"] == "Main restricted key"
    assert stored["onepassword_item"] == "Stripe restricted"
    assert stored["source"] == "op://Business/Stripe/credential"
    assert "source" in connect_mod.SAFE_METADATA_KEYS


def test_metadata_without_equals_does_not_echo_the_argument() -> None:
    bare = "sk_live_" + "F4k3v4lu3F4k3"

    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        connect_mod._parse_metadata([bare])

    assert caught.value.rule == "metadata_format"
    assert bare not in str(caught.value)


def test_status_hides_hand_edited_secret_values(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("cloudflare", repo=repo, token="cf-test-token")
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text())
    leaked = FAKE_SECRET_VALUES["credential_prefix:sk_"]
    config["providers"]["cloudflare"]["metadata"] = {"zone_label": leaked, "zone_id": "abc123"}
    config_path.write_text(yaml.safe_dump(config))

    status = connect_mod.status_provider("cloudflare", repo)

    assert "zone_label" not in status["metadata"]
    assert status["metadata"]["zone_id"] == "abc123"
    assert leaked not in json.dumps(status)


def _fake_op(value: str = "cf-rotated-token", *, ok: bool = True, stderr: str = ""):
    calls: list[list[str]] = []

    def run(args, cwd=None, timeout=5.0, *, env=None):
        calls.append(list(args))
        return {
            "ok": ok,
            "returncode": 0 if ok else 1,
            "stdout": value if ok else "",
            "stderr": stderr,
        }

    return run, calls


def _ok_http(monkeypatch) -> None:
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        lambda url, headers=None, **kwargs: {
            "ok": True,
            "state": "ready",
            "summary": "simulated provider response",
            "safe_to_share": True,
            "upstream": {"endpoint_family": kwargs["endpoint_family"], "safe_to_share": True},
        },
    )


def _fake_http(
    responses: dict[str, tuple[int | None, dict[str, str]]], calls: list[dict[str, Any]]
):
    """Answer `_http_get_json` by endpoint family: (http_status or None, headers)."""

    def fake(url, headers=None, **kwargs):
        family = kwargs["endpoint_family"]
        calls.append({"url": url, "family": family, "headers": dict(headers or {})})
        status, response_headers = responses.get(family, (None, {}))
        ok = status is not None and 200 <= status < 300
        if status is None:
            state = "unvalidated"
        elif ok:
            state = "ready"
        else:
            state = "invalid" if status in {400, 401, 403, 404} else "unvalidated"
        return {
            "ok": ok,
            "state": state,
            "summary": f"simulated {family}",
            "safe_to_share": True,
            "upstream": {
                "endpoint_family": family,
                "http_status": status,
                "response_received": status is not None,
                "error_codes": [],
                "error_messages": [],
                "safe_to_share": True,
            },
            "headers": response_headers,
        }

    return fake


def test_stripe_probe_stops_on_rejected_key(tmp_path: Path, monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        _fake_http({"stripe_products_read": (401, {})}, calls),
    )
    provider = connect_mod.normalize_provider("stripe")

    result = connect_mod._validate_with_provider(provider, "sk_test_fake")

    assert result["ok"] is False
    assert result["state"] == "invalid"
    assert result["provider_verified"] is False
    assert len(calls) == 1


def test_stripe_probe_unreachable_is_unvalidated(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(connect_mod, "_http_get_json", _fake_http({}, calls))

    result = connect_mod._validate_with_provider(
        connect_mod.normalize_provider("stripe"), "sk_test_fake"
    )

    assert result["state"] == "unvalidated"
    assert set(result["scopes"].values()) == {"unknown"}


def test_github_probe_reports_classic_scopes(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        _fake_http(
            {"github_authenticated_user": (200, {"X-OAuth-Scopes": "repo, read:org"})}, calls
        ),
    )
    repo = tmp_path / "biz"
    repo.mkdir()
    secret = "ghp_" + "F4k3" * 9
    connect_mod.connect_provider("github", repo=repo, token=secret)

    result = connect_mod.test_provider("github", repo)

    assert result["ok"] is True
    assert result["validation"]["token_kind"] == "classic"
    assert result["validation"]["token_scopes"] == ["repo", "read:org"]
    assert "scopes: repo, read:org" in result["validation"]["summary"]
    assert calls[0]["url"] == "https://api.github.com/user"
    assert calls[0]["headers"]["Authorization"] == f"Bearer {secret}"
    assert secret not in json.dumps(result)


def test_github_probe_fine_grained_explains_permissions(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        _fake_http({"github_authenticated_user": (200, {})}, calls),
    )

    result = connect_mod._validate_with_provider(
        connect_mod.normalize_provider("github"), "github_pat_" + "11F4K3_f4k3"
    )

    assert result["ok"] is True
    assert result["token_kind"] == "fine_grained"
    assert result["token_scopes"] == []
    assert "token's settings" in result["summary"]


def test_github_custom_connection_keeps_resolving_as_builtin(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("github", repo=repo, token="ghp_" + "F4k3" * 9, custom=False)

    assert connect_mod.read_token("github", repo)["field"] == "api_key"
    assert connect_mod.read_token("github", repo)["ok"] is True


@pytest.mark.parametrize("property_id", ["", "G-ABC123", "123; drop"])
def test_ga4_probe_needs_numeric_property_id(property_id: str, monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(connect_mod, "_http_get_json", _fake_http({}, calls))

    result = connect_mod._validate_with_provider(
        connect_mod.normalize_provider("ga4"), "ya29.fake", {"property_id": property_id}
    )

    assert result["state"] == "unvalidated"
    assert result["repair_command"] == "mb connect ga4 --metadata property_id=<property-id>"
    assert calls == []


def test_ga4_probe_reads_the_configured_property(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        connect_mod,
        "_http_get_json",
        _fake_http({"ga4_property_read": (200, {})}, calls),
    )

    result = connect_mod._validate_with_provider(
        connect_mod.normalize_provider("ga4"), "ya29.fake", {"property_id": "properties/123456"}
    )

    assert result["ok"] is True
    assert calls[0]["url"] == "https://analyticsadmin.googleapis.com/v1beta/properties/123456"


def test_http_get_json_returns_only_named_headers(monkeypatch) -> None:
    class FakeResponse:
        status = 200
        headers = {"X-OAuth-Scopes": "repo", "Set-Cookie": "session=f4k3"}

        def read(self, size: int) -> bytes:
            return b'{"login": "someone"}'

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

    seen: dict[str, Any] = {}

    def fake_urlopen(request, timeout):
        seen["method"] = request.get_method()
        return FakeResponse()

    monkeypatch.setattr(http_safe_mod, "open_no_redirect", fake_urlopen)

    result = connect_mod._http_get_json(
        "https://api.example.test/user",
        {"Authorization": "Bearer f4k3"},
        endpoint_family="example",
        response_headers=("X-OAuth-Scopes",),
    )

    assert seen["method"] == "GET"
    assert result["ok"] is True
    assert result["headers"] == {"X-OAuth-Scopes": "repo"}
    assert "someone" not in json.dumps(result)


def _hostile_headers(secret: str) -> email.message.Message:
    headers = email.message.Message()
    headers["X-OAuth-Scopes"] = f"repo, {secret}, read:org, Bearer {secret}"
    return headers


@pytest.mark.parametrize("status", [200, 401])
def test_github_probe_redacts_secret_reflected_in_scope_header(monkeypatch, status: int) -> None:
    """A hostile response echoing the request token never reaches output."""
    secret = "ghp_" + "F4k3" * 9

    class FakeResponse:
        def __init__(self) -> None:
            self.status = status
            self.headers = _hostile_headers(secret)

        def read(self, size: int) -> bytes:
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

    def fake_urlopen(request, timeout):
        if status >= 400:
            raise urllib.error.HTTPError(
                request.full_url,
                status,
                "Unauthorized",
                _hostile_headers(secret),
                io.BytesIO(b"{}"),
            )
        return FakeResponse()

    monkeypatch.setattr(http_safe_mod, "open_no_redirect", fake_urlopen)

    result = connect_mod._validate_with_provider(connect_mod.normalize_provider("github"), secret)

    assert secret not in json.dumps(result)
    assert result["token_scopes"] == ["repo", "read:org"]
    assert result["token_scopes_withheld"] == 2
    if status == 200:
        assert result["ok"] is True
        assert "scopes: repo, read:org (2 unrecognized value(s) withheld)" in result["summary"]
    else:
        assert result["ok"] is False
        assert result["state"] == "invalid"


def test_http_get_json_redacts_and_caps_returned_headers(monkeypatch) -> None:
    secret = "f4k3-request-secret-0000"

    def fake_urlopen(request, timeout):
        headers = email.message.Message()
        headers["X-OAuth-Scopes"] = f"repo,{secret}," + "x" * 2000
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", headers, io.BytesIO(b""))

    monkeypatch.setattr(http_safe_mod, "open_no_redirect", fake_urlopen)

    result = connect_mod._http_get_json(
        "https://api.example.test/user",
        {"Authorization": f"Bearer {secret}"},
        endpoint_family="example",
        response_headers=("X-OAuth-Scopes",),
    )

    returned = result["headers"]["X-OAuth-Scopes"]
    assert secret not in returned
    assert "<redacted>" in returned
    assert len(returned) <= connect_mod.RESPONSE_HEADER_MAX_CHARS


def test_generated_agents_guidance_routes_credentials_to_exec(tmp_path: Path) -> None:
    """Generated AGENTS.md sends agents to `exec`, never to `token` output."""
    rendered = codex_mod.render_agents_md(tmp_path, name="Example Co")

    text = " ".join(rendered.split())
    assert "need a credential -> `mb connect exec <provider> -- <command>`" in text
    assert "token to stdout" not in text
    assert "credentials -> `mb connect token`" not in text
    assert text.count("mb connect token") == text.count("`mb connect token` refuses")


# --- #991: a tokenless first connect records no secret it never stored ---------


def _stored_entry(repo: Path, provider_id: str) -> dict[str, Any]:
    config = yaml.safe_load((repo / ".mb" / "connect.yaml").read_text(encoding="utf-8"))
    entry: dict[str, Any] = config["providers"][provider_id]
    return entry


def test_tokenless_reconnect_keeps_existing_connected_entry(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("cloudflare", repo=repo, token="cf-test-token")
    before = _stored_entry(repo, "cloudflare")["secrets"]

    connect_mod.connect_provider("cloudflare", repo=repo, metadata_pairs=["zone_id=abc"])

    entry = _stored_entry(repo, "cloudflare")
    assert entry["connected"] is True
    assert entry["secrets"] == before
    assert entry["metadata"] == {"zone_id": "abc"}
    assert connect_mod.read_token("cloudflare", repo)["token"] == "cf-test-token"


def test_entry_written_with_a_dangling_ref_still_reads_missing_secret(
    tmp_path: Path, monkeypatch
) -> None:
    # The shape releases before #991 wrote for a tokenless first connect.
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    (repo / ".mb").mkdir(parents=True)
    repo_id = connect_mod._repo_identity(repo.resolve())["repo_id"]
    ref = connect_mod._secret_ref(repo_id, "cloudflare", "api_token")
    (repo / ".mb" / "connect.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "providers": {
                    "cloudflare": {
                        "provider": "cloudflare",
                        "connected": True,
                        "scope": "repo",
                        "secrets": {
                            "api_token": {
                                "ref": ref,
                                "backend": "local-file",
                            }
                        },
                        "metadata": {"zone_id": "abc"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    status = connect_mod.status_provider("cloudflare", repo)

    assert status["state"] == "missing_secret"
    assert status["connected"] is True
    assert status["configured"] is True
    assert status["secrets"]["api_token"]["present"] is False
    assert status["secrets"]["api_token"]["presence"] == "absent"
    assert status["repair_command"] == "mb connect cloudflare"


# --- #973: every --json failure prints one envelope on stdout --------------------


def _assert_json_failure(result: Any, *, exit_code: int, state: str) -> dict[str, Any]:
    assert result.exit_code == exit_code, (result.stdout, result.stderr)
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["state"] == state
    assert payload["result_status"] == "error"
    assert payload["errors"][0]["code"] == state
    assert payload["exit_code"] == exit_code
    assert payload["mb_command"].startswith("mb connect")
    assert payload["safe_to_share"] is True
    # The human text is unchanged and stays on stderr.
    assert result.stderr.startswith(payload["mb_command"] + ": ")
    return payload


# Credential-shaped dummy for the stderr tests; built here, never printed.
STDERR_DUMMY_CREDENTIAL = "sk_live_" + "Q" * 32


def test_connect_failure_redacts_stderr_like_the_json_copy(capsys) -> None:
    """The reporter redacts the human line too, not only the JSON envelope."""
    from mb import cli as cli_mod

    dummy = STDERR_DUMMY_CREDENTIAL
    for json_out in (True, False):
        with pytest.raises(typer.Exit):
            cli_mod._connect_failure(
                "mb connect",
                f"upstream said {dummy}; Authorization: Bearer {dummy}",
                json_out=json_out,
                exit_code=1,
                state="connect_failed",
                secrets=(dummy,),
            )
        captured = capsys.readouterr()
        assert dummy not in captured.out
        assert dummy not in captured.err
        assert connect_mod.SECRET_REPLACEMENT in captured.err


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("cloudflare", True),
        ("my-custom-provider", True),
        ("/usr/local/bin/stripe", True),
        (STDERR_DUMMY_CREDENTIAL, False),
        (FAKE_SECRET_VALUES["high_entropy"], False),
        (FAKE_SECRET_VALUES["jwt_shape"], False),
        ("x" * 65, False),
        ("two words", False),
    ],
)
def test_echoable_input_only_shows_plain_short_names(value: str, shown: bool) -> None:
    assert (connect_mod.echoable_input(value) == value) is shown
    assert (value in connect_mod.quoted_input(value)) is shown


# --- #976: backend health without providers; unknown is not absent -------------


def test_status_reports_locked_backend_with_no_providers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "macos-keychain")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    _fake_native_store(monkeypatch, "locked")
    repo = tmp_path / "biz"
    repo.mkdir()

    status = connect_mod.status_all(repo)

    assert status["providers"] == []
    backend = status["credential_backend"]
    assert backend["backend"] == "macos-keychain"
    assert backend["ok"] is False
    assert backend["state"] == "keychain_locked"
    assert backend["repair_command"].startswith("security unlock-keychain")
    assert '"locked"' not in json.dumps(backend)


def test_locked_backend_reports_presence_unknown_not_absent(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")
    config_path = repo / ".mb" / "connect.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["providers"]["resend"]["secrets"]["api_key"]["backend"] = "macos-keychain"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _fake_native_store(monkeypatch, "locked")

    status = connect_mod.status_all(repo)

    secret = status["providers"][0]["secrets"]["api_key"]
    assert secret["present"] is None
    assert secret["presence"] == "unknown"
    assert secret["backend_ok"] is False
    assert secret["backend_state"] == "keychain_locked"
    assert status["providers"][0]["state"] == "backend_unavailable"
    assert status["credential_backend"]["ok"] is False
    assert status["credential_backend"]["state"] == "keychain_locked"
    assert "re_secret_token" not in json.dumps(status)


def test_ready_and_missing_secrets_report_known_presence(tmp_path: Path, monkeypatch) -> None:
    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("resend", repo=repo, token="re_secret_token")
    connect_mod.connect_provider("cloudflare", repo=repo, metadata_pairs=["zone_id=abc"])

    status = connect_mod.status_all(repo)

    by_id = {item["provider"]: item for item in status["providers"]}
    stored = by_id["resend"]["secrets"]["api_key"]
    assert (stored["present"], stored["presence"]) == (True, "present")
    missing = by_id["cloudflare"]["secrets"]["api_token"]
    assert (missing["present"], missing["presence"]) == (False, "absent")
    assert status["credential_backend"] == {
        "backend": "local-file",
        "ok": True,
        "state": "ready",
        "summary": "Configured credential backend(s) are ready: local-file.",
        "repair": "",
        "repair_command": "",
        "safe_to_share": True,
    }


def test_tokenless_slot_does_not_vouch_for_backend_health(tmp_path: Path, monkeypatch) -> None:
    # The tokenless entry reports backend local-file, as before, but asked no
    # backend anything; health still comes from the backend a connect would use.
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "macos-keychain")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider(
        "cloudflare", repo=repo, metadata_pairs=["zone_id=abc"], secret_backend="local-file"
    )
    _fake_native_store(monkeypatch, "locked")

    status = connect_mod.status_all(repo)

    assert status["providers"][0]["secrets"]["api_token"]["backend"] == "local-file"
    assert status["credential_backend"]["backend"] == "macos-keychain"
    assert status["credential_backend"]["state"] == "keychain_locked"


def _record_google_oauth_grant(repo: Path, *, user_scope: bool = False) -> str:
    """Store a fake, well-formed grant in the local-file backend and record its ref."""

    config = connect_mod._read_config(repo.resolve())
    repo_id = str(config["repo_id"])
    ref = connect_mod._secret_ref(repo_id, "google", connect_mod.GOOGLE_OAUTH_GRANT_SLOT)
    grant = {
        "client_id": "fake-client.apps.example.com",
        "client_secret": "fake-oauth-grant-json",
        "refresh_token": "fake-oauth-grant-json",
    }
    credential_store_mod.SecretStore("local-file").set(ref, json.dumps(grant))
    slot = {"ref": ref, "backend": "local-file"}
    if user_scope:
        data = connect_mod._read_user_scope()
        entry = data["repos"][repo_id]["providers"]["google"]
        entry["secrets"][connect_mod.GOOGLE_OAUTH_GRANT_SLOT] = slot
        connect_mod._write_user_scope(data)
    else:
        config["providers"]["google"]["secrets"][connect_mod.GOOGLE_OAUTH_GRANT_SLOT] = slot
        connect_mod._write_config(repo.resolve(), config)
    return ref


def test_google_missing_oauth_grant_is_missing_secret(tmp_path: Path, monkeypatch) -> None:
    """A recorded sign-in grant that is gone is never `ready` (#1073)."""

    _local_secret_env(monkeypatch, tmp_path)
    repo = tmp_path / "biz"
    repo.mkdir()
    connect_mod.connect_provider("google", repo=repo, token="google-token")
    ref = _record_google_oauth_grant(repo)
    # The entry records the grant but the item is gone from the store.
    credential_store_mod.SecretStore("local-file").delete(ref)

    item = connect_mod.status_provider("google", repo)

    grant = item["secrets"][connect_mod.GOOGLE_OAUTH_GRANT_SLOT]
    assert grant["optional"] is True
    assert grant["presence"] == "absent"
    assert item["state"] == "missing_secret"
    assert item["stored"] is False
    assert item["repair_command"] == (
        "mb connect google --oauth --reauth --client-file <Desktop client JSON>"
    )


def _tree_snapshot(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {str(path): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


# Documented: an ordinary value shaped like `user:pw@host` is refused.
@pytest.mark.parametrize(
    "value",
    [
        "label:rowan@example.invalid",
        "mailto:rowan@example.invalid",
        "https://example.invalid/report:rowan@example.invalid",
    ],
)
def test_metadata_refuses_ordinary_values_shaped_like_a_login(value: str) -> None:
    assert connect_mod.metadata_value_rule(value) == "url_password"
