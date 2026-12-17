"""One mb process at a time saves a credential (#1150).

Temporary stores, no network, no real keychain.
"""

# ruff: noqa: F811
from __future__ import annotations

import errno
import hmac
import os
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb.credential_store import _read_local_secrets
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    client_file,
    google_env,
    loopback_only_network,
    repo,
)

OLD = "sk_live_" + "O" * 28
FIRST = "sk_live_" + "F" * 28
LATER = "sk_live_" + "L" * 28


def _items() -> list[str]:
    return list(dict(_read_local_secrets()).values())


def _fail_record_then(monkeypatch: pytest.MonkeyPatch, during: Any) -> None:
    """Make the first writer's record write fail, running ``during`` first."""

    real = connect_mod._write_user_scope_provider

    def write(*args: Any, **kwargs: Any) -> Path:
        monkeypatch.setattr(connect_mod, "_write_user_scope_provider", real)
        during()
        raise OSError(errno.EIO, "synthetic")

    monkeypatch.setattr(connect_mod, "_write_user_scope_provider", write)


def test_a_writer_between_the_rollback_comparison_and_delete_keeps_its_credential(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect_mod.connect_provider("stripe", repo=repo, scope="user")
    real_compare = hmac.compare_digest
    real_write = connect_mod._write_user_scope_provider
    seen: dict[str, Any] = {}

    def interleave(a: Any, b: Any) -> bool:
        matched = bool(real_compare(a, b))
        monkeypatch.setattr(hmac, "compare_digest", real_compare)
        monkeypatch.setattr(connect_mod, "_write_user_scope_provider", real_write)
        seen["second"] = connect_mod.connect_provider(
            "stripe", repo=repo, token=LATER, scope="user"
        )
        return matched

    def fail(*args: Any, **kwargs: Any) -> Path:
        raise OSError(errno.EIO, "synthetic")

    monkeypatch.setattr(connect_mod, "_write_user_scope_provider", fail)
    monkeypatch.setattr(hmac, "compare_digest", interleave)
    with pytest.raises(connect_mod.MetadataWriteError) as caught:
        connect_mod.connect_provider("stripe", repo=repo, token=FIRST, scope="user")
    assert seen["second"]["ok"]
    assert LATER in _items()
    assert "The new credential was removed" not in str(caught.value)


def test_a_third_writer_survives_the_restore_of_a_present_snapshot(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect_mod.connect_provider("stripe", repo=repo, token=OLD, scope="user")
    _fail_record_then(
        monkeypatch,
        lambda: connect_mod.connect_provider("stripe", repo=repo, token=LATER, scope="user"),
    )
    with pytest.raises(connect_mod.MetadataWriteError) as caught:
        connect_mod.connect_provider("stripe", repo=repo, token=FIRST, scope="user")
    assert _items() == [LATER]
    assert "previous credential was restored" not in str(caught.value)


_HOLDER = """
import errno, os, sys, time
from pathlib import Path
from mb import connect as c
real = c._write_user_scope_provider
ready, release = Path(sys.argv[1]), Path(sys.argv[2])
def write(*a, **k):
    ready.write_text("held")
    deadline = time.time() + 60
    while not release.exists() and time.time() < deadline:
        time.sleep(0.05)
    return real(*a, **k)
c._write_user_scope_provider = write
c.connect_provider("stripe", repo=sys.argv[3], token=sys.argv[4], scope="user")
"""


class _FakeFcntl:
    """A stand-in for the ``fcntl`` the lock module sees; the store keeps the real one."""

    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8

    def __init__(self, code: int) -> None:
        self.code = code
        self.calls: list[int] = []

    def flock(self, fd: int, op: int) -> None:
        if op & self.LOCK_UN:
            return
        self.calls.append(fd)
        raise OSError(self.code, os.strerror(self.code))


def _fake_flock(monkeypatch: pytest.MonkeyPatch, code: int) -> _FakeFcntl:
    from mb import credential_lock

    fake = _FakeFcntl(code)
    monkeypatch.setattr(credential_lock, "fcntl", fake)
    monkeypatch.setattr(credential_lock, "LOCK_WAIT_SECONDS", 0.3)
    return fake


def _fd_is_closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False
