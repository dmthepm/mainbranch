"""Follow-ups to the user-scope write handling: restore naming, notes, folder wording (#1129).

Temporary stores, stub token endpoint, no network.
"""

# ruff: noqa: F811
from __future__ import annotations

import errno
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from mb import connect as connect_mod
from mb import google_connect as gc
from tests.test_connect_followups_1116 import _fail_user_write
from tests.test_google_connect import (  # noqa: F401 (fixtures are used by name)
    MINTED,
    _config,
    _local_secrets,
    _oauth,
    _signin_args,
    client_file,
    google,
    google_env,
    loopback_only_network,
    repo,
    runner,
)
from tests.test_google_mint import _mint_with, _signed_in


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")


def _expire_and_fail_write(
    repo: Path, client_file: Path, google: Any, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A signed-in repo whose recorded state would change, with the user file unwritable."""

    _signed_in(repo, client_file, google, "--scope", "user")
    _mint_with(monkeypatch, status=400, payload={"error": "invalid_grant"})
    gc.forget_minted()
    path = connect_mod._user_scope_path()
    _fail_user_write(path, "write", errno.ENOSPC, monkeypatch)
    return path


# --- 1. home-relative recovery commands ---------------------------------------------------


# --- 3. which slot stayed changed ---------------------------------------------------------


# --- 1 (late read-only). the sign-in is restored, with a `~/` path -----------------------


# --- 2. not_recorded_note in token and exec ------------------------------------------------


def _ok_runner(*args: Any, **kwargs: Any) -> Any:
    import subprocess

    return subprocess.CompletedProcess(args, 0)


# --- 4. the read write-back's own restore fails -------------------------------------------


# --- 5. a closed folder is named, not a read-only file ------------------------------------


@pytest.fixture
def close_folder(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], None]]:
    """Close the user-scope file's folder to writing for real (mode 0500), on demand."""

    folder = connect_mod._user_scope_path().parent
    real_chmod = Path.chmod

    def chmod(self: Path, mode: int, *args: Any, **kwargs: Any) -> None:
        if self != folder:  # the writer's own `chmod 0700` would undo the setup
            real_chmod(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "chmod", chmod)
    try:
        yield lambda: real_chmod(folder, 0o500)
    finally:
        real_chmod(folder, 0o700)
