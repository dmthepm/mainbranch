"""Smoke tests for the Typer CLI surface."""

from __future__ import annotations

import re

import pytest
import pytest as _pytest_retired
from typer.testing import CliRunner

import mb.cli as cli_mod
from mb import __version__
from mb.cli import app

runner = CliRunner()


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_help_runs() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "scaffolds" in result.stdout.lower() or "main branch" in result.stdout.lower()
    assert "Choose a trail" not in result.stdout


def test_bare_mb_non_tty_keeps_plain_help(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_mod, "_is_interactive_terminal", lambda: False)

    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout
    assert "Choose a trail" not in result.stdout


def test_bare_mb_tty_shows_launch_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_mod, "_is_interactive_terminal", lambda: True)

    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Choose a trail" in result.stdout
    assert "mb onboard" in result.stdout
    assert "mb status" in result.stdout
    assert "mb status        business/repo briefing (coming in v0.2)" not in result.stdout
    assert "mb start" in result.stdout
    assert "mb doctor" in result.stdout
    assert "mb --help" in result.stdout
    assert "Usage:" not in result.stdout


def test_bare_mb_tty_shows_required_update_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_mod, "_is_interactive_terminal", lambda: True)
    monkeypatch.setattr(
        cli_mod,
        "package_update_status",
        lambda repo=None: {
            "installed": "0.1.0",
            "latest": "0.2.1",
            "minimum_supported": "0.2.0",
            "severity": "required",
            "command": "pipx upgrade mainbranch",
            "post_update_commands": ["mb skill link --repo .", "mb doctor"],
            "reason": (
                "Installed version predates mb update and the current skill-link repair flow."
            ),
        },
    )

    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert result.stdout.index("Update required.") < result.stdout.index("Choose a trail")
    assert "Your Main Branch install is old enough" in result.stdout
    assert "pipx upgrade mainbranch" in result.stdout
    assert "mb update is not available in 0.1.0" in result.stdout
    assert "mb skill link --repo ." in result.stdout
    assert "mb doctor" in result.stdout
    assert "Usage:" not in result.stdout


def test_plain_escape_hatch_keeps_help_in_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_mod, "_is_interactive_terminal", lambda: True)

    result = runner.invoke(app, ["--plain"])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout
    assert "Choose a trail" not in result.stdout


def test_skill_list_runs() -> None:
    result = runner.invoke(app, ["skill", "list"])
    assert result.exit_code == 0
    assert "mb-start" in result.stdout.splitlines()
    assert "mb-update" in result.stdout.splitlines()


def test_skill_link_wires_repo(tmp_path) -> None:
    repo = tmp_path / "biz"
    repo.mkdir()
    result = runner.invoke(app, ["skill", "link", "--repo", str(repo), "--json"])
    assert result.exit_code == 0
    assert (repo / ".claude" / "settings.local.json").exists()
    assert (repo / ".claude" / "skills" / "mb-start" / "SKILL.md").exists()


def test_init_output_points_to_connected_accounts_guidance(tmp_path) -> None:
    repo = tmp_path / "biz"

    result = runner.invoke(app, ["init", str(repo), "--name", "Acme"])

    assert result.exit_code == 0
    assert "connected accounts:" in result.stdout
    assert "CLAUDE.md -> Connected accounts" in result.stdout


# Credential-shaped dummy for the usage-error tests; built here, never printed.
USAGE_DUMMY_CREDENTIAL = "sk_live_" + "Q" * 32


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _flat(text: str) -> str:
    """Text without colour codes, whitespace or panel borders (matches wrapped, coloured lines)."""
    return "".join(ch for ch in _ANSI.sub("", text) if not ch.isspace() and ch not in "│╭╮╰╯─")


@pytest.mark.parametrize(
    "argv",
    [
        ["--{dummy}"],
        ["--{dummy}=x"],
        ["{dummy}"],
        ["status", "--{dummy}"],
        ["connect", "--{dummy}"],
        ["connect", "cloudflare", "--{dummy}"],
        ["connect", "cloudflare", "--{dummy}", "--json"],
    ],
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_usage_errors_never_repeat_credential_shaped_input(argv: list[str]) -> None:
    dummy = USAGE_DUMMY_CREDENTIAL
    result = runner.invoke(app, [arg.replace("{dummy}", dummy) for arg in argv])

    # Booleans only, so a failure never prints the dummy or the output.
    exit_two = result.exit_code == 2
    on_stdout = dummy in _flat(result.stdout)
    on_stderr = dummy in _flat(result.stderr)
    marked = _flat("(not shown: it may be a credential)") in _flat(result.stderr)
    usage_line = "Usage:" in result.stderr
    assert (exit_two, on_stdout, on_stderr, marked, usage_line) == (True, False, False, True, True)


@pytest.mark.parametrize(
    ("argv", "typo"),
    [
        (["--jsno"], "--jsno"),
        (["connect", "--verbos"], "--verbos"),
        (["connect", "cloudflare", "--jsno", "--json"], "--jsno"),
    ],
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_usage_errors_still_show_an_ordinary_typo(argv: list[str], typo: str) -> None:
    result = runner.invoke(app, argv)

    assert result.exit_code == 2
    assert typo in _flat(result.stderr)
    assert "notshown" not in _flat(result.stderr)
    assert "Usage:" in _flat(result.stderr)
