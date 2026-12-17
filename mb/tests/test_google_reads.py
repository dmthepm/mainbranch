"""Tests for the typed Google reads (#1004, PR6).

`mb google sc query`, `mb google sc sitemaps list` and `mb google ga4 report`
read a Google sign-in's recorded site and property with a token minted in
process. No network: the token endpoint and both APIs are stub senders behind
the existing seams; the loopback-only guard, the local-file credential store
and the synthetic sentinels come from test_google_connect.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811, E501

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mb import google_reads as gr
from mb.cli import app
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    ACCESS,
    CLIENT_SECRET,
    LEGACY_TOKEN,
    MINTED,
    REFRESH,
    SENTINELS,
    _connect_legacy_token,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_mint import DESCRIPTION
from tests.test_google_probe import GOOGLE_TEXT, _mint, _sign_in

SITE = "sc-domain:example.com"
PROPERTY = "123456789"
SC_QUERY_URL = (
    "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.com/searchAnalytics/query"
)
SC_SITEMAPS_URL = "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.com/sitemaps"
GA4_URL = "https://analyticsdata.googleapis.com/v1beta/properties/123456789:runReport"
# Never in any output: secrets, and Google's own error text.
NEVER_SHOWN = (CLIENT_SECRET, REFRESH, MINTED, ACCESS, DESCRIPTION, GOOGLE_TEXT, LEGACY_TOKEN)
UNDOCUMENTED = "SYNTH-UNDOCUMENTED-0001"

SC_ARGS = ["google", "sc", "query", "--start", "2026-09-01", "--end", "2026-09-30"]
SITEMAPS_ARGS = ["google", "sc", "sitemaps", "list"]
GA4_ARGS = [
    "google",
    "ga4",
    "report",
    "--metrics",
    "activeUsers,sessions",
    "--dimensions",
    "date",
    "--start",
    "2026-09-01",
    "--end",
    "2026-09-30",
]


def _sc_rows(count: int, *, prefix: str = "q") -> dict[str, Any]:
    return {
        "rows": [
            {
                "keys": [f"{prefix}{index}"],
                "clicks": 10.0 - index,
                "impressions": 100.0,
                "ctr": 0.1,
                "position": 3.25,
            }
            for index in range(count)
        ],
        "responseAggregationType": "byProperty",
    }


def _ga4_rows(count: int, *, total: int | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "dimensionHeaders": [{"name": "date"}],
        "metricHeaders": [{"name": "activeUsers"}, {"name": "sessions"}],
        "rows": [
            {
                "dimensionValues": [{"value": f"202609{index + 1:02d}"}],
                "metricValues": [{"value": str(5 + index)}, {"value": str(7 + index)}],
            }
            for index in range(count)
        ],
        "kind": "analyticsData#runReport",
        "propertyQuota": {
            "tokensPerDay": {"consumed": 4, "remaining": 199990},
            "tokensPerHour": {"consumed": 4, "remaining": 39990},
            "concurrentRequests": {"consumed": 0, "remaining": 10},
            "undocumentedQuota": {"consumed": 1, "remaining": UNDOCUMENTED},
        },
    }
    if total is not None:
        body["rowCount"] = total
    return body


def _error(status: int, *reasons: str, canonical: str = "OTHER") -> dict[str, Any]:
    return {
        "error": {
            "code": status,
            "message": f"{GOOGLE_TEXT} {DESCRIPTION}",
            "status": canonical,
            "errors": [{"reason": reason, "message": GOOGLE_TEXT} for reason in reasons],
            "details": [{"reason": reason, "metadata": {"x": GOOGLE_TEXT}} for reason in reasons],
        }
    }


class ReadsEndpoint:
    """Stub for the read endpoints, keyed by URL.

    Each answer is ``(status, payload)``, ``(status, raw bytes)``, an exception
    to raise, or a list of those consumed in order.
    """

    def __init__(self, answers: dict[str, Any] | None = None) -> None:
        self.answers = dict(answers or {})
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> tuple[int, bytes]:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "body": json.loads(body.decode("utf-8")) if body is not None else None,
                "authorization": headers.get("Authorization"),
                "content_type": headers.get("Content-Type"),
            }
        )
        base = url.split("?", 1)[0]
        answer = self.answers.get(url, self.answers.get(base))
        if isinstance(answer, list):
            answer = answer.pop(0)
        if answer is None:
            if base == SC_QUERY_URL:
                answer = (200, _sc_rows(3))
            elif base == SC_SITEMAPS_URL:
                answer = (200, {"sitemap": []})
            elif base == GA4_URL:
                answer = (200, _ga4_rows(2, total=2))
            else:
                pytest.fail("unexpected Google URL")
        if isinstance(answer, BaseException):
            raise answer
        status, payload = answer
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return status, raw


def _reads(monkeypatch: pytest.MonkeyPatch, **answers: Any) -> ReadsEndpoint:
    endpoint = ReadsEndpoint(
        {
            {"sc": SC_QUERY_URL, "sitemaps": SC_SITEMAPS_URL, "ga4": GA4_URL}[key]: value
            for key, value in answers.items()
        }
    )
    monkeypatch.setattr(gr, "api_sender", endpoint)
    return endpoint


def _signed_in(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch, **kwargs: Any
) -> Any:
    """Sign in (stubbed), then stub the refresh grant. Returns the mint stub."""

    _sign_in(repo, client_file, google, monkeypatch, **kwargs)
    return _mint(monkeypatch)


def _run(repo: Path, args: list[str], *extra: str) -> Any:
    return runner.invoke(app, [*args, "--repo", str(repo), *extra])


def _json(repo: Path, args: list[str], *extra: str) -> tuple[int, dict[str, Any], str]:
    result = _run(repo, args, *extra, "--json")
    return result.exit_code, json.loads(result.stdout), result.stderr


def _assert_never_shown(text: str) -> None:
    for sentinel in (*NEVER_SHOWN, *SENTINELS):
        assert sentinel not in text


# --- Search Console: query ---------------------------------------------------------


# --- Search Console: sitemaps --------------------------------------------------------


# --- GA4: report ---------------------------------------------------------------------


CUSTOM_GA4_ARGS = GA4_ARGS[:3] + [
    "--metrics",
    "sessions,keyEvents:purchase",
    "--dimensions",
    "date,customEvent:foo",
    "--start",
    "2026-09-01",
    "--end",
    "2026-09-30",
]


# A base metric next to a parameterised one named "desc" or "asc" (a key event
# can be called that), and the pre-October-2020 custom definition form.
AMBIGUOUS_GA4_ARGS = GA4_ARGS[:3] + [
    "--metrics",
    "keyEvents,keyEvents:desc,keyEvents:asc",
    "--start",
    "2026-09-01",
    "--end",
    "2026-09-30",
]
LEGACY_GA4_ARGS = GA4_ARGS[:3] + [
    "--metrics",
    "sessions,customEvent:levels_unlocked[tutorial_start]",
    "--dimensions",
    "customEvent:achievement_id[level_up]",
    "--start",
    "2026-09-01",
    "--end",
    "2026-09-30",
]


def test_order_by_ambiguous_says_how_to_write_it() -> None:
    with pytest.raises(gr.ReadRefusal) as caught:
        gr.ga4_order_by("keyEvents:desc", ["keyEvents", "keyEvents:desc"], [])
    assert caught.value.rule == "order_by_ambiguous"
    assert "keyEvents:desc:asc" in str(caught.value) and "keyEvents:desc:desc" in str(caught.value)


# --- Refusals (exit 2, nothing called) -------------------------------------------------


REFUSALS = [
    (SC_ARGS[:3] + ["--start", "2026-9-01", "--end", "2026-09-30"], "bad_date"),
    (SC_ARGS[:3] + ["--start", "2026-02-30", "--end", "2026-03-01"], "bad_date"),
    (SC_ARGS[:3] + ["--start", "2026-09-30", "--end", "2026-09-01"], "bad_date"),
    (SC_ARGS[:3] + ["--start", "2026-09-01\n", "--end", "2026-09-30"], "bad_date"),
    (GA4_ARGS[:3] + ["--metrics", "ses\nsions", "--start", "2026-09-01", "--end", "2026-09-30"], "name_format"),
    (GA4_ARGS + ["--order-by", "sessions\n"], "name_format"),
    (SC_ARGS + ["--row-limit", "0"], "row_limit_range"),
    (SC_ARGS + ["--row-limit", "25001"], "row_limit_range"),
    (SC_ARGS + ["--start-row", "-1"], "row_limit_range"),
    (SC_ARGS + ["--dimensions", "query,hour"], "unknown_dimension"),
    (SC_ARGS + ["--dimensions", "query,query"], "unknown_dimension"),
    (SC_ARGS + ["--filter", "query:contains"], "filter_format"),
    (SC_ARGS + ["--filter", "date:equals:2026-09-01"], "filter_format"),
    (SC_ARGS + ["--filter", "query:like:shoes"], "filter_format"),
    (SC_ARGS + ["--filter", "query:equals:" + "x" * 4097], "filter_format"),
    (SC_ARGS + ["--type", "shopping"], "unknown_type"),
    (SITEMAPS_ARGS + ["--sitemap-index", "ftp://www.example.com/index.xml"], "sitemap_index_format"),
    (SITEMAPS_ARGS + ["--sitemap-index", "https://u:p@www.example.com/i.xml"], "sitemap_index_format"),
    (GA4_ARGS[:3] + ["--metrics", "active users", "--start", "2026-09-01", "--end", "2026-09-30"], "name_format"),
    (GA4_ARGS + ["--dimensions", "1date"], "name_format"),
    (GA4_ARGS + ["--order-by", "sessions:sideways"], "name_format"),
    (GA4_ARGS + ["--order-by", "country"], "order_by_unknown"),
    (CUSTOM_GA4_ARGS + ["--order-by", "customEvent:foo:sideways"], "name_format"),
    (CUSTOM_GA4_ARGS + ["--order-by", "customEvent:bar"], "order_by_unknown"),
    (AMBIGUOUS_GA4_ARGS + ["--order-by", "keyEvents:desc"], "order_by_ambiguous"),
    (AMBIGUOUS_GA4_ARGS + ["--order-by", "keyEvents:asc"], "order_by_ambiguous"),
    (GA4_ARGS + ["--dimensions", "customEvent:level[level_up"], "name_format"),
    (GA4_ARGS + ["--dimensions", "customEvent:level[]"], "name_format"),
    (GA4_ARGS + ["--dimensions", "customEvent:level[a]b"], "name_format"),
    (GA4_ARGS + ["--dimensions", "customEvent:level[a-b]"], "name_format"),
    (GA4_ARGS + ["--dimensions", "customEvent:level[a\n]"], "name_format"),
    (LEGACY_GA4_ARGS + ["--order-by", "customEvent:level[level_up]:sideways"], "name_format"),
    (GA4_ARGS + ["--limit", "0"], "limit_range"),
    (GA4_ARGS + ["--limit", "250001"], "limit_range"),
    (GA4_ARGS + ["--offset", "-5"], "limit_range"),
    (GA4_ARGS[:5] + ["--start", "today", "--end", "2026-09-30"], "bad_date"),
]  # fmt: skip


# --- Credential failures (exit 1) -------------------------------------------------------


def test_legacy_access_token_connection_is_not_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect_legacy_token(repo)
    api = _reads(monkeypatch)

    for args in (SC_ARGS, SITEMAPS_ARGS, GA4_ARGS):
        result = _run(repo, args, "--json")
        assert result.exit_code == 1
        assert json.loads(result.stdout)["rule"] == "not_connected"
        _assert_never_shown(result.output)
    assert api.calls == []


# --- Provider failures (exit 1) ----------------------------------------------------------

PROVIDER_FAILURES = [
    ((401, _error(401, canonical="UNAUTHENTICATED")), "auth_rejected", "", 1),
    ((403, _error(403, canonical="PERMISSION_DENIED")), "no_access", "", 1),
    ((403, _error(403, "SERVICE_DISABLED", canonical="PERMISSION_DENIED")), "api_disabled", "", 1),
    ((403, _error(403, "accessNotConfigured")), "api_disabled", "", 1),
    ((404, _error(404)), "no_access", "", 1),
    ((400, _error(400, "invalidParameter", canonical="INVALID_ARGUMENT")), "request_rejected", "", 1),
    ((429, _error(429, canonical="RESOURCE_EXHAUSTED")), "quota_exhausted", "RESOURCE_EXHAUSTED", 1),
    ((403, _error(403, "quotaExceeded")), "quota_exhausted", "quotaExceeded", 1),
    ((429, b"<html>" + GOOGLE_TEXT.encode() + b"</html>"), "quota_exhausted", "", 1),
    ((301, b""), "unexpected_redirect", "", 1),
    ((307, _error(307)), "unexpected_redirect", "", 1),
    ((500, _error(500, canonical="INTERNAL")), "server_error", "", 1),
    ((503, _error(503, "backendError", canonical="UNAVAILABLE")), "server_error", "", 1),
    ((200, b"not json " + GOOGLE_TEXT.encode()), "response_malformed", "", 1),
    ((200, b"[" * 200000), "response_malformed", "", 1),
    (OSError(f"refused {GOOGLE_TEXT} {MINTED}"), "unreachable", "", 2),
    (TimeoutError(GOOGLE_TEXT), "unreachable", "", 2),
]  # fmt: skip


# --- Leaks and terminal safety --------------------------------------------------------------


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("plain", "plain"),
        ("\x1b[1;31mbold\x1b[0m", "bold"),
        ("\x1b]8;;https://evil.example/\x1b\\link\x1b]8;;\x1b\\", "link"),
        ("tab\there", "tab here"),
        ("x" * 200, "x" * 79 + "…"),
        ("a\u202eevil\u202cb", "aevilb"),
        ("\u2066x\u2067y\u2068z\u2069", "xyz"),
        ("l\u200er\u200fa\u061cb", "lrab"),
        ("\u202a\u202b\u202dq", "q"),
        ("one\u2028two\u2029three", "one two three"),
    ],
)
def test_terminal_safe(value: str, shown: str) -> None:
    assert gr.terminal_safe(value) == shown


# --- Help, and user scope ----------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.mark.parametrize(
    ("args", "words"),
    [
        (["google"], ["sc", "ga4", "read-only"]),
        (["google", "sc"], ["query", "sitemaps"]),
        (["google", "sc", "query"], ["--start", "--end", "--row-limit", "--start-row", "--fresh"]),
        (["google", "sc", "sitemaps", "list"], ["--sitemap-index", "--json"]),
        (["google", "ga4", "report"], ["--metrics", "--dimensions", "--limit", "--order-by"]),
    ],
)
def test_help(args: list[str], words: list[str]) -> None:
    result = runner.invoke(app, [*args, "--help"])
    assert result.exit_code == 0
    # CI renders Rich help with colour codes inside option names; compare plain text.
    text = _ANSI.sub("", result.stdout)
    for word in words:
        assert word in text
    assert "--site " not in text and "--property" not in text
