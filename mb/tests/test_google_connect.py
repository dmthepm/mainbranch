"""Tests for `mb connect google --oauth` (mb.google_connect and its CLI wiring).

No network: an autouse guard fails any lookup or connection that is not
127.0.0.1. The browser is an injected opener that sends Google's redirect
through the real loopback receiver; the token endpoint is a stub sender. The
credential store is the local-file backend under a temporary MAINBRANCH_HOME.
Every secret is a synthetic sentinel so leak checks can search for it.
"""

from __future__ import annotations

import http.client
import io
import json
import socket
import threading
import urllib.parse
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from mb import connect as connect_mod
from mb import credential_store as credential_store_mod
from mb import google_connect as gc
from mb import google_oauth as go

runner = CliRunner()

CLIENT_ID = "0000-synthetic.apps.example.invalid"
CLIENT_SECRET = "SYNTH-CLIENT-SECRET-0001"
REFRESH = "SYNTH-REFRESH-0001"
REFRESH_2 = "SYNTH-REFRESH-0002"
ACCESS = "SYNTH-ACCESS-0001"
MINTED = "SYNTH-MINTED-0001"
CODE = "SYNTH-CODE-0001"
VERIFIER = "SYNTH-VERIFIER-0001-" + "v" * 40
LEGACY_TOKEN = "SYNTH-LEGACY-ACCESS-0001"
SENTINELS = (CLIENT_SECRET, REFRESH, REFRESH_2, ACCESS, CODE, VERIFIER)
BOTH_SCOPES = " ".join(go.SCOPES)

PROVIDER_ID = "google"
GRANT_SLOT = connect_mod.GOOGLE_OAUTH_GRANT_SLOT
TOKEN_SLOT = "access_token"
METADATA_GRANTS = connect_mod.GOOGLE_OAUTH_GRANTS_METADATA

_REAL_GETADDRINFO = socket.getaddrinfo
_REAL_CREATE_CONNECTION = socket.create_connection


@pytest.fixture(autouse=True)
def loopback_only_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in {"127.0.0.1", b"127.0.0.1"}:
            raise OSError("network blocked in tests")
        return _REAL_GETADDRINFO(host, *args, **kwargs)

    def guarded_create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        if address[0] != "127.0.0.1":
            raise OSError("network blocked in tests")
        return _REAL_CREATE_CONNECTION(address, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)


@pytest.fixture(autouse=True)
def google_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Minted tokens live for the process; each test starts without any.
    gc.forget_minted()
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    for provider in connect_mod.PROVIDERS:
        for env_var in provider.env_vars:
            monkeypatch.delenv(env_var, raising=False)
    # A fixed sentinel verifier, so leak checks can look for it.
    monkeypatch.setattr(go, "new_code_verifier", lambda: VERIFIER)
    yield
    gc.forget_minted()


def assert_no_sentinel(text: str) -> None:
    for sentinel in SENTINELS:
        assert sentinel not in text


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "biz"
    path.mkdir()
    return path


@pytest.fixture()
def client_file(tmp_path: Path) -> Path:
    path = tmp_path / "client_secret_synthetic.json"
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": ["http://localhost"],
                }
            }
        ),
        encoding="utf-8",
    )
    return path


# --- Fake browser and token endpoint -----------------------------------------


def _loopback_get(redirect_uri: str, path: str) -> int:
    parsed = urllib.parse.urlsplit(redirect_uri)
    conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        assert_no_sentinel(response.read().decode("utf-8"))
        return int(response.status)
    finally:
        conn.close()


