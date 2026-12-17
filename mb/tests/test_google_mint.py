"""Tests for read-time minting on an OAuth `google` connection (#1004, PR4).

`read_token`, `mb connect token google` and `mb connect exec google` mint a
short-lived access token from the stored grant. No network: the token
endpoint is a stub sender, and the loopback-only guard, the local-file
credential store and the synthetic sentinels come from test_google_connect.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import credential_store as credential_store_mod
from mb import google_connect as gc
from mb import google_oauth as go
from mb.cli import app
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    CLIENT_ID,
    CLIENT_SECRET,
    LEGACY_TOKEN,
    MINTED,
    REFRESH,
    REFRESH_2,
    SENTINELS,
    FailingSet,
    _config,
    _google_entry,
    _local_secrets,
    _oauth,
    _signin_args,
    _stored_grant,
    assert_no_sentinel,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)

MINTED_2 = "SYNTH-MINTED-0002"
DESCRIPTION = "SYNTH-DESCRIPTION-0001"
# Never printed by a read: the long-lived grant and Google's free text.
GRANT_SENTINELS = (CLIENT_SECRET, REFRESH, REFRESH_2, DESCRIPTION)


class MintEndpoint:
    """Stub token endpoint for the refresh grant only."""

    def __init__(
        self,
        *,
        status: int = 200,
        payload: Any = None,
        raw: bytes | None = None,
        raises: BaseException | None = None,
        tokens: tuple[str, ...] = (MINTED,),
    ) -> None:
        self.status = status
        self.payload = payload
        self.raw = raw
        self.raises = raises
        self.tokens = tokens
        self.calls: list[dict[str, list[str]]] = []

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        import urllib.parse

        assert url == go.TOKEN_ENDPOINT
        fields = urllib.parse.parse_qs(body.decode("ascii"))
        assert fields["grant_type"] == ["refresh_token"]
        self.calls.append(fields)
        if self.raises is not None:
            raise self.raises
        if self.raw is not None:
            return self.status, self.raw
        payload = self.payload
        if payload is None:
            token = self.tokens[min(len(self.calls), len(self.tokens)) - 1]
            payload = {"access_token": token, "expires_in": 3599, "token_type": "Bearer"}
        return self.status, json.dumps(payload).encode("utf-8")


def _signed_in(repo: Path, client_file: Path, google: Any, *extra: str) -> None:
    google()
    result = _oauth(repo, *_signin_args(client_file), *extra)
    assert result.exit_code == 0, result.output


def _mint_with(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> MintEndpoint:
    endpoint = MintEndpoint(**kwargs)
    monkeypatch.setattr(gc, "token_sender", endpoint)
    return endpoint


def _no_google(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> tuple[int, bytes]:
        pytest.fail("Google's token endpoint was called")

    monkeypatch.setattr(gc, "token_sender", refuse)


def _token(repo: Path) -> Any:
    return runner.invoke(app, ["connect", "token", "google", "--repo", str(repo), "--print"])


def _status(repo: Path) -> tuple[int, dict[str, Any]]:
    result = runner.invoke(app, ["connect", "status", "google", "--repo", str(repo), "--json"])
    return result.exit_code, json.loads(result.stdout)


CHILD = """
import json, os, sys
with open(sys.argv[2], encoding="utf-8") as stream:
    secrets = json.load(stream)
