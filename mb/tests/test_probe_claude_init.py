"""The unbilled init probe, tested against a fake `claude` (no model, no network)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from mb import dogfood_harness as harness

INIT_THEN_SLEEP = """\
import json, os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
open(os.environ["PROBE_PIDFILE"], "w").write(str(child.pid))
seen = {k: os.environ.get(k) for k in ("ANTHROPIC_BASE_URL", "https_proxy", "ALL_PROXY")}
seen["bedrock"] = os.environ.get("CLAUDE_CODE_USE_BEDROCK")
seen["argv"] = sys.argv[1:]
print(json.dumps({"type": "system", "subtype": "init", "model": seen,
                  "tools": [], "mcp_servers": [], "plugins": [], "slash_commands": []}),
      flush=True)
time.sleep(300)
"""

NO_INIT_EXIT = """\
import sys
sys.stdin.read()
print("not json")
print("[1, 2]")
print('{"type": "result"}')
"""

EXIT_WITHOUT_READING = """\
import os
os._exit(0)
"""


def _fake(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "fake_claude.py"
    script.write_text(body, encoding="utf-8")
    return [sys.executable, str(script)]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A killed child of an exited parent is reaped by init; a zombie still answers.
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
    except OSError:
        return True
    return state != "Z"


def test_probe_command_drops_session_and_format_flags() -> None:
    command = [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--output-format=json",
        "--session-id",
        "abc",
        "--resume=xyz",
        "--continue",
        "--max-budget-usd",
        "0.5",
    ]
    assert harness.probe_command(command) == [
        "claude",
        "-p",
        "--max-budget-usd",
        "0.5",
        "--output-format",
        "stream-json",
        "--verbose",
    ]


def test_probe_env_closes_every_route() -> None:
    env = {
        "PATH": "/bin",
        "https_proxy": "http://real-proxy",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "ANTHROPIC_VERTEX_BASE_URL": "https://example.invalid",
    }
    closed = harness.probe_env(env)
    assert closed["PATH"] == "/bin"
    for name in harness.CLAUDE_PROBE_DEAD_VARS:
        assert closed[name] == harness.CLAUDE_PROBE_DEAD_URL
    for name in harness.CLAUDE_PROBE_DROP_VARS:
        assert name not in closed


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_probe_returns_init_and_kills_the_whole_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    env = {**os.environ, "PROBE_PIDFILE": str(pidfile), "CLAUDE_CODE_USE_BEDROCK": "1"}

    init = harness.probe_claude_init(
        [*_fake(tmp_path, INIT_THEN_SLEEP), "--session-id", "real"],
        cwd=tmp_path,
        env=env,
        timeout=30,
    )

    assert init is not None
    seen: dict[str, Any] = init["model"]
    assert seen["ANTHROPIC_BASE_URL"] == harness.CLAUDE_PROBE_DEAD_URL
    assert seen["https_proxy"] == harness.CLAUDE_PROBE_DEAD_URL
    assert seen["ALL_PROXY"] == harness.CLAUDE_PROBE_DEAD_URL
    assert seen["bedrock"] is None
    assert "--session-id" not in seen["argv"]
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def test_probe_returns_none_without_an_init_event(tmp_path: Path) -> None:
    assert (
        harness.probe_claude_init(
            _fake(tmp_path, NO_INIT_EXIT), cwd=tmp_path, env=dict(os.environ), timeout=30
        )
        is None
    )


def test_probe_survives_a_process_that_exits_before_reading(tmp_path: Path) -> None:
    assert (
        harness.probe_claude_init(
            _fake(tmp_path, EXIT_WITHOUT_READING), cwd=tmp_path, env=dict(os.environ), timeout=30
        )
        is None
    )


def _git_repo(tmp_path: Path, *, ignore: bool) -> Path:
    repo = tmp_path / "fixture"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    if ignore:
        (repo / ".gitignore").write_text(".claude/settings.local.json\n", encoding="utf-8")
    return repo


def test_override_refuses_outside_a_git_repo(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert harness.disable_cached_mainbranch_plugin(folder) == "the fixture is not a git repo"


def test_override_refuses_a_tracked_settings_file(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path, ignore=False)
    settings = repo / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", str(settings)], cwd=repo, check=True)

    assert "is tracked" in harness.disable_cached_mainbranch_plugin(repo)


def test_override_refuses_when_git_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_git(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert harness.disable_cached_mainbranch_plugin(tmp_path).startswith("cannot run git")


def test_override_removes_its_temp_file_when_the_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _git_repo(tmp_path, ignore=True)
    real_replace = Path.replace

    def failing_replace(self: Path, target: Any) -> Path:
        if self.name.endswith(".tmp"):
            raise OSError("disk full")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", failing_replace)
    refused = harness.disable_cached_mainbranch_plugin(repo)

    assert refused.startswith("cannot write")
    assert not (repo / ".claude" / "settings.local.json.tmp").exists()
    assert not (repo / ".claude" / "settings.local.json").exists()
