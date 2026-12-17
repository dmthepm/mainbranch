"""Shipped teaching text never sends anyone to the retired `mb connect`.

Skills, workflows, educational topics, playbooks and the live docs teach the
1Password agent vault and `op-exec run` instead. The allow-list is narrow:
`docs/connect.md` keeps the retired command's reference below its notice until
that code is removed, and history (CHANGELOG, decisions, dated reports) is
never rewritten. Generated templates and the two provider gaps are tracked
separately and are not scanned here.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCANNED_TREES = (
    ".claude/skills",
    ".claude/educational",
    "workflows",
    "playbooks",
    "mb/mb/_data/educational",
)
SCANNED_DOCS = (
    "docs/README.md",
    "docs/agent-cold-start.md",
    "docs/architecture/system-map.md",
    "docs/beginner-setup.md",
    "docs/checks-and-review-model.md",
    "docs/compatibility.md",
    "docs/google.md",
    "docs/provider-mutation-contract.md",
    "docs/repo-visibility-rubric.md",
    "mb/README.md",
)
# These lines name the retired command only to say it is retired.
ALLOWED = {
    ("mb/README.md", "| `mb connect` | Retired."),
    ("docs/README.md", "- [`connect.md`](connect.md) — credentials:"),
}


def _files() -> list[Path]:
    found = [ROOT / doc for doc in SCANNED_DOCS]
    for tree in SCANNED_TREES:
        found.extend(
            path
            for path in sorted((ROOT / tree).rglob("*"))
            if path.is_file() and path.suffix in {".md", ".py", ".sh", ".json", ".yaml", ".yml"}
        )
    return found


def test_scanned_paths_exist() -> None:
    for doc in SCANNED_DOCS:
        assert (ROOT / doc).is_file(), doc
    for tree in SCANNED_TREES:
        assert (ROOT / tree).is_dir(), tree


def test_shipped_teaching_text_never_names_mb_connect() -> None:
    offenders = []
    for path in _files():
        rel = str(path.relative_to(ROOT))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "mb connect" not in line:
                continue
            if any(rel == name and line.startswith(prefix) for name, prefix in ALLOWED):
                continue
            offenders.append(f"{rel}:{number}: {line.strip()[:120]}")
    assert offenders == []


def test_docs_connect_leads_with_the_agent_vault() -> None:
    text = (ROOT / "docs" / "connect.md").read_text(encoding="utf-8")
    now = text.index("## How credentials work now")
    retired = text.index("## Retired command reference")
    assert now < retired
    assert "op-exec run --env" in text[now:retired]
    assert "mb connect" not in text[now:retired]
