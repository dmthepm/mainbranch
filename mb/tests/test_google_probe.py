"""Tests for `mb connect test google` on a Google sign-in (#1004, PR5).

An OAuth-mode `google` connection is checked with one read-only call per
granted product (Search Console `searchAnalytics.query`, GA4 `runReport`).
A legacy access-token `google` connection and the `ga4` provider keep their
old behaviour. No network: the token endpoint and both APIs are stub senders
behind the existing seams; the loopback-only guard, the local-file credential
store and the synthetic sentinels come from test_google_connect.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import http.server
import json
import socketserver
import threading
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import google_connect as gc
from mb import google_oauth as go
from mb import google_probe as gp
from mb.cli import app
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    ACCESS,
    CLIENT_ID,
    CLIENT_SECRET,
    LEGACY_TOKEN,
    MINTED,
    REFRESH,
    SENTINELS,
    _config,
    _google_entry,
    _local_secrets,
    _oauth,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_mint import DESCRIPTION, MintEndpoint

TODAY = date(2026, 10, 5)
PROBE_DAY = "2026-10-02"
SITE = "sc-domain:example.com"
PROPERTY = "123456789"
SC_URL = (
    "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.com/searchAnalytics/query"
)
GA4_URL = "https://analyticsdata.googleapis.com/v1beta/properties/123456789:runReport"
# Google text that must never be shown or recorded: a row value and an error message.
GOOGLE_TEXT = "SYNTH-GOOGLE-TEXT-0001"
GOOGLE_ROW = "SYNTH-GOOGLE-ROW-0001"
CODE_SENTINEL = "synthsentinelcode0001"
NEVER_SHOWN = (CLIENT_SECRET, REFRESH, MINTED, ACCESS, DESCRIPTION, GOOGLE_TEXT, GOOGLE_ROW)


def _ok_body(product: str) -> dict[str, Any]:
    if product == gp.SEARCH_CONSOLE:
        return {"rows": [{"keys": [GOOGLE_ROW], "clicks": 1}], "responseAggregationType": "x"}
    return {"rows": [{"metricValues": [{"value": GOOGLE_ROW}]}], "rowCount": 1}


def _error_body(status: int, *reasons: str) -> dict[str, Any]:
    return {
        "error": {
            "code": status,
            "message": f"{GOOGLE_TEXT} {DESCRIPTION}",
            "status": "PERMISSION_DENIED" if status == 403 else "OTHER",
            "errors": [{"reason": reason, "message": GOOGLE_TEXT} for reason in reasons],
            "details": [{"reason": reason, "metadata": {"x": GOOGLE_TEXT}} for reason in reasons],
        }
    }


class ApiEndpoint:
    """Stub for the Search Console and GA4 read endpoints.

    ``answers`` maps a product to ``(status, payload)``, ``(status, raw bytes)``
    or an exception to raise; a product not listed answers 200 with rows.
    """

    def __init__(self, **answers: Any) -> None:
        self.answers = answers
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        if url == SC_URL:
            product = gp.SEARCH_CONSOLE
        elif url == GA4_URL:
            product = gp.GA4
        else:
            pytest.fail("unexpected Google URL")
        self.calls.append(
            {
                "product": product,
                "url": url,
                "body": json.loads(body.decode("utf-8")),
                "authorization": headers.get("Authorization"),
                "content_type": headers.get("Content-Type"),
            }
        )
        answer = self.answers.get(product)
        if isinstance(answer, BaseException):
            raise answer
        if answer is None:
            return 200, json.dumps(_ok_body(product)).encode("utf-8")
        status, payload = answer
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return status, raw

    def products(self) -> list[str]:
        return [call["product"] for call in self.calls]


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gp, "today", lambda: TODAY)


def _api(monkeypatch: pytest.MonkeyPatch, **answers: Any) -> ApiEndpoint:
    endpoint = ApiEndpoint(**answers)
    monkeypatch.setattr(gp, "api_sender", endpoint)
    return endpoint


def _mint(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> MintEndpoint:
    gc.forget_minted()
    endpoint = MintEndpoint(**kwargs)
    monkeypatch.setattr(gc, "token_sender", endpoint)
    return endpoint


def _no_google(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> tuple[int, bytes]:
        pytest.fail("Google was called")

    monkeypatch.setattr(gc, "token_sender", refuse)
    monkeypatch.setattr(gp, "api_sender", refuse)


def _sign_in(
    repo: Path,
    client_file: Path,
    google: Any,
    monkeypatch: pytest.MonkeyPatch,
    *extra: str,
    site: bool = True,
    property_id: bool = True,
    **endpoint: Any,
) -> dict[str, Any]:
    google(**endpoint)
    _api(monkeypatch)
    args = ["--client-file", str(client_file)]
    if site:
        args += ["--metadata", f"search_console_site={SITE}"]
    if property_id:
        args += ["--metadata", f"ga4_property_id=properties/{PROPERTY}"]
    result = _oauth(repo, *args, *extra, "--json")
    # A sign-in that granted only one product exits 1 by design (PR3).
    assert result.exit_code == (0 if "scope" not in endpoint else 1), result.output
    return dict(json.loads(result.stdout))


def _test(repo: Path, *extra: str) -> Any:
    return runner.invoke(app, ["connect", "test", "google", "--repo", str(repo), *extra])


def _test_json(repo: Path) -> tuple[int, dict[str, Any]]:
    result = _test(repo, "--json")
    return result.exit_code, json.loads(result.stdout)


def _status(repo: Path) -> tuple[int, dict[str, Any]]:
    result = runner.invoke(app, ["connect", "status", "google", "--repo", str(repo), "--json"])
    return result.exit_code, json.loads(result.stdout)


def _yaml(repo: Path) -> str:
    return (repo / ".mb" / "connect.yaml").read_text(encoding="utf-8")


def _assert_never_shown(text: str) -> None:
    for sentinel in (*NEVER_SHOWN, *SENTINELS):
        assert sentinel not in text


# --- Passing -----------------------------------------------------------------


def test_url_prefix_site_is_percent_encoded() -> None:
    url, _body = gp.search_console_request("https://www.example.com/blog/", PROBE_DAY)
    assert url == (
        "https://www.googleapis.com/webmasters/v3/sites/"
        "https%3A%2F%2Fwww.example.com%2Fblog%2F/searchAnalytics/query"
    )


# --- Partial: missing metadata, not granted -----------------------------------


# --- Refusals by Google -------------------------------------------------------

REFUSALS = {
    "sc_403": ("search_console", 403, (), "search_console_no_access", "Users and permissions"),
    "sc_404": ("search_console", 404, (), "search_console_no_access", "Users and permissions"),
    "sc_disabled": (
        "search_console",
        403,
        ("SERVICE_DISABLED",),
        "search_console_api_disabled",
        "Google Search Console API",
    ),
    "sc_401": ("search_console", 401, (), "search_console_auth_rejected", "--oauth --reauth"),
    "sc_400": ("search_console", 400, (), "search_console_request_rejected", "mb connect status"),
    "ga4_403": ("ga4", 403, ("forbidden",), "ga4_no_access", "Property access management"),
    "ga4_404": ("ga4", 404, (), "ga4_no_access", "Viewer"),
    "ga4_disabled": (
        "ga4",
        403,
        ("accessNotConfigured",),
        "ga4_api_disabled",
        "Google Analytics Data API",
    ),
    "ga4_401": ("ga4", 401, (), "ga4_auth_rejected", "--oauth --reauth"),
}


# --- The token -----------------------------------------------------------------


TOKEN_REFUSALS = {
    "invalid_client": "oauth_client_rejected",
    "unauthorized_client": "oauth_client_unauthorized",
    "invalid_scope": "oauth_scope_rejected",
}


# --- Transient: state unchanged --------------------------------------------------

TRANSIENT = {
    "sc_network": ("search_console", OSError("down"), "search_console_unreachable"),
    "sc_500": ("search_console", (500, _error_body(500)), "search_console_server_error"),
    "sc_503": (
        "search_console",
        (503, b"<html>" + GOOGLE_TEXT.encode()),
        "search_console_server_error",
    ),
    "sc_429": ("search_console", (429, _error_body(429)), "search_console_quota_exhausted"),
    "sc_403_quota": (
        "search_console",
        (403, _error_body(403, "rateLimitExceeded")),
        "search_console_quota_exhausted",
    ),
    "sc_malformed": (
        "search_console",
        (200, b"not json " + GOOGLE_TEXT.encode()),
        "search_console_response_malformed",
    ),
    "ga4_network": ("ga4", TimeoutError("slow"), "ga4_unreachable"),
    "ga4_500": ("ga4", (500, _error_body(500)), "ga4_server_error"),
    "ga4_deep_json": ("ga4", (500, b"[" * 200000 + b"]" * 200000), "ga4_server_error"),
    "ga4_quota": ("ga4", (429, _error_body(429, "RESOURCE_EXHAUSTED")), "ga4_quota_exhausted"),
}


# --- User scope -------------------------------------------------------------------


# --- The conditional probe ----------------------------------------------------------


# --- No secret or Google text leaves the process -------------------------------------


def test_nothing_secret_or_from_google_leaks(
    repo: Path,
    client_file: Path,
    google: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    outputs: list[str] = []
    google()
    _api(monkeypatch)
    signed = _oauth(
        repo,
        "--client-file",
        str(client_file),
        "--metadata",
        f"search_console_site={SITE}",
        "--metadata",
        f"ga4_property_id={PROPERTY}",
    )
    outputs.append(signed.output)
    answers: list[dict[str, Any]] = [
        {},
        {
            "search_console": (403, _error_body(403)),
            "ga4": (403, _error_body(403, "SERVICE_DISABLED")),
        },
        {"search_console": (500, _error_body(500)), "ga4": (200, b"x" + GOOGLE_TEXT.encode())},
        {"ga4": (400, _error_body(400, "badRequest"))},
    ]
    for answer in answers:
        for args in (["--json"], []):
            _mint(monkeypatch)
            _api(monkeypatch, **answer)
            result = _test(repo, *args)
            outputs += [result.stdout, result.stderr]
    _mint(
        monkeypatch,
        status=400,
        payload={"error": "invalid_grant", "error_description": DESCRIPTION},
    )
    _api(monkeypatch)
    outputs.append(_test(repo, "--json").output)
    _mint(monkeypatch)
    _api(monkeypatch)
    direct = connect_mod.test_provider("google", repo)
    outputs += [repr(direct), json.dumps(direct)]
    outputs.append(json.dumps(connect_mod.status_provider("google", repo)))
    for path in repo.rglob("*"):
        if path.is_file():
            outputs.append(path.read_text(encoding="utf-8", errors="replace"))
    for path in (tmp_path / "home").rglob("*.yaml"):
        outputs.append(path.read_text(encoding="utf-8", errors="replace"))
    for text in outputs:
        _assert_never_shown(text)
    # The minted token and the grant stay in memory and the store only.
    assert MINTED not in json.dumps(_local_secrets())


# --- Fix round 1: transient token answers, redirects, exact matching ------------

# Token-endpoint answers that say nothing about the client or the grant:
# (status, raw body, rule). None of them is recorded or names a new sign-in.
TRANSIENT_TOKEN = {
    "429_empty": (429, b"", "token_request_failed"),
    "429_with_code": (429, b'{"error": "invalid_grant"}', "token_request_failed"),
    "408_empty": (408, b"", "token_request_failed"),
    "400_empty": (400, b"", "token_request_failed"),
    "401_no_code": (401, b'{"message": "x"}', "token_request_failed"),
    "invalid_request": (400, b'{"error": "invalid_request"}', "token_request_rejected"),
    "unknown_code": (400, json.dumps({"error": CODE_SENTINEL}).encode(), "token_request_rejected"),
    "redirect": (302, b"", "token_unexpected_redirect"),
}


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Loopback server: the first path redirects, anything else is recorded."""

    received: list[dict[str, Any]] = []
    status = 302
    target = ""

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path == "/start":
            self.send_response(self.status)
            self.send_header("Location", self.target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        type(self).received.append(
            {"path": self.path, "authorization": self.headers.get("Authorization"), "body": body}
        )
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = _answer

    def log_message(self, *args: Any) -> None:
        return None


@pytest.mark.parametrize("status_code", [301, 302, 303, 307, 308])
def test_the_sender_never_follows_a_redirect(status_code: int) -> None:
    received: list[dict[str, Any]] = []

    class Handler(_Recorder):
        pass

    Handler.received = received
    Handler.status = status_code
    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    Handler.target = f"http://127.0.0.1:{port}/second"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _raw = go._urllib_sender(
            f"http://127.0.0.1:{port}/start",
            b"refresh_token=" + REFRESH.encode(),
            {"Authorization": f"Bearer {MINTED}", "Content-Type": "application/json"},
            5.0,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert status == status_code
    # Nothing reached the second URL: no bearer token, no form body.
    assert received == []


@pytest.mark.parametrize(
    "site",
    [
        "sc-domain:example.com\n.org",
        "sc-domain:exam\nple.com",
        "sc-domain:example.com\x00",
        "https://www.example.com/a\nb/",
        "https://www.example.com/a b/",
    ],
)
def test_a_site_with_a_newline_or_control_character_is_refused(site: str) -> None:
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        gc.normalize_search_console_site(site)
    assert caught.value.rule == "search_console_site_format"


@pytest.mark.parametrize("value", ["123\n456", "１２３", "123\x00"])
def test_a_property_id_that_is_not_only_ascii_digits_is_refused(value: str) -> None:
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        gc.normalize_ga4_property_id(value)
    assert caught.value.rule == "ga4_property_id_format"


def test_a_site_with_a_newline_is_refused() -> None:
    with pytest.raises(connect_mod.ConnectRefusal) as caught:
        gc.normalize_search_console_site("sc-domain:example.com\n.org")
    assert caught.value.rule == "search_console_site_format"
