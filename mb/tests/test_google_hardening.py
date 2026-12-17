"""Hardening follow-ups for the Google sign-in and reads (#1004).

Unsetting a recorded id, a tracked `.mb/connect.yaml`, per-product status
lines, `--timeout`/`--scope`/backend refusals, sign-in token-endpoint
wording, sentinel leaks on the sign-in paths, the crash label, the inspect
link, a non-object inspect result, IDN hosts, GA4 names with a newline and
the one no-redirect opener. No network: the token endpoint and the APIs are
stub senders behind the existing seams, as in test_google_probe.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import json
import re
import subprocess
import threading
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import google_connect as gc
from mb import google_oauth as go
from mb import google_reads as gr
from mb import http_safe
from mb.cli import app
from tests.connect_binding import rebind_folder
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    ACCESS,
    BOTH_SCOPES,
    REFRESH,
    Browser,
    TokenEndpoint,
    _google_entry,
    _local_secrets,
    _loopback_get,
    _oauth,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_probe import (  # noqa: F401 (fixtures are used by name)
    CODE_SENTINEL,
    PROPERTY,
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

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
INSPECT_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
PAGE = "https://www.example.com/shoes/"
INSPECT_ARGS = ["google", "sc", "inspect", "--url", PAGE]


def _plain(text: str) -> str:
    return ANSI_RE.sub("", text)


def _edit(repo: Path, *pairs: str) -> Any:
    args = ["connect", "google", "--repo", str(repo)]
    for pair in pairs:
        args += ["--metadata", pair]
    return runner.invoke(app, args)


def _metadata(repo: Path) -> dict[str, Any]:
    return dict(_google_entry(repo).get("metadata") or {})


# --- 1. Removing a recorded site or property id ------------------------------------------


# --- 2. A tracked .mb/connect.yaml ---------------------------------------------------------


def _track_config(repo: Path) -> None:
    for args in (["init", "-q"], ["add", "-f", ".mb/connect.yaml"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    # `git init` changes the folder's identity, so the owner rebinds it.
    rebind_folder(repo)


def _git_status(repo: Path) -> str:
    """Unstaged changes to the tracked file: empty when nothing touched it."""

    return subprocess.run(
        ["git", "diff", "--name-only", "--", ".mb/connect.yaml"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_a_read_never_writes_reauth_required_into_a_tracked_config(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sign_in(repo, client_file, google, monkeypatch)
    _track_config(repo)
    before = _yaml(repo)
    _mint(monkeypatch, status=400, payload={"error": "invalid_grant"})

    token = connect_mod.read_token("google", repo)

    assert token["ok"] is False
    # The read itself still says what is wrong and how to fix it.
    assert token["state"] == "reauth_required"
    assert "reauth_required" in json.dumps(token)
    assert _yaml(repo) == before
    assert _git_status(repo) == ""


def test_a_check_is_not_recorded_into_a_tracked_config(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sign_in(repo, client_file, google, monkeypatch)
    _track_config(repo)
    before = _yaml(repo)
    _mint(monkeypatch)
    _api(monkeypatch, ga4=(403, {"error": {"code": 403, "status": "PERMISSION_DENIED"}}))

    result = connect_mod.test_provider("google", repo)

    assert result["needs_action"] is True
    assert result["products"]["ga4"]["rule"] == "ga4_no_access"
    assert result["recorded"] is False
    assert result["not_recorded_reason"] == "connect_yaml_tracked"
    assert _yaml(repo) == before
    assert _git_status(repo) == ""


def test_an_untracked_config_still_records_the_check(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sign_in(repo, client_file, google, monkeypatch)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    rebind_folder(repo)
    _mint(monkeypatch, status=400, payload={"error": "invalid_grant"})

    result = connect_mod.test_provider("google", repo)

    assert result["recorded"] is True
    assert result["not_recorded_reason"] == ""
    assert connect_mod.status_provider("google", repo)["state"] == "reauth_required"


# --- 3. Per-product lines in human status ------------------------------------------------


# --- 4 and 5. Options that would be ignored ----------------------------------------------


# --- 6 and 7. The sign-in's token exchange: wording and sentinels ------------------------


class RefusingExchange(TokenEndpoint):
    """The token endpoint refusing the sign-in's code exchange with ``error``."""

    def __init__(self, browser: Browser, error: str, status: int = 400) -> None:
        super().__init__(browser)
        self.error = error
        self.refuse_status = status

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        self.calls.append(urllib.parse.parse_qs(body.decode("ascii")))
        payload = {"error": self.error, "error_description": REFRESH + " " + CODE_SENTINEL}
        return self.refuse_status, json.dumps(payload).encode("utf-8")