report = {
    "names_holding_minted": sorted(k for k, v in os.environ.items() if v == secrets["minted"]),
    "names_holding_grant": sorted(
        k for k, v in os.environ.items() if any(s in v for s in secrets["grant"])
    ),
    "argv_leak": any(s in " ".join(sys.argv[3:]) for s in secrets["grant"] + [secrets["minted"]]),
}
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(report, handle)
print("child ran")
sys.exit(int(os.environ.get("CHILD_EXIT", "0")))
"""


def _exec(repo: Path, report: Path, *extra: str) -> Any:
    # In a file: exec refuses a child with the credential in its arguments.
    secrets = report.with_name(f"{report.name}.secrets")
    secrets.write_text(
        json.dumps({"minted": MINTED, "grant": list(GRANT_SENTINELS)}), encoding="utf-8"
    )
    command = [sys.executable, "-c", CHILD, str(report), str(secrets), *extra]
    return runner.invoke(
        app,
        [
            "connect",
            "exec",
            "google",
            "--repo",
            str(repo),
            "--keep-env",
            "CHILD_EXIT",
            "--",
            *command,
        ],
    )


# --- Minting -----------------------------------------------------------------


# --- Failures ----------------------------------------------------------------

FAILURES: dict[str, dict[str, Any]] = {
    "invalid_grant": {
        "endpoint": {
            "status": 400,
            "payload": {"error": "invalid_grant", "error_description": DESCRIPTION},
        },
        "rule": "reauth_required",
        "state": "reauth_required",
        "repair": "mb connect google --oauth --reauth",
        "recorded": True,
    },
    "invalid_rapt": {
        "endpoint": {
            "status": 400,
            "payload": {
                "error": "invalid_grant",
                "error_subtype": "invalid_rapt",
                "error_description": DESCRIPTION,
            },
        },
        "rule": "reauth_required",
        "state": "reauth_required",
        "repair": "mb connect google --oauth --reauth",
        "recorded": True,
    },
    "unreachable": {
        "endpoint": {"raises": OSError(f"connection refused {DESCRIPTION}")},
        "rule": "token_unreachable",
        "state": "unvalidated",
        "repair": "",
        "recorded": False,
    },
    "transport_value_error": {
        "endpoint": {"raises": ValueError(f"bad url {DESCRIPTION}")},
        "rule": "token_unreachable",
        "state": "unvalidated",
        "repair": "",
        "recorded": False,
    },
    "malformed_html": {
        "endpoint": {"raw": f"<html>{DESCRIPTION}</html>".encode()},
        "rule": "token_response_malformed",
        "state": "unvalidated",
        "repair": "",
        "recorded": False,
    },
    "malformed_no_token": {
        "endpoint": {"payload": {"token_type": "Bearer", "note": DESCRIPTION}},
        "rule": "token_response_malformed",
        "state": "unvalidated",
        "repair": "",
        "recorded": False,
    },
    "server_error": {
        "endpoint": {"status": 503, "payload": {"error_description": DESCRIPTION}},
        "rule": "token_request_failed",
        "state": "unvalidated",
        "repair": "",
        "recorded": False,
    },
    "invalid_client": {
        "endpoint": {
            "status": 401,
            "payload": {"error": "invalid_client", "error_description": DESCRIPTION},
        },
        "rule": "oauth_client_rejected",
        "state": "invalid",
        "repair": gc.REAUTH_WITH_CLIENT_COMMAND,
        "recorded": False,
    },
}


# --- Legacy and other providers are unchanged --------------------------------


def test_ga4_provider_is_untouched(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connect_mod.connect_provider("ga4", repo=repo, token=LEGACY_TOKEN)
    _no_google(monkeypatch)

    result = connect_mod.read_token("ga4", repo)

    assert result["token"] == LEGACY_TOKEN
    assert "rule" not in result
    assert "credential_mode" not in connect_mod.status_provider("ga4", repo)


def test_not_connected_google_is_unchanged(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_google(monkeypatch)
    result = connect_mod.read_token("google", repo)
    assert result["state"] == "not_connected"
    assert "rule" not in result


# --- exec exit codes ---------------------------------------------------------


# --- Status ------------------------------------------------------------------


# --- Bootstrap follow-ups: Ctrl-C, crashes and user scope --------------------


class InterruptingSet:
    """Let the first ``after`` credential writes through, then raise ``exc``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, after: int, exc: BaseException) -> None:
        self.count = 0
        real_set = credential_store_mod.SecretStore.set

        def fake_set(store: Any, ref: str, value: str, **kwargs: Any) -> None:
            self.count += 1
            if self.count > after:
                raise exc
            real_set(store, ref, value, **kwargs)

        monkeypatch.setattr(credential_store_mod.SecretStore, "set", fake_set)


# --- Leaks -------------------------------------------------------------------
