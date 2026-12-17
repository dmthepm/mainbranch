"""User-scope record writes beyond connect: `mb connect test` and Google sign-in (#1125).

A full disk or an I/O error while recording a check, signing in to Google in
user scope, or writing back the refresh-token expiry after a read is handled
like #1120's connect path: the true cause, no traceback, nothing left half
changed. Temporary stores, stub token endpoint, no network.
"""

# ruff: noqa: F811
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb.cli import app
from tests.test_connect_followups_1116 import DETAIL, _doctor_row
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    _config,
    _local_secrets,
    _oauth,
    _signin_args,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        connect_mod,
        "_run_command",
        lambda *a, **kw: {"ok": True, "returncode": 0, "stdout": "fake-renewal", "stderr": ""},
    )
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_http(url: str, headers: Any = None, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "state": "ready",
            "summary": "Cloudflare credential validated with provider.",
            "safe_to_share": True,
            "upstream": {
                "endpoint_family": kwargs.get("endpoint_family", ""),
                "http_status": 200,
                "response_received": True,
                "error_codes": [],
                "error_messages": [],
                "safe_to_share": True,
            },
        }

    monkeypatch.setattr(connect_mod, "_http_get_json", fake_http)


def _assert_clean(result: Any) -> None:
    for leak in (DETAIL, "Traceback", "unexpected error", "OSError", "errno"):
        assert leak not in result.output, leak


def _test_cloudflare(repo: Path, as_json: bool) -> Any:
    args = ["connect", "test", "cloudflare", "--repo", str(repo)]
    return runner.invoke(app, [*args, *(["--json"] if as_json else [])])


# --- 1. mb connect test -----------------------------------------------------------------


def test_doctor_names_a_user_scope_file_that_could_not_be_written(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _doctor_row(repo, monkeypatch, "user_scope_write_failed") == (
        "`mb connect test stripe` → ready "
        "(not recorded: the user-scope connect file could not be written)"
    )


# --- 2. mb connect google --oauth --scope user ------------------------------------------


def _google_user_args(client_file: Path) -> list[str]:
    return [*_signin_args(client_file), "--scope", "user"]


def _secrets_equal(before: dict[str, str]) -> bool:
    return bool(_local_secrets() == before)


# --- 3. the read-time write-back --------------------------------------------------------


# --- EACCES, home-relative paths, and a restore that fails for only one slot -------------
