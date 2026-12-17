"""User-scope write failures other than read-only, and doctor's not-recorded label (#1116).

A full disk, an I/O error or a failed rename while writing the user-scope
record restores the credential like the read-only case does; `mb doctor`
names the real reason a check was not recorded. Temporary stores, no network.
"""

# ruff: noqa: F811
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import doctor as doctor_mod
from mb.durable import atomic_write_text
from tests.test_connect_followups_1076 import (
    _assert_untouched,
    _freeze_user_scope,
    _user_scope_cloudflare,
)
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_hardening3 import _dossier

TOKEN = "sk_live_" + "Q" * 28
DETAIL = "synthetic-backend-detail-1116"


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        connect_mod,
        "_run_command",
        lambda *a, **kw: {"ok": True, "returncode": 0, "stdout": "fake-renewal", "stderr": ""},
    )
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")


def _fail_user_write(path: Path, how: str, code: int, monkeypatch: Any) -> None:
    """Make writing the user-scope file fail with ``code``, never read-only."""

    if how == "rename":
        real_replace = os.replace

        def replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
            if Path(dst) == path:
                raise OSError(code, DETAIL)
            real_replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", replace)
        return
    real_atomic = atomic_write_text

    def atomic(file: Path, *args: Any, **kwargs: Any) -> None:
        if file == path:
            raise OSError(code, DETAIL)
        real_atomic(file, *args, **kwargs)

    monkeypatch.setattr(connect_mod, "atomic_write_text", atomic)


# --- mb doctor: the not-recorded label follows the reason ---------------------------------


def _doctor_row(repo: Path, monkeypatch: pytest.MonkeyPatch, reason: str) -> str:
    result = {
        "ok": True,
        "state": "ready",
        "recorded": False,
        "not_recorded_reason": reason,
        "status": {"state": "invalid"},
    }
    monkeypatch.setattr(connect_mod, "test_provider", lambda *a, **kw: result)
    _dossier(repo, "Stripe", "stripe")
    return str(doctor_mod._dossier_verify_section(repo)["checks"][0]["summary"])


def test_doctor_names_a_tracked_connect_yaml(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _doctor_row(repo, monkeypatch, "connect_yaml_tracked") == (
        "`mb connect test stripe` → ready (not recorded: .mb/connect.yaml is tracked by git)"
    )


def test_doctor_names_a_read_only_user_scope_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _doctor_row(repo, monkeypatch, "user_scope_read_only") == (
        "`mb connect test stripe` → ready (not recorded: the user-scope connect file is read-only)"
    )


def test_doctor_guesses_no_cause_for_another_reason(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _doctor_row(repo, monkeypatch, "a_future_reason")

    assert row == "`mb connect test stripe` → ready (not recorded)"


def test_doctor_row_over_a_real_read_only_user_scope_file(repo: Path) -> None:
    _user_scope_cloudflare(repo)
    frozen = _freeze_user_scope()
    _dossier(repo, "Cloudflare", "cloudflare")

    row = doctor_mod._dossier_verify_section(repo)["checks"][0]

    assert row["summary"].endswith("(not recorded: the user-scope connect file is read-only)")
    assert ".mb/connect.yaml is tracked" not in row["summary"]
    _assert_untouched(frozen)