def _refusing(monkeypatch: pytest.MonkeyPatch, error: str, status: int = 400) -> RefusingExchange:
    browser = Browser("ok")
    endpoint = RefusingExchange(browser, error, status)
    monkeypatch.setattr(gc, "token_sender", endpoint)
    return endpoint


EXCHANGE_REFUSALS = {
    "invalid_client": ("oauth_client_rejected", "refused the OAuth client (invalid_client)"),
    "unauthorized_client": ("oauth_client_unauthorized", "Desktop app client"),
    "invalid_scope": ("oauth_scope_rejected", "read-only Search Console and Analytics scopes"),
    "invalid_grant": ("authorization_code_rejected", "refused the authorization code"),
    "invalid_request": ("token_request_failed", "token endpoint refused the request"),
}


def test_refresh_rules_are_unchanged() -> None:
    def sender(
        url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        return 401, b'{"error": "invalid_client"}'

    with pytest.raises(go.GoogleOAuthError) as caught:
        go.refresh_access_token(
            client_id="c", client_secret=None, refresh_token=REFRESH, sender=sender
        )
    assert caught.value.rule == "token_request_failed"
    assert caught.value.upstream["error_code"] == "invalid_client"


class ErrorBrowser(Browser):
    """Google redirecting back with an OAuth ``error`` instead of a code."""

    def __call__(self, url: str) -> bool:
        self.urls.append(url)
        params = self.params()
        path = "/?" + urllib.parse.urlencode({"state": params["state"], "error": CODE_SENTINEL})

        def run() -> None:
            self.statuses.append(_loopback_get(params["redirect_uri"], path))

        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        return True


# --- 9. The crash label ------------------------------------------------------------------


# --- 10-12. Inspect and names --------------------------------------------------------------


@pytest.mark.parametrize(
    "link",
    [
        "https://search.google.com/ sign in again at https://evil.example/login",
        "https://search.google.com/x\tthen",
        "https://search.google.com/x https://evil.example/",
        "https://search.google.com/x‮cod.exe",
        "https://search.google.com/x y",
    ],
)
def test_an_inspection_link_is_one_plain_token(link: str) -> None:
    assert gr._inspection_link(link) is None
    assert (
        gr._inspection_link("https://search.google.com/search-console/inspect?id=abc") is not None
    )


@pytest.mark.parametrize(
    "url",
    ["https://www.bücher.example/page", "https://www.example.com./page"],
)
def test_idn_and_trailing_dot_hosts_name_the_punycode_form(url: str) -> None:
    with pytest.raises(gr.ReadRefusal) as caught:
        gr._inspection_parts(url)
    assert caught.value.rule == "url_format"
    assert "punycode (xn--)" in str(caught.value)


def test_a_punycode_host_passes_the_format_check() -> None:
    assert gr._inspection_parts("https://www.xn--bcher-kva.example/page").hostname == (
        "www.xn--bcher-kva.example"
    )


@pytest.mark.parametrize("name", ["customEvent:p[e]\n", "activeUsers\n", "\tsessions", "date\r"])
def test_ga4_names_with_a_newline_or_tab_are_refused(name: str) -> None:
    with pytest.raises(gr.ReadRefusal) as caught:
        gr.ga4_names([name], "--metrics")
    assert caught.value.rule == "name_format"


def test_ga4_names_still_trim_surrounding_spaces() -> None:
    assert gr.ga4_names([" activeUsers , sessions "], "--metrics") == ["activeUsers", "sessions"]
    assert gr.sc_dimensions(["query, page"]) == ["query", "page"]
    with pytest.raises(gr.ReadRefusal):
        gr.sc_dimensions(["query\n"])


# --- 13. One no-redirect opener --------------------------------------------------------------


def test_google_calls_use_the_shared_no_redirect_opener(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not hasattr(go, "_OPENER") and not hasattr(go, "_NoRedirect")
    seen: list[str] = []

    class Answer:
        status = 200

        def __enter__(self) -> Answer:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def read(self, size: int) -> bytes:
            return b"{}"

    def opener(request: Any, timeout: float) -> Answer:
        seen.append(request.full_url)
        return Answer()

    monkeypatch.setattr(http_safe, "open_no_redirect", opener)

    assert go._urllib_sender("https://oauth2.googleapis.com/token", b"", {}, 1.0) == (200, b"{}")
    assert seen == ["https://oauth2.googleapis.com/token"]
