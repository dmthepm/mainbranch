"""Tests for `mb google sc inspect` (#1004, PR7).

One URL of the recorded Search Console site, index status only. No network:
the token endpoint and the URL Inspection API are stub senders behind the
existing seams, as in test_google_reads.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811, E501

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from mb import google_reads as gr
from mb.cli import app
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    MINTED,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_probe import GOOGLE_TEXT
from tests.test_google_reads import (
    UNDOCUMENTED,
    ReadsEndpoint,
    _error,
    _json,
    _run,
)

INSPECT_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
PAGE = "https://www.example.com/shoes/"
INSPECT_ARGS = ["google", "sc", "inspect", "--url", PAGE]
LINK = "https://search.google.com/search-console/inspect?resource_id=sc-domain:example.com&id=abc"


def _inspection(**index: Any) -> dict[str, Any]:
    """A full documented answer, plus an undocumented field at every level."""

    return {
        "inspectionResult": {
            "inspectionResultLink": LINK,
            "indexStatusResult": {
                "verdict": "PASS",
                "coverageState": "Submitted and indexed",
                "robotsTxtState": "ALLOWED",
                "indexingState": "INDEXING_ALLOWED",
                "lastCrawlTime": "2026-09-20T10:00:00Z",
                "pageFetchState": "SUCCESSFUL",
                "googleCanonical": PAGE,
                "userCanonical": PAGE,
                "crawledAs": "MOBILE",
                "sitemap": ["https://www.example.com/sitemap.xml"],
                "referringUrls": ["https://www.example.com/", "https://www.example.com/sale/"],
                "undocumented": UNDOCUMENTED,
                **index,
            },
            "ampResult": {
                "verdict": "PASS",
                "ampUrl": "https://www.example.com/shoes/amp/",
                "robotsTxtState": "ALLOWED",
                "indexingState": "AMP_INDEXING_ALLOWED",
                "ampIndexStatusVerdict": "PASS",
                "lastCrawlTime": "2026-09-19T10:00:00Z",
                "pageFetchState": "SUCCESSFUL",
                "issues": [{"issueMessage": "m", "severity": "WARNING", "x": UNDOCUMENTED}],
                "undocumented": UNDOCUMENTED,
            },
            "mobileUsabilityResult": {
                "verdict": "PASS",
                "issues": [
                    {"issueType": "CONFIGURE_VIEWPORT", "severity": "ERROR", "message": "v"}
                ],
            },
            "richResultsResult": {
                "verdict": "PASS",
                "detectedItems": [
                    {
                        "richResultType": "Product snippets",
                        "items": [
                            {
                                "name": "Shoe",
                                "issues": [{"issueMessage": "i", "severity": "WARNING"}],
                                "undocumented": UNDOCUMENTED,
                            }
                        ],
                        "undocumented": UNDOCUMENTED,
                    }
                ],
            },
            "undocumented": UNDOCUMENTED,
        },
        "undocumented": UNDOCUMENTED,
    }


def _inspect_api(monkeypatch: pytest.MonkeyPatch, answer: Any = None) -> ReadsEndpoint:
    endpoint = ReadsEndpoint({INSPECT_URL: answer if answer is not None else (200, _inspection())})
    monkeypatch.setattr(gr, "api_sender", endpoint)
    return endpoint


def _record_site(repo: Path, site: str) -> None:
    edit = runner.invoke(
        app, ["connect", "google", "--repo", str(repo), "--metadata", f"search_console_site={site}"]
    )
    assert edit.exit_code == 0, edit.output


# --- The request and the result --------------------------------------------------------


# --- Refusals (exit 2, nothing called) ----------------------------------------------------

URL_FORMAT = [
    "",
    "www.example.com/shoes/",
    "ftp://www.example.com/shoes/",
    "file:///etc/passwd",
    "https://user@www.example.com/shoes/",
    "https://user:pass@www.example.com/shoes/",
    "https://www.example.com/shoes/#reviews",
    "https://www.example.com/shoes/#",
    "https://www.example.com/sh oes/",
    " https://www.example.com/shoes/",
    "https://www.example.com/shoes/\n",
    "https://www.example.com/\tshoes/",
    "https://www.example.com/\x1b[31m",
    "https://www.example.com/\x7f",
    "https://www.example.com/‮shoes",
    "https://www.example.com/ ",
    "https://www.example.com\\@evil.example/",
    "https://www.example.com:99999/",
    "https://www.example.com:x/",
    "https://localhost/",
    "https:///shoes/",
    "https://www.example.com/" + "x" * 2048,
]


DOMAIN_OUTSIDE = [
    "https://evil.example/shoes/",
    "https://notexample.com/",
    "https://example.com.evil.example/",
    "https://wwwexample.com/",
    "https://example.co/",
    "https://127.0.0.1/",
]
DOMAIN_INSIDE = [
    "https://example.com/",
    "http://example.com/",
    "https://www.example.com/shoes/",
    "https://shop.eu.example.com/a?b=c",
    "HTTPS://WWW.EXAMPLE.COM/Shoes/",
    "https://www.example.com:8443/",
]


PREFIX_SITE = "https://www.example.com/blog/"
PREFIX_CASES = [
    ("https://www.example.com/blog/", True),
    ("https://www.example.com/blog/post-1", True),
    ("https://WWW.Example.COM/blog/post-1?x=1", True),
    ("HTTPS://www.example.com/blog/x", True),
    ("https://www.example.com:443/blog/x", True),
    ("https://www.example.com/blog", False),
    ("https://www.example.com/Blog/x", False),
    ("https://www.example.com/blogger/x", False),
    ("https://www.example.com/", False),
    ("http://www.example.com/blog/x", False),
    ("https://www.example.com:8443/blog/x", False),
    ("https://example.com/blog/x", False),
    ("https://shop.www.example.com/blog/x", False),
    ("https://www.example.com.evil.example/blog/x", False),
]


def test_url_is_required(repo: Path) -> None:
    result = _run(repo, ["google", "sc", "inspect"])
    assert result.exit_code == 2


# --- Credential failures (exit 1) -----------------------------------------------------------


def test_no_sign_in_is_not_connected(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = _inspect_api(monkeypatch)

    code, payload, _ = _json(repo, INSPECT_ARGS)

    assert code == 1 and payload["rule"] == "not_connected"
    assert api.calls == []


# --- Provider failures (exit 1) -------------------------------------------------------------

INSPECT_FAILURES = [
    ((401, _error(401, canonical="UNAUTHENTICATED")), "search_console_auth_rejected", "", 1),
    ((403, _error(403, canonical="PERMISSION_DENIED")), "search_console_no_access", "", 1),
    ((403, _error(403, "SERVICE_DISABLED", canonical="PERMISSION_DENIED")), "search_console_api_disabled", "", 1),
    ((404, _error(404)), "search_console_no_access", "", 1),
    ((400, _error(400, canonical="INVALID_ARGUMENT")), "search_console_request_rejected", "", 1),
    ((429, _error(429, canonical="RESOURCE_EXHAUSTED")), "quota_exhausted", "RESOURCE_EXHAUSTED", 1),
    ((403, _error(403, "quotaExceeded")), "quota_exhausted", "quotaExceeded", 1),
    ((301, b""), "search_console_unexpected_redirect", "", 1),
    ((302, _error(302)), "search_console_unexpected_redirect", "", 1),
    ((500, _error(500, canonical="INTERNAL")), "search_console_server_error", "", 1),
    ((503, _error(503, canonical="UNAVAILABLE")), "search_console_server_error", "", 1),
    ((200, b"not json " + GOOGLE_TEXT.encode()), "search_console_response_malformed", "", 1),
    ((200, b"[]"), "search_console_response_malformed", "", 1),
    (OSError(f"refused {GOOGLE_TEXT} {MINTED}"), "search_console_unreachable", "", 2),
    (TimeoutError(GOOGLE_TEXT), "search_console_unreachable", "", 2),
]  # fmt: skip


# --- Leaks, terminal safety and help -----------------------------------------------------------


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_help() -> None:
    result = runner.invoke(app, ["google", "sc", "inspect", "--help"])
    assert result.exit_code == 0
    # CI renders Rich help with colour codes inside option names; compare plain text.
    text = " ".join(_ANSI.sub("", result.stdout).split())
    for words in ("--url", "--json", "--repo", "2,000", "600", "no live test"):
        assert words in text
    assert "--site " not in text and "--property" not in text
    group = _ANSI.sub("", runner.invoke(app, ["google", "sc", "--help"]).stdout)
    assert "inspect" in group
