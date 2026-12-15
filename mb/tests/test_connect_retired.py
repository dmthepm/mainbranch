"""`mb connect` is retired: every call prints the notice, exits 2 and writes nothing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mb.cli import CONNECT_RETIRED_NOTICE, app

runner = CliRunner()

CALLS = [
    ["connect"],
    ["connect", "list"],
    ["connect", "exec", "x", "--", "echo", "hi"],
    ["connect", "remove", "x"],
    ["connect", "google", "--oauth", "--client-file", "nowhere.json"],
    ["connect", "cloudflare", "--token-stdin", "--unknown-flag"],
    ["connect", "--help"],
    ["connect", "token", "cloudflare", "--json"],
]


def _tree(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


@pytest.mark.parametrize("args", CALLS)
def test_connect_is_inert(args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    home.mkdir()
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert CONNECT_RETIRED_NOTICE in result.output
    assert "docs/connect.md" in result.output
    assert _tree(home) == set()
    assert _tree(repo) == set()


@pytest.mark.parametrize("args", CALLS)
def test_connect_json_state_retired(
    args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload == {"ok": False, "state": "retired", "message": CONNECT_RETIRED_NOTICE}
    assert _tree(tmp_path) == set()
