"""`mb connect` finds the business repo from the git top level when --repo is not given."""

from __future__ import annotations

import errno
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mb import connect
from mb.cli import app

runner = CliRunner()
SECRET = "sk_test_synthetic_repo_root_secret"
CHILD = [sys.executable, "-c", "pass"]
CHILD_PRINTS_PATH = [sys.executable, "-c", "import os;print(os.getcwd())"]


def make_git(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git = folder / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    return folder


@pytest.fixture()
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    for provider in connect.PROVIDERS:
        for name in provider.env_vars:
            monkeypatch.delenv(name, raising=False)
    target = make_git(tmp_path / "hub")
    connect.connect_provider("stripe", repo=target, token=SECRET)
    return target


def rows() -> list[dict[str, Any]]:
    path = connect.audit_path()
    if not path.exists():
        return []
    text = path.read_text()
    assert SECRET not in text
    return [json.loads(line) for line in text.splitlines()]


def run_exec(*extra: str) -> Any:
    return runner.invoke(app, ["connect", "exec", "stripe", *extra, "--", *CHILD])


@pytest.mark.parametrize("verb", ["status", "test", "policy"])
def test_other_verbs_find_the_hub_from_a_subfolder(
    hub: Path, monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    sub = hub / "x"
    sub.mkdir()
    monkeypatch.chdir(sub)
    args = ["connect", verb] if verb == "policy" else ["connect", verb, "stripe"]
    result = runner.invoke(app, [*args, "--json"])
    assert "no_business_repo" not in result.output
    assert "unknown provider" not in result.output


def _assert_no_business_repo(result: Any, folder: Path) -> None:
    assert result.exit_code == 2, result.output
    assert "No business repo here" in result.stderr
    assert "cd into the business repo or pass --repo" in result.stderr
    assert "unknown provider" not in result.stderr
    assert SECRET not in result.output
    assert result.stdout == ""


# --- an uninspectable git marker refuses; discovery never walks on to a parent ---

BREAKS = [
    "unreadable-gitfile",
    "unreadable-gitdir",
    "other-oserror",
    "dangling-link",
    "link-loop",
    "vanished-gitfile",
    "gitfile-parent-gone",
    "dangling-head",
    "vanished-head",
    "fifo-marker",
    "head-folder",
    "marker-gone",
    "marker-regular-gitfile",
    "marker-dangling-link",
    "empty-marker",
    "non-pointer-gitfile",
]
CHANGES = {"marker-gone", "marker-regular-gitfile", "marker-dangling-link"}
POST_LSTAT = {"vanished-gitfile", "gitfile-parent-gone", "vanished-head"}


def _break_nested_marker(hub: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A nested repo inside the hub whose ``.git`` cannot be inspected."""
    nested = hub / "nested"
    (nested / "src").mkdir(parents=True)
    marker = nested / ".git"
    if kind == "non-pointer-gitfile":
        marker.write_text("not a pointer\n")
    elif kind in {"unreadable-gitfile", "vanished-gitfile", "gitfile-parent-gone"}:
        marker.write_text("gitdir: /somewhere/else\n")
    elif kind == "empty-marker":
        marker.mkdir()
    else:
        make_git(nested)
    if kind == "fifo-marker":
        shutil.rmtree(marker)
        os.mkfifo(marker)
    elif kind == "head-folder":
        (marker / "HEAD").unlink()
        (marker / "HEAD").mkdir()
    elif kind == "dangling-link":
        shutil.rmtree(marker)
        marker.symlink_to(nested / "missing-git-dir")
    elif kind == "link-loop":
        shutil.rmtree(marker)
        marker.symlink_to(marker.name)
    elif kind == "dangling-head":
        (marker / "HEAD").unlink()
        (marker / "HEAD").symlink_to(nested / "missing-head")
    elif kind in POST_LSTAT:
        # The entry exists at lstat; the later read or stat then fails as if the
        # file or a path component vanished in between.
        error = NotADirectoryError if kind == "gitfile-parent-gone" else FileNotFoundError
        target = marker / "HEAD" if kind == "vanished-head" else marker
        seen: list[Path] = []
        real_lstat, real_stat, real_read = Path.lstat, Path.stat, Path.read_text

        def lstat(self: Path, *args: Any, **kwargs: Any) -> Any:
            result = real_lstat(self, *args, **kwargs)
            if self == marker:
                seen.append(self)
            return result

        def gone(real: Any) -> Any:
            def call(self: Path, *args: Any, **kwargs: Any) -> Any:
                if self == target and seen:
                    raise error(errno.ENOENT, "vanished after lstat")
                return real(self, *args, **kwargs)

            return call

        monkeypatch.setattr(Path, "lstat", lstat)
        monkeypatch.setattr(Path, "stat", gone(real_stat))
        monkeypatch.setattr(Path, "read_text", gone(real_read))
    if kind in CHANGES:
        # The marker was a folder at lstat and stat; it changes for real just
        # before HEAD is inspected, and the real stat then sees the new state.
        real = Path.stat
        done: list[bool] = []

        def changing(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self == marker / "HEAD" and not done:
                done.append(True)
                marker.rename(nested / "saved-marker")
                if kind == "marker-regular-gitfile":
                    marker.write_text("gitdir: /somewhere/else\n")
                elif kind == "marker-dangling-link":
                    marker.symlink_to(nested / "missing-git-dir")
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", changing)
    if kind == "other-oserror":
        real = Path.stat

        def failing(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self == marker:
                raise OSError(errno.EIO, "Input/output error")
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", failing)
    elif kind in {"unreadable-gitfile", "unreadable-gitdir"}:
        assert os.geteuid() != 0, "run as a non-root user: root can read a mode 0 marker"
        marker.chmod(0)
    return nested


def _restore(nested: Path) -> None:
    (nested / ".git").chmod(0o755)


@pytest.fixture()
def fresh(tmp_path: Path, hub: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repo with no .mb/connect.yaml, as `mb init` leaves it."""
    repo = make_git(tmp_path / "fresh")
    monkeypatch.chdir(repo)
    return repo


@pytest.mark.parametrize(
    "args",
    [["status"], ["status", "stripe"], ["test", "stripe"], ["policy"]],
)
def test_fresh_repo_answers_not_connected_instead_of_no_business_repo(
    fresh: Path, args: list[str]
) -> None:
    result = runner.invoke(app, ["connect", *args, "--json"])
    assert "no_business_repo" not in result.output, result.output
    assert "No business repo here" not in result.output


REPO_COMMANDS = [
    [],
    ["list"],
    ["plan"],
    ["doctor"],
    ["hygiene"],
    ["identity"],
    ["rotate", "stripe"],
    ["hydrate"],
    ["remove", "stripe"],
    ["rebind"],
]


@pytest.mark.parametrize("args", REPO_COMMANDS)
@pytest.mark.parametrize("nested", [False, True])
def test_repo_commands_match_explicit_root_from_subfolder(
    hub: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], nested: bool
) -> None:
    root = make_git(hub / "clone") if nested else hub
    sub = root / "notes" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    expected = runner.invoke(app, ["connect", *args, "--repo", str(root), "--json"])
    result = runner.invoke(app, ["connect", *args, "--json"])
    assert result.exit_code == expected.exit_code, result.output
    assert json.loads(result.stdout) == json.loads(expected.stdout)
    assert SECRET not in result.output


def test_shown_path_uses_tilde_only_under_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert connect.shown_path(tmp_path / "home") == "~"
    assert connect.shown_path(tmp_path / "home" / "biz") == "~/biz"
    assert connect.shown_path(tmp_path / "elsewhere") == str(tmp_path / "elsewhere")
