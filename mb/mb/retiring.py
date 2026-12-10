"""Commands that are leaving mb, and where each one's job is going.

The announcement lives in each command's help text only. Nothing here changes
what a command does or prints when it runs.
"""

from __future__ import annotations

DECISION = "decisions/2026-12-10-mb-scope-runtime-and-surfaces.md"

RETIRING: dict[str, str] = {
    "agent up": "run agents with your terminal runtime (hc on the reference setup)",
    "card": "send decision cards from your agent platform",
    "dashboard": "use your agent platform's dashboard",
    "pulse": "use your agent platform's daily pulse",
    "fleet": "use your agent platform or machine operator for fleet status",
    "automation": "run routines with your agent platform",
    "machine update": "update the machine with its own tools (apt, Ubuntu Pro or macOS, mise)",
}


def mark(command: str, help_text: str) -> str:
    """Prefix a retiring command's help with where its job is going."""
    return f"(Retiring: {RETIRING[command]}; see {DECISION}.) {help_text}"
