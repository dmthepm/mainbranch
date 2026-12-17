"""Recorded references cannot select a foreign credential."""

import pytest

from mb import connect as c
from mb.credential_store import SecretStore
from tests.connect_binding import bind_folder


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("MAINBRANCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MB_CONNECT_SECRET_BACKEND", "local-file")
    target = tmp_path / "repo"
    target.mkdir()
    return target


def test_user_scope_mismatch_reports_without_reading(repo, monkeypatch):
    entry = {
        "provider": "stripe",
        "connected": True,
        "scope": "user",
        "secrets": {"api_key": {"ref": "mainbranch://foreign/stripe/api_key"}},
    }
    c._write_config(repo, {"repo_id": "repo-a", "providers": {}})
    bind_folder(repo, "repo-a")
    monkeypatch.setattr(c, "_user_scope_provider_entry", lambda *args: entry)

    def forbidden(*args, **kwargs):
        pytest.fail("a mismatched user-scope record reached a credential read")

    monkeypatch.setattr(c, "_probe_secret_ref", forbidden)
    monkeypatch.setattr(SecretStore, "probe", forbidden)
    status = c.status_provider("stripe", repo)
    assert status["state"] == "credential_ref_mismatch"
    assert status["repair_command"]
