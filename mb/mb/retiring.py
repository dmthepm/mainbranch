"""Commands that are leaving mb, and where each one's job is going.

The notice goes to stderr only, so `--json` output and scripts that read
stdout are unchanged. Nothing here changes what a command does.
"""

from __future__ import annotations

RETIRING: dict[str, str] = {
    "agent": "run agents with your terminal runtime (hc on the reference setup)",
    "start": "start Claude Code yourself or with your terminal runtime",
    "role": "load role cards with your agent platform",
    "usage": "read usage and caps from your agent platform",
    "card": "send decision cards from your agent platform",
    "dashboard": "use your agent platform's dashboard",
    "pulse": "use your agent platform's daily pulse",
    "fleet": "use your agent platform or machine operator for fleet status",
    "automation": "run routines with your agent platform",
    "connect": "keep keys in a secret manager and pass them as environment variables",
}


def notice(command: str) -> str | None:
    """One line for stderr, or None when the command is staying."""
    goes_to = RETIRING.get(command)
    if goes_to is None:
        return None
    return (
        f"note: `mb {command}` is being retired from Main Branch. It still works for now; "
        f"next: {goes_to}. See decisions/2026-12-10-mb-scope-runtime-and-surfaces.md."
    )
