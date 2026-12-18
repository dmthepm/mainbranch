"""New-business guidance teaches the agent vault, and mb update migrates old wording."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from mb import claude_guidance, release_simulation
from mb.codex_data import _DEFAULT_AGENTS
from mb.init import _DEFAULT_CLAUDE, _read_template

FIXTURES = Path(__file__).parent / "fixtures" / "claude_guidance"
# A runnable instruction to use the retired command, as opposed to saying it is retired.
RETIRED_USE = re.compile(r"`mb connect(?: [a-z<][^`]*)?`(?! is retired)")


@pytest.mark.parametrize(
    "name, text",
    [
        ("CLAUDE.md.tmpl", _read_template("CLAUDE.md.tmpl")),
        ("AGENTS.md.tmpl", _read_template("AGENTS.md.tmpl")),
        ("init._DEFAULT_CLAUDE", _DEFAULT_CLAUDE),
        ("codex_data._DEFAULT_AGENTS", _DEFAULT_AGENTS),
    ],
)
def test_new_business_guidance_never_teaches_mb_connect(name: str, text: str) -> None:
    assert not RETIRED_USE.findall(text), name


def test_new_business_claude_guidance_names_the_vault_route() -> None:
    template = _read_template("CLAUDE.md.tmpl")
    assert claude_guidance._NEW_CREDENTIAL_LINES in template
    assert claude_guidance._NEW_CREDENTIAL_LINES in _DEFAULT_CLAUDE
    assert "op-exec run --env 'NAME=op://<BIZ>-AGENTS/" in _read_template("AGENTS.md.tmpl")


@pytest.mark.parametrize(
    "fixture",
    sorted(
        path.name
        for path in FIXTURES.iterdir()
        if claude_guidance._OLD_CREDENTIAL_LINES in path.read_text(encoding="utf-8")
    ),
)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_update_swaps_every_released_credential_wording(fixture: str, newline: str) -> None:
    released = (FIXTURES / fixture).read_text(encoding="utf-8").replace("\n", newline)

    migrated = claude_guidance._replace_record_wording(released, newline)

    assert "mb connect exec" not in migrated
    assert claude_guidance._NEW_CREDENTIAL_LINES.replace("\n", newline) in migrated


def test_edited_credential_wording_is_left_alone() -> None:
    edited = claude_guidance._OLD_CREDENTIAL_LINES.replace("never print it", "never show it")
    assert claude_guidance._replace_record_wording(edited, "\n") == edited


def test_release_tiers_use_the_vault_scenario_not_the_retired_keychain_one() -> None:
    for tier in ("prerelease_candidate", "release_acceptance"):
        ids = {sim.id for sim in release_simulation.simulations_for_tier(tier)}
        assert "vault_credential_handoff" in ids
        assert "keychain_prompt_pending_repair" not in ids