class Browser:
    """An opener that plays the person in the browser.

    ``mode`` picks what Google sends back to the loopback redirect. The
    redirect runs in a thread, as a real browser would, after the opener
    returns and the receiver starts waiting.
    """

    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.urls: list[str] = []
        self.statuses: list[int] = []
        self.threads: list[threading.Thread] = []

    def params(self) -> dict[str, str]:
        query = urllib.parse.urlsplit(self.urls[-1]).query
        return {key: values[0] for key, values in urllib.parse.parse_qs(query).items()}

    def __call__(self, url: str) -> bool:
        self.urls.append(url)
        params = self.params()
        redirect_uri, state = params["redirect_uri"], params["state"]
        paths: list[str] = []
        if self.mode == "wrong_path_first":
            paths.append(f"/favicon.ico?{urllib.parse.urlencode({'state': state, 'code': CODE})}")
        if self.mode in {"ok", "wrong_path_first"}:
            paths.append(f"/?{urllib.parse.urlencode({'state': state, 'code': CODE})}")
        elif self.mode == "wrong_state":
            paths.append(f"/?{urllib.parse.urlencode({'state': 'forged', 'code': CODE})}")
        elif self.mode == "denied":
            paths.append(f"/?{urllib.parse.urlencode({'state': state, 'error': 'access_denied'})}")

        def run() -> None:
            for path in paths:
                self.statuses.append(_loopback_get(redirect_uri, path))

        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        return True

    def join(self) -> None:
        for thread in self.threads:
            thread.join(timeout=10)


class TokenEndpoint:
    """Stub for https://oauth2.googleapis.com/token that checks PKCE."""

    def __init__(
        self,
        browser: Browser | None = None,
        *,
        scope: str = BOTH_SCOPES,
        refresh: str | None = REFRESH,
        status: int = 200,
        raises: BaseException | None = None,
    ) -> None:
        self.browser = browser
        self.scope = scope
        self.refresh = refresh
        self.status = status
        self.raises = raises
        self.calls: list[dict[str, list[str]]] = []

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        assert url == go.TOKEN_ENDPOINT
        fields = urllib.parse.parse_qs(body.decode("ascii"))
        self.calls.append(fields)
        if self.raises is not None:
            raise self.raises
        if fields["grant_type"] == ["refresh_token"]:
            # Read-time minting (`mb connect token`/`exec`): a fresh access token.
            minted = {"access_token": MINTED, "expires_in": 3599, "token_type": "Bearer"}
            return 200, json.dumps(minted).encode("utf-8")
        if self.browser is not None and self.browser.urls:
            challenge = self.browser.params()["code_challenge"]
            assert go.code_challenge(fields["code_verifier"][0]) == challenge
        payload: dict[str, Any] = {
            "access_token": ACCESS,
            "expires_in": 3599,
            "scope": self.scope,
            "token_type": "Bearer",
        }
        if self.refresh:
            payload["refresh_token"] = self.refresh
            payload["refresh_token_expires_in"] = 604799
        return self.status, json.dumps(payload).encode("utf-8")


@pytest.fixture()
def google(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[..., tuple[Browser, TokenEndpoint]]]:
    """Install a fake browser and token endpoint for CLI runs."""

    browsers: list[Browser] = []

    def install(mode: str = "ok", **endpoint: Any) -> tuple[Browser, TokenEndpoint]:
        browser = Browser(mode)
        browsers.append(browser)
        sender = TokenEndpoint(browser, **endpoint)
        monkeypatch.setattr(gc, "token_sender", sender)
        return browser, sender

    yield install
    for browser in browsers:
        browser.join()


class _Seeded:
    """What a seeded sign-in returns, shaped like a CLI result."""

    exit_code = 0
    output = ""
    stderr = ""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.stdout = json.dumps(payload)


