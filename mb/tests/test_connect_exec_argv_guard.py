"""Direct-child argument safety with invented credentials only."""

from pathlib import Path

import pytest

from mb import connect

SECRET = "invented-credential-for-argv-tests"


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        connect,
        "caller_policy_status",
        lambda repo: {"exists": False, "caller": "test", "valid": True, "policy": None},
    )
    monkeypatch.setattr(connect, "_audit_parent", lambda: "test")
    monkeypatch.setattr(connect, "audit_path", lambda: tmp_path / "audit.jsonl")
    monkeypatch.setattr(
        connect,
        "read_token",
        lambda *args: {"ok": True, "provider": "stripe", "token": SECRET, "source": "test"},
    )
    return tmp_path
