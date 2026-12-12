"""Tests for the env-first Google grant (MS11 step 2).

`MB_GOOGLE_CLIENT_ID`, `MB_GOOGLE_CLIENT_SECRET` and `MB_GOOGLE_REFRESH_TOKEN`
let a secret manager supply the OAuth grant, so `mb connect` is not needed.
No network: the token endpoint and the API are stub senders.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import google_connect as gc
from mb import google_oauth as go
from mb import google_reads as gr

ENV_ID = "SYNTH-ENV-CLIENT-ID-0001"
ENV_SECRET = "SYNTH-ENV-CLIENT-SECRET-0001"
ENV_REFRESH = "SYNTH-ENV-REFRESH-0001"
ENV_ACCESS = "SYNTH-ENV-ACCESS-0001"
GRANT_VALUES = (ENV_ID, ENV_SECRET, ENV_REFRESH)
SITE = "sc-domain:example.com"
PROPERTY = "123456789"
ENTRY_SITE = "sc-domain:entry.example"


class Token:
    def __init__(self) -> None:
        self.calls: list[dict[str, list[str]]] = []

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        assert url == go.TOKEN_ENDPOINT
        self.calls.append(urllib.parse.parse_qs(body.decode("ascii")))
        payload = {"access_token": ENV_ACCESS, "expires_in": 3599, "token_type": "Bearer"}
        return 200, json.dumps(payload).encode("utf-8")


class Api:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(
        self, method: str, url: str, body: bytes | None, headers: Mapping[str, str], t: float
    ) -> tuple[int, bytes]:
        self.urls.append(url)
        assert headers["Authorization"] == f"Bearer {ENV_ACCESS}"
        return 200, json.dumps({"rows": []}).encode("utf-8")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "biz"
    path.mkdir()
    return path


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> tuple[Token, Api]:
    for name in (
        *gc.ENV_GRANT_VARS,
        gr.ENV_GRANTED,
        gr.ENV_SITE,
        gr.ENV_PROPERTY,
    ):
        monkeypatch.delenv(name, raising=False)
    gc.forget_minted()
    token, api = Token(), Api()
    monkeypatch.setattr(gc, "token_sender", token)
    monkeypatch.setattr(gr, "api_sender", api)

    def no_store(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("the credential store was probed")

    def no_write(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("the env grant wrote something")

    monkeypatch.setattr(connect_mod, "_probe_secret_ref", no_store)
    monkeypatch.setattr(gc, "_record_read_state", no_write)
    yield token, api  # type: ignore[misc]
    gc.forget_minted()


def _grant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(gc.ENV_CLIENT_ID, ENV_ID)
    monkeypatch.setenv(gc.ENV_CLIENT_SECRET, ENV_SECRET)
    monkeypatch.setenv(gc.ENV_REFRESH_TOKEN, ENV_REFRESH)


def _entry(monkeypatch: pytest.MonkeyPatch, entry: dict[str, Any] | None) -> None:
    monkeypatch.setattr(gr, "_entry", lambda target: (entry, "user"))


def _sc(repo: Path) -> tuple[dict[str, Any], int]:
    return gr.sc_sitemaps_list(repo)


def _assert_clean(
    result: Any, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    out = capsys.readouterr()
    text = json.dumps(result, default=str) + out.out + out.err + caplog.text
    for value in GRANT_VALUES:
        assert value not in text


def test_env_grant_with_entry_metadata(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    clean: tuple[Token, Api],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    token, api = clean
    _grant(monkeypatch)
    _entry(
        monkeypatch,
        {"metadata": {gc.METADATA_GRANTS: "search_console", gc.METADATA_SITE: ENTRY_SITE}},
    )
    monkeypatch.setenv(gr.ENV_SITE, SITE)  # the entry wins over env facts
    with caplog.at_level(logging.DEBUG):
        result, code = _sc(repo)
    assert code == 0
    assert token.calls[0]["client_id"] == [ENV_ID]
    assert token.calls[0]["client_secret"] == [ENV_SECRET]
    assert token.calls[0]["refresh_token"] == [ENV_REFRESH]
    assert "entry.example" in api.urls[0]
    assert list(gc._minted) == [("env", "google")]
    assert not (repo / ".mb").exists()
    _assert_clean(result, capsys, caplog)


def test_env_grant_without_entry_uses_env_facts(
    repo: Path, monkeypatch: pytest.MonkeyPatch, clean: tuple[Token, Api]
) -> None:
    _, api = clean
    _grant(monkeypatch)
    _entry(monkeypatch, None)
    monkeypatch.setenv(gr.ENV_GRANTED, "search_console, ga4")
    monkeypatch.setenv(gr.ENV_SITE, SITE)
    monkeypatch.setenv(gr.ENV_PROPERTY, f"properties/{PROPERTY}")
    result, code = _sc(repo)
    assert code == 0, result
    assert "example.com" in api.urls[0]
    result, code = gr.ga4_report(
        repo, start="2026-09-01", end="2026-09-30", metrics=["sessions"], dimensions=[]
    )
    assert code == 0, result
    assert PROPERTY in api.urls[1]


def test_env_grant_missing_facts_refuse(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _grant(monkeypatch)
    _entry(monkeypatch, None)
    result, code = _sc(repo)
    assert code != 0 and result["rule"] == "grant_missing"
    assert gr.ENV_GRANTED in json.dumps(result)
    monkeypatch.setenv(gr.ENV_GRANTED, "search_console,ga4")
    result, _ = _sc(repo)
    assert result["rule"] == "site_not_recorded" and gr.ENV_SITE in json.dumps(result)
    result, _ = gr.ga4_report(
        repo, start="2026-09-01", end="2026-09-30", metrics=["sessions"], dimensions=[]
    )
    assert result["rule"] == "property_not_recorded" and gr.ENV_PROPERTY in json.dumps(result)
    _assert_clean(result, capsys, caplog)


@pytest.mark.parametrize("set_names", [(0,), (1,), (2,), (0, 1), (0, 2), (1, 2)])
def test_partial_env_grant_refuses(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    set_names: tuple[int, ...],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    for index in set_names:
        monkeypatch.setenv(gc.ENV_GRANT_VARS[index], GRANT_VALUES[index])
    _entry(monkeypatch, {"metadata": {gc.METADATA_GRANTS: "search_console"}})
    result, code = _sc(repo)
    assert code != 0 and result["rule"] == "env_grant_incomplete"
    text = json.dumps(result)
    for index, name in enumerate(gc.ENV_GRANT_VARS):
        assert (name in text) == (index not in set_names)
    _assert_clean(result, capsys, caplog)


def test_empty_value_counts_as_unset(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _grant(monkeypatch)
    monkeypatch.setenv(gc.ENV_REFRESH_TOKEN, "  ")
    _entry(monkeypatch, None)
    result, _ = _sc(repo)
    assert result["rule"] == "env_grant_incomplete"
    assert gc.ENV_REFRESH_TOKEN in json.dumps(result)


def test_no_env_keeps_vault_path(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _entry(monkeypatch, None)
    result, code = _sc(repo)
    assert code != 0 and result["rule"] == "not_connected"

    seen: list[str] = []

    def vault(entry: dict[str, Any], *, source: str, target: Path) -> dict[str, Any]:
        seen.append(source)
        return {"ok": True, "token": ENV_ACCESS}

    monkeypatch.setattr(gc, "read_minted_token", vault)
    entry = {"metadata": {gc.METADATA_GRANTS: "search_console", gc.METADATA_SITE: SITE}}
    monkeypatch.setattr(connect_mod, "_entry_records_slot", lambda e, slot: True)
    _entry(monkeypatch, entry)
    _, code = _sc(repo)
    assert code == 0 and seen == ["user"]


def test_failed_mint_does_not_leak(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _grant(monkeypatch)
    _entry(
        monkeypatch, {"metadata": {gc.METADATA_GRANTS: "search_console", gc.METADATA_SITE: SITE}}
    )

    def broken(*args: Any, **kwargs: Any) -> tuple[int, bytes]:
        raise OSError(f"boom {ENV_SECRET} {ENV_REFRESH}")

    monkeypatch.setattr(gc, "token_sender", broken)
    result, code = _sc(repo)
    assert code != 0 and result["rule"] == "token_unreachable"
    assert not result.get("actions")
    _assert_clean(result, capsys, caplog)