def _oauth(repo: Path, *args: str, input: str | None = None) -> Any:
    """Leave the repo signed in to Google, the way the retired sign-in once did.

    `mb connect` and its browser sign-in are gone, so a test that needs a signed-in
    repo seeds the stored grant, access token and config record directly. The live
    read path (`mb google ...`, `mb check`) then finds them as it would any record.
    """

    values = list(args)
    client_file = values[values.index("--client-file") + 1]
    metadata = {
        pair.split("=", 1)[0]: pair.split("=", 1)[1]
        for flag, pair in zip(values, values[1:], strict=False)
        if flag == "--metadata"
    }
    scope = values[values.index("--scope") + 1] if "--scope" in values else "repo"
    installed = json.loads(Path(client_file).read_text(encoding="utf-8"))["installed"]
    target = Path(repo)
    config = connect_mod._read_config(target)
    repo_id = connect_mod._ensure_repo_id(config, target, record=True)
    store = credential_store_mod.SecretStore(None)
    grant_ref = connect_mod._secret_ref(repo_id, PROVIDER_ID, GRANT_SLOT)
    token_ref = connect_mod._secret_ref(repo_id, PROVIDER_ID, TOKEN_SLOT)
    grant = {"client_id": installed["client_id"], "client_secret": installed["client_secret"]}
    grant.update(refresh_token=REFRESH, refresh_token_expires_in=604799)
    store.set(grant_ref, json.dumps(grant, separators=(",", ":"), sort_keys=True))
    store.set(token_ref, ACCESS)
    metadata[METADATA_GRANTS] = "search_console,ga4"
    now = connect_mod._now()
    entry = {
        "provider": PROVIDER_ID,
        "connected": True,
        "scope": scope,
        "account_label": "",
        "connected_at": now,
        "last_checked_at": now,
        "auth": "oauth",
        "secrets": {
            TOKEN_SLOT: {"ref": token_ref, "backend": store.backend},
            GRANT_SLOT: {"ref": grant_ref, "backend": store.backend},
        },
        "metadata": metadata,
    }
    config["providers"][PROVIDER_ID] = entry
    if scope == "user":
        connect_mod._write_user_scope_provider(
            repo_id,
            repo_identity=config.get("repo_identity") or {},
            provider_id=PROVIDER_ID,
            entry=entry,
        )
    connect_mod._write_config(target, config)
    return _Seeded({"ok": True, "ready": True, "provider": PROVIDER_ID, "scope": scope})


def _signin_args(client_file: Path) -> list[str]:
    return [
        "--client-file",
        str(client_file),
        "--metadata",
        "search_console_site=sc-domain:Example.com",
        "--metadata",
        "ga4_property_id=properties/123456789",
    ]


def _config(repo: Path) -> dict[str, Any]:
    path = repo / ".mb" / "connect.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _google_entry(repo: Path) -> dict[str, Any]:
    return dict((_config(repo).get("providers") or {}).get("google") or {})


def _local_secrets() -> dict[str, str]:
    return credential_store_mod._read_local_secrets()


def _stored_grant(repo: Path) -> dict[str, Any]:
    ref = _google_entry(repo)["secrets"]["oauth_grant"]["ref"]
    return dict(json.loads(_local_secrets()[ref]))


def _connect_legacy_token(repo: Path) -> None:
    connect_mod.connect_provider("google", repo=repo, token=LEGACY_TOKEN)


# --- Success -----------------------------------------------------------------


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


# --- Failures that store nothing ---------------------------------------------


# --- Partial grant -----------------------------------------------------------


# --- Write order and partial failures ----------------------------------------


class FailingSet:
    """Record each credential write; fail the ``fail_on``-th one (1-based)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fail_on: int | None) -> None:
        self.refs: list[str] = []
        self.fail_on = fail_on
        real_set = credential_store_mod.SecretStore.set

        def fake_set(store: Any, ref: str, value: str, **kwargs: Any) -> None:
            self.refs.append(ref)
            if self.fail_on is not None and len(self.refs) == self.fail_on:
                raise credential_store_mod.CredentialStoreError("keychain_locked")
            real_set(store, ref, value, **kwargs)

        monkeypatch.setattr(credential_store_mod.SecretStore, "set", fake_set)


# --- Refusals ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("sc-domain:Example.COM", "sc-domain:example.com"),
        ("https://www.example.com/", "https://www.example.com/"),
        ("http://example.com/blog/", "http://example.com/blog/"),
    ],
)
def test_search_console_site_forms(value: str, expected: str) -> None:
    assert gc.normalize_search_console_site(value) == expected


@pytest.mark.parametrize(("value", "expected"), [("123", "123"), ("properties/987", "987")])
def test_ga4_property_forms(value: str, expected: str) -> None:
    assert gc.normalize_ga4_property_id(value) == expected


# --- Legacy connections ------------------------------------------------------


# --- No secret leaves the process --------------------------------------------
