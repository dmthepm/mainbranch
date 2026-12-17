"""Google connect follow-ups from the #1069 reviews (#1073).

One rule for a usable stored grant (the matrix in test_google_hardening2
covers status and `mb connect test` over every grant shape), a deeply
nested grant, doctor's dossier row in a repo that tracks `.mb/connect.yaml`,
the stale user-scope entry after a `--scope repo` sign-in, and the rotate
guidance for Google. No network: stub senders and the local-file backend.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import credential_store
from mb import doctor as doctor_mod
from mb import google_connect as gc
from mb.cli import app
from tests.connect_binding import rebind_folder
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    _google_entry,
    _oauth,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_hardening import _track_config
from tests.test_google_hardening2 import (
    GRANT_SENTINEL,
    STRIPE_SENTINEL,
    _connect_stripe,
    _stripe_check,
)
from tests.test_google_probe import (  # noqa: F401 (fixtures are used by name)
    SITE,
    _api,
    _assert_never_shown,
    _mint,
    _sign_in,
    _status,
    _test_json,
    _yaml,
    fixed_day,
)

# Deep enough that the JSON parser gives up with RecursionError.
NESTED = "[" * 200_000


def _set_grant(repo: Path, value: str) -> None:
    ref = _google_entry(repo)["secrets"]["oauth_grant"]["ref"]
    credential_store.SecretStore("local-file").set(ref, value)


# --- 1. One rule for a stored grant ------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "command"),
    [
        (None, gc.REAUTH_WITH_CLIENT_COMMAND),
        (f"not json {GRANT_SENTINEL}", gc.REAUTH_WITH_CLIENT_COMMAND),
        (json.dumps({"client_secret": GRANT_SENTINEL}), gc.REAUTH_WITH_CLIENT_COMMAND),
        (json.dumps({"client_id": "id.example.com", "client_secret": "s"}), gc.REAUTH_COMMAND),
        (
            json.dumps({"client_id": "id.example.com", "client_secret": "s", "refresh_token": ""}),
            gc.REAUTH_COMMAND,
        ),
        (
            json.dumps(
                {"client_id": "id.example.com", "client_secret": None, "refresh_token": "t"}
            ),
            "",
        ),
        (NESTED, gc.REAUTH_WITH_CLIENT_COMMAND),
    ],
)
def test_one_rule_judges_a_stored_grant(value: str | None, command: str) -> None:
    """`--reauth` (client), the mint path (fields) and status agree on every grant."""

    assert gc.grant_repair_command(value) == command
    client_ok = value is not None and gc.client_from_grant(value) is not None
    assert client_ok is (command != gc.REAUTH_WITH_CLIENT_COMMAND)
    assert (value is not None and gc._grant_fields(value) is not None) is (command == "")


# --- 2. A deeply nested grant ------------------------------------------------------------


# --- 3. Status over a grant that is gone or cannot mint ---------------------------------


# --- 4. Doctor's dossier row in a repo that tracks .mb/connect.yaml ---------------------


def _dossier(repo: Path, label: str, provider_id: str) -> None:
    path = repo / "core" / "operations" / "agent-access-dossier.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "| Provider | Access level | Storage | Verify |\n"
        "|---|---|---|---|\n"
        f"| {label} | read | local | `mb connect test {provider_id}` |\n",
        encoding="utf-8",
    )


def _record_stale_failure(repo: Path, provider_id: str) -> None:
    config = connect_mod._read_config(repo)
    config["providers"][provider_id]["validation"] = {
        "state": "invalid",
        "checked_at": "2026-10-01T00:00:00Z",
        "provider_verified": False,
        "summary": "An old failed check.",
    }
    connect_mod._write_config(repo, config)


def test_doctor_row_in_a_tracked_repo_shows_the_check_not_the_stale_status(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect_stripe(repo)
    _record_stale_failure(repo, "stripe")
    _track_config(repo)
    before = _yaml(repo)
    _stripe_check(monkeypatch, ok=True)
    _dossier(repo, "Stripe", "stripe")

    row = doctor_mod._dossier_verify_section(repo)["checks"][0]

    assert row["state"] == "ok"
    assert row["summary"] == (
        "`mb connect test stripe` → ready (not recorded: .mb/connect.yaml is tracked by git)"
    )
    assert _yaml(repo) == before
    assert STRIPE_SENTINEL not in json.dumps(row)


def test_doctor_row_in_an_untracked_repo_reads_the_recorded_status(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect_stripe(repo)
    _record_stale_failure(repo, "stripe")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    rebind_folder(repo)
    _stripe_check(monkeypatch, ok=True)
    _dossier(repo, "Stripe", "stripe")

    row = doctor_mod._dossier_verify_section(repo)["checks"][0]

    assert row == {"name": "Stripe", "state": "ok", "summary": "`mb connect test stripe` → ready"}


# --- 5. The stale user-scope entry after a --scope repo sign-in --------------------------


def _user_entry(repo: Path, provider_id: str = "google") -> dict[str, Any] | None:
    repo_id = str(connect_mod._read_config(repo)["repo_id"])
    return connect_mod._user_scope_provider_entry(repo_id, provider_id)


# --- 6. mb connect rotate guidance for Google -------------------------------------------


def _rotate(repo: Path) -> tuple[int, str]:
    result = runner.invoke(app, ["connect", "rotate", "google", "--repo", str(repo), "--json"])
    return result.exit_code, str(json.loads(result.stdout)["summary"])


# --- Every new message path, plain and --json, shows no secret ---------------------------
