"""Text rendering for connect command results."""

from __future__ import annotations

from typing import Any

from mb.connect_registry import (
    NOT_CHECKED_STATE,
    UNVERIFIED_STATE,
)


def state_label(state: str) -> str:
    """Human phrasing for a provider state. JSON keeps the machine value."""
    if state == NOT_CHECKED_STATE:
        return "not checked"
    return "stored, unverified" if state == UNVERIFIED_STATE else state


def not_recorded_line(detail: str) -> str:
    """The ``recorded: no (...)`` line, as ``mb connect test`` shows it."""

    return f"recorded: no ({detail})"


def render_user_scope_write_failed(result: dict[str, Any]) -> None:
    from mb import connect

    detail = result.get("not_recorded_detail") or "the user-scope file was not written"
    print(connect.not_recorded_line(str(detail)))
