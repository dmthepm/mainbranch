"""Second round of Google connect hardening follow-ups (#1066).

The tracked-file check when git cannot answer, a first sign-in after a
metadata-only entry, product lines after `reauth_required`, a legacy
`keyring` record, `--oauth` next steps for Google, the PKCE wording, and the
tracked-file rule for other providers' `mb connect test`. No network: stub
senders and the local-file backend, as in test_google_hardening.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import credential_store
from mb import google_connect as gc
from mb import google_oauth as go
from mb.cli import app
from tests.connect_binding import rebind_folder
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    ACCESS,
    REFRESH,
    _google_entry,
    _oauth,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_hardening import _plain
from tests.test_google_probe import (  # noqa: F401 (fixtures are used by name)
    SITE,
    _api,
    _assert_never_shown,
    _mint,
    _sign_in,
    _status,
    _test,
    _test_json,
    _yaml,
    fixed_day,
)

STRIPE_SENTINEL = "sk_test_SYNTH_HARDEN2_SENTINEL_0042"


def _fake_git(tmp_path: Path, exit_code: int) -> Path:
    """A directory holding a `git` that always exits ``exit_code``."""

    bin_dir = tmp_path / "fake-git-bin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
    script.chmod(0o755)
    return bin_dir


def _reauth_on_next_check(repo: Path, client_file: Path, google: Any, monkeypatch: Any) -> None:
    _sign_in(repo, client_file, google, monkeypatch)
    _mint(monkeypatch, status=400, payload={"error": "invalid_grant"})


# --- F1. The tracked-file check fails closed inside a git checkout --------------------------


def test_a_timeout_counts_a_checkout_as_tracked(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".git").mkdir()

    def slow(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="git", timeout=5)

    monkeypatch.setattr(subprocess, "run", slow)

    assert connect_mod.config_tracked_by_git(repo) is True


def test_an_untracked_file_in_a_checkout_still_reads_as_untracked(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    rebind_folder(repo)
    (repo / ".mb").mkdir()
    (repo / ".mb" / "connect.yaml").write_text("version: 1\n", encoding="utf-8")

    assert connect_mod.config_tracked_by_git(repo) is False


# --- F2. A first sign-in after a metadata-only entry ----------------------------------------


# --- F3. Product lines after reauth_required ------------------------------------------------


# --- F4. A legacy keyring record and MB_CONNECT_SECRET_BACKEND ------------------------------


# --- N2. Google's next steps name --oauth ---------------------------------------------------


def _run_named(repo: Path, command: str, client_file: Path) -> Any:
    """Run a `next:` command exactly as named, with the client file filled in."""

    named = command.replace("<Desktop client JSON>", str(client_file)).split()
    assert named[:2] == ["mb", "connect"]
    return runner.invoke(app, [*named[1:], "--repo", str(repo), "--json"])


def _wipe(repo: Path, *slots: str) -> None:
    for slot in slots:
        ref = _google_entry(repo)["secrets"][slot]["ref"]
        credential_store.SecretStore("local-file").delete(ref)


# --- N3. The authorization-code wording -----------------------------------------------------


def test_authorization_code_rejected_covers_a_mismatched_request() -> None:
    message = go._RULE_MESSAGES["authorization_code_rejected"]

    assert "did not match the sign-in request" in message
    assert "code_challenge" not in message


# --- Other providers' mb connect test and a tracked config ----------------------------------


def _stripe_check(monkeypatch: pytest.MonkeyPatch, *, ok: bool) -> None:
    def validate(provider: Any, secret: str, metadata: Any = None, **kwargs: Any) -> Any:
        assert secret == STRIPE_SENTINEL
        return {
            "ok": ok,
            "state": "ready" if ok else "invalid",
            "checked_at": connect_mod._now(),
            "provider_verified": ok,
            "summary": "Stripe accepted the key." if ok else "Stripe refused the key.",
            "repair": "" if ok else "Replace the key.",
            "repair_command": "" if ok else "mb connect stripe",
            "safe_to_share": True,
        }

    monkeypatch.setattr(connect_mod, "_validate_with_provider", validate)


def _connect_stripe(repo: Path) -> None:
    connect_mod.connect_provider("stripe", repo=repo, token=STRIPE_SENTINEL)


# --- Fix round 2: every stored-grant state names a command that is not refused ---------

GRANT_SENTINEL = "SYNTH-GRANT-SENTINEL-0077"
GRANT_SHAPES = (
    "absent",
    "valid",
    "garbage",
    "json_list",
    "client_id_missing",
    "client_id_empty",
    "client_secret_not_string",
    "refresh_token_missing",
)
# Shapes whose OAuth client `--reauth` can still read (#1073: one rule for a grant).
CLIENT_READABLE = ("valid", "refresh_token_missing")
VALIDATIONS = ("none", "ok", "invalid", "reauth_required")
SIGN_IN_PREFIX = "mb connect google --oauth"


def _grant_value(shape: str, valid: dict[str, Any]) -> str | None:
    if shape == "absent":
        return None
    if shape == "valid":
        return json.dumps(valid)
    if shape == "garbage":
        return f"not json {{ {GRANT_SENTINEL}"
    if shape == "json_list":
        return json.dumps([GRANT_SENTINEL, valid["client_id"]])
    if shape == "refresh_token_missing":
        # A valid client, so bare `--reauth` works, but nothing to mint with.
        return json.dumps({key: value for key, value in valid.items() if key != "refresh_token"})
    broken = {**valid, "refresh_token": GRANT_SENTINEL}
    if shape == "client_id_missing":
        broken.pop("client_id")
    elif shape == "client_id_empty":
        broken["client_id"] = ""
    else:
        broken["client_secret"] = 7
    return json.dumps(broken)


def _matrix_state(
    repo: Path,
    client_file: Path,
    google: Any,
    monkeypatch: pytest.MonkeyPatch,
    grant: str,
    token: str,
    recorded: str,
) -> None:
    """Sign in (repo untracked), then put the store and the record into one cell."""

    for path in (repo / ".mb", repo.parent / "home"):
        if path.exists():
            shutil.rmtree(path)
    gc.forget_minted()
    _sign_in(repo, client_file, google, monkeypatch)
    entry = _google_entry(repo)
    store = credential_store.SecretStore("local-file")
    grant_ref = entry["secrets"]["oauth_grant"]["ref"]
    valid = json.loads(store.probe(grant_ref).value)
    value = _grant_value(grant, valid)
    if value is None:
        store.delete(grant_ref)
    else:
        store.set(grant_ref, value)
    if token == "absent":
        store.delete(entry["secrets"]["access_token"]["ref"])
    config = connect_mod._read_config(repo)
    google_entry = config["providers"]["google"]
    if recorded == "none":
        google_entry.pop("validation", None)
    elif recorded == "invalid":
        google_entry["validation"] = {
            "state": "invalid",
            "checked_at": "2026-10-06T00:00:00Z",
            "provider_verified": False,
            "summary": "Google refused the stored sign-in's access.",
            "rule": "search_console_auth_rejected",
            "repair": f"Run `{gc.REAUTH_COMMAND}`.",
            "repair_command": gc.REAUTH_COMMAND,
        }
    elif recorded == "reauth_required":
        google_entry["validation"] = {
            "state": "reauth_required",
            "checked_at": "2026-10-06T00:00:00Z",
            "provider_verified": False,
            "summary": "Google refused the stored sign-in (expired or revoked).",
            "rule": "reauth_required",
            "repair": f"Run `{gc.REAUTH_COMMAND}` in a terminal (a person, not an agent).",
            "repair_command": gc.REAUTH_COMMAND,
        }
    # "ok" keeps the passing check the sign-in itself recorded.
    connect_mod._write_config(repo, config)
    gc.forget_minted()


def _next_line(output: str) -> str:
    lines = [line for line in _plain(output).splitlines() if line.startswith("next: ")]
    return lines[-1][len("next: ") :] if lines else ""


def _run_next(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch, command: str
) -> Any:
    """Run a named next step against the current state; stubs stand in for Google."""

    if command.startswith(SIGN_IN_PREFIX):
        google()
        _api(monkeypatch)
    else:
        _mint(monkeypatch)
        _api(monkeypatch)
    return _run_named(repo, command, client_file)
