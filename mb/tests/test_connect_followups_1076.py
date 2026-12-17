"""Google connect follow-ups from the #1075 review (#1076).

Strict `client_secret` types in a stored grant, user-scope writes that keep
what they do not own, rotate under a locked store, and rotate's step for a
Google entry with a source that is not 1Password. Fake backends and temp
config dirs only.
"""

# The fixtures are imported from test_google_connect, so test parameters
# share their names by design.
# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from mb import connect as connect_mod
from mb import credential_store
from mb import google_connect as gc
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    _google_entry,
    _oauth,
    _signin_args,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_probe import (  # noqa: F401 (fixtures are used by name)
    _api,
    _mint,
    _sign_in,
    _status,
    fixed_day,
)

BASE = {"client_id": "id.example.com", "refresh_token": "r-1"}


def _set_grant(repo: Path, grant: dict[str, Any]) -> None:
    ref = _google_entry(repo)["secrets"]["oauth_grant"]["ref"]
    credential_store.SecretStore("local-file").set(ref, json.dumps(grant))


# --- 1. client_secret types ----------------------------------------------------------


@pytest.mark.parametrize("secret", [[], False, 0, {}, 5, True, 1.5])
def test_a_client_secret_that_is_not_text_is_unreadable(secret: Any) -> None:
    value = json.dumps({**BASE, "client_secret": secret})

    assert gc.client_from_grant(value) is None
    assert gc.grant_repair_command(value) == gc.REAUTH_WITH_CLIENT_COMMAND


@pytest.mark.parametrize("secret", [None, "", "s-1", "missing"])
def test_a_missing_null_empty_or_text_client_secret_is_a_usable_client(secret: Any) -> None:
    grant = dict(BASE)
    if secret != "missing":
        grant["client_secret"] = secret
    value = json.dumps(grant)

    client = gc.client_from_grant(value)

    assert client is not None
    assert client.client_secret == (secret if secret in {"s-1"} else "")
    assert gc.grant_repair_command(value) == ""


# --- 3. user-scope writes ----------------------------------------------------------------


def _user_file() -> Path:
    return connect_mod._user_scope_path()


def test_a_user_scope_write_keeps_other_top_level_keys(repo: Path) -> None:
    path = _user_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump({"version": 1, "note": {"kept": [1, 2]}, "repos": {}}), encoding="utf-8"
    )

    connect_mod.connect_provider(
        "stripe", repo=repo, token="sk_live_SYNTH1076abcdefghij", scope="user"
    )

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["note"] == {"kept": [1, 2]}
    assert data["repos"]


def test_a_read_only_user_scope_file_is_not_replaced_or_changed(repo: Path) -> None:
    path = _user_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"version": 1, "repos": {}}), encoding="utf-8")
    path.chmod(0o400)
    before = path.read_bytes()
    inode = path.stat().st_ino

    with pytest.raises(connect_mod.UserScopeReadOnlyError) as caught:
        connect_mod._write_user_scope({"version": 1, "repos": {"x": {}}})

    assert str(path) in str(caught.value)
    assert "read-only" in str(caught.value)
    assert path.read_bytes() == before
    assert path.stat().st_ino == inode
    assert (path.stat().st_mode & 0o777) == 0o400


# --- 4. rotate under a locked store ----------------------------------------------------


# --- 5. rotate_unsupported_source for Google ---------------------------------------------


# --- The CLI paths with a read-only user-scope file (review-1082) ------------------------


def _store_snapshot() -> dict[str, bytes]:
    """Every file under the config home except the user-scope file and the lock files.

    Lock files are empty and stay after a connect by design (#1150).
    """

    home = connect_mod._home()
    skip = connect_mod._user_scope_path()
    locks = home / "locks"
    return {
        str(path): path.read_bytes()
        for path in sorted(home.rglob("*"))
        if path.is_file() and path != skip and locks not in path.parents
    }


def _freeze_user_scope() -> tuple[Path, bytes, int, int]:
    path = connect_mod._user_scope_path()
    path.chmod(0o400)
    stat = path.stat()
    return path, path.read_bytes(), stat.st_ino, stat.st_mode & 0o777


def _assert_untouched(frozen: tuple[Path, bytes, int, int]) -> None:
    path, data, inode, mode = frozen
    stat = path.stat()
    assert path.read_bytes() == data
    assert (stat.st_ino, stat.st_mode & 0o777) == (inode, mode)


def _assert_refusal(result: Any, as_json: bool, path: Path) -> None:
    assert result.exit_code == 2, result.output
    assert "unexpected error" not in result.output
    if as_json:
        payload = json.loads(result.stdout)
        assert payload["rule"] == "user_scope_read_only"
        text = payload.get("summary", result.stdout)
    else:
        text = result.output
    assert path.name in text
    assert "read-only" in text
    assert "writable" in text


def _user_scope_cloudflare(repo: Path, *, source: str = "") -> None:
    connect_mod.connect_provider(
        "cloudflare",
        repo=repo,
        token="cf-old-token-1076",
        scope="user",
        source=source,
        metadata_pairs=["zone_id=abc123"],
    )
