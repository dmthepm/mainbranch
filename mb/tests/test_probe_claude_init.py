"""The unbilled init probe, tested against a fake `claude` (no model, no network)."""

from __future__ import annotations

import json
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
open(os.environ["MB_PROBE_PIDFILE"], "w").write(str(child.pid))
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


def test_probe_env_is_an_allowlist_with_every_route_closed() -> None:
    env = {
        "PATH": "/bin",
        "HOME": "/home/x",
        "LC_ALL": "C",
        "MB_ROLE": "r",
        "https_proxy": "http://real-proxy",
        "NO_PROXY": "127.0.0.1",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_USE_SOMETHING_NEW": "1",
        "ANTHROPIC_API_KEY": "test-key",
        "ANTHROPIC_AUTH_TOKEN": "test-token",
        "ANTHROPIC_UNIX_SOCKET": "/tmp/s",
        "UNRELATED": "x",
    }
    closed = harness.probe_env(env)
    assert closed["PATH"] == "/bin" and closed["HOME"] == "/home/x"
    assert closed["LC_ALL"] == "C" and closed["MB_ROLE"] == "r"
    for name in harness.CLAUDE_PROBE_DEAD_VARS:
        assert closed[name] == harness.CLAUDE_PROBE_DEAD_URL
    assert closed["NO_PROXY"] == "" and closed["no_proxy"] == ""
    leftover = {k for k in closed if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_"))}
    assert leftover == {"ANTHROPIC_BASE_URL"}
    assert "UNRELATED" not in closed


def test_probe_command_drops_short_resume_and_fork() -> None:
    command = ["claude", "-r", "abc", "--fork-session", "-p"]
    assert harness.probe_command(command)[:2] == ["claude", "-p"]


def test_probe_command_keeps_the_next_flag_after_a_valueless_resume() -> None:
    assert harness.probe_command(["claude", "--resume", "--strict-mcp-config"]) == [
        "claude",
        "--strict-mcp-config",
        "--output-format",
        "stream-json",
        "--verbose",
    ]


@pytest.mark.parametrize(
    "settings, needle",
    [
        ({"env": {"ANTHROPIC_BASE_URL": "https://example.invalid"}}, "ANTHROPIC_BASE_URL"),
        ({"env": {"CLAUDE_CODE_USE_VERTEX": "1"}}, "CLAUDE_CODE_USE_VERTEX"),
        ({"env": {"https_proxy": "http://p"}}, "https_proxy"),
        ({"apiKeyHelper": "/bin/echo"}, "apiKeyHelper"),
    ],
)
def test_settings_that_reopen_a_route_are_found(
    tmp_path: Path, settings: dict[str, Any], needle: str
) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    found = harness.probe_settings_routes(tmp_path)
    assert found and needle in found[0]


def test_plain_settings_have_no_routes(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"MB_ROLE": "x"}, "enabledPlugins": {}}), encoding="utf-8"
    )
    assert harness.probe_settings_routes(tmp_path) == []


@pytest.mark.skipif(
    not Path("/proc/self/stat").exists(), reason="checks process state through Linux /proc"
)
def test_probe_returns_init_and_kills_the_whole_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    env = {**os.environ, "MB_PROBE_PIDFILE": str(pidfile), "CLAUDE_CODE_USE_BEDROCK": "1"}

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


@pytest.mark.parametrize("ignore", [False, True])
def test_override_refuses_a_tracked_settings_file(tmp_path: Path, ignore: bool) -> None:
    repo = _git_repo(tmp_path, ignore=ignore)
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


@pytest.fixture
def _no_managed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    managed = tmp_path / "managed-settings.json"
    monkeypatch.setattr(harness, "CLAUDE_MANAGED_SETTINGS", (managed,))
    return managed


def _write(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


ROUTE = {"env": {"ANTHROPIC_BASE_URL": "https://example.invalid"}}
RUN_SOURCES = ["claude", "--setting-sources", "project,local"]


def test_local_settings_route_is_found(tmp_path: Path, _no_managed: Path) -> None:
    _write(tmp_path / "repo" / ".claude" / "settings.local.json", ROUTE)
    found = harness.probe_settings_routes(tmp_path / "repo", RUN_SOURCES, {})
    assert found == [".claude/settings.local.json sets ANTHROPIC_BASE_URL"]


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"env": "x"}'])
def test_unreadable_or_odd_settings_fail_closed(
    tmp_path: Path, _no_managed: Path, content: str
) -> None:
    _write(tmp_path / "repo" / ".claude" / "settings.json", content)
    assert harness.probe_settings_routes(tmp_path / "repo", RUN_SOURCES, {})


def test_managed_settings_are_always_checked(tmp_path: Path, _no_managed: Path) -> None:
    _write(_no_managed, ROUTE)
    (tmp_path / "repo").mkdir()
    found = harness.probe_settings_routes(tmp_path / "repo", RUN_SOURCES, {})
    assert found and found[0].startswith("managed settings")


def test_user_settings_are_checked_only_when_loaded(tmp_path: Path, _no_managed: Path) -> None:
    config = tmp_path / "config"
    _write(config / "settings.json", ROUTE)
    (tmp_path / "repo").mkdir()
    env = {"CLAUDE_CONFIG_DIR": str(config)}
    assert harness.probe_settings_routes(tmp_path / "repo", RUN_SOURCES, env) == []
    loaded = ["claude", "--setting-sources=user,project"]
    assert harness.probe_settings_routes(tmp_path / "repo", loaded, env) == [
        "user settings sets ANTHROPIC_BASE_URL"
    ]
    assert harness.probe_settings_routes(tmp_path / "repo", ["claude"], env)


def test_a_settings_argument_is_checked(tmp_path: Path, _no_managed: Path) -> None:
    (tmp_path / "repo").mkdir()
    as_json = [*RUN_SOURCES, "--settings", json.dumps(ROUTE)]
    assert harness.probe_settings_routes(tmp_path / "repo", as_json, {})
    as_file = [*RUN_SOURCES, "--settings", str(_write(tmp_path / "extra.json", ROUTE))]
    assert harness.probe_settings_routes(tmp_path / "repo", as_file, {})


def test_kill_falls_back_without_killpg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "killpg", raising=False)
    killed: list[bool] = []

    class Leader:
        pid = 999999

        def kill(self) -> None:
            killed.append(True)

    harness._kill_group(Leader())  # type: ignore[arg-type]
    assert killed == [True]


def test_every_settings_argument_is_checked(tmp_path: Path, _no_managed: Path) -> None:
    (tmp_path / "repo").mkdir()
    repeated = [*RUN_SOURCES, "--settings", "{}", "--settings", json.dumps(ROUTE)]
    assert harness.probe_settings_routes(tmp_path / "repo", repeated, {})
    missing = [*RUN_SOURCES, "--settings"]
    assert harness.probe_settings_routes(tmp_path / "repo", missing, {}) == [
        "--settings has no value"
    ]


@pytest.mark.parametrize("value", ["project, user", "project user", " user"])
def test_loosely_written_sources_still_load_user_settings(
    tmp_path: Path, _no_managed: Path, value: str
) -> None:
    config = tmp_path / "config"
    _write(config / "settings.json", ROUTE)
    (tmp_path / "repo").mkdir()
    command = ["claude", "--setting-sources", value]
    found = harness.probe_settings_routes(
        tmp_path / "repo", command, {"CLAUDE_CONFIG_DIR": str(config)}
    )
    assert found == ["user settings sets ANTHROPIC_BASE_URL"]


def test_user_settings_without_home_fail_closed(tmp_path: Path, _no_managed: Path) -> None:
    (tmp_path / "repo").mkdir()
    found = harness.probe_settings_routes(tmp_path / "repo", ["claude"], {})
    assert found and "neither CLAUDE_CONFIG_DIR nor HOME" in found[0]


def test_managed_drop_ins_are_checked(tmp_path: Path, _no_managed: Path) -> None:
    _write(_no_managed.with_name("managed-settings.d") / "10-gateway.json", ROUTE)
    (tmp_path / "repo").mkdir()
    found = harness.probe_settings_routes(tmp_path / "repo", RUN_SOURCES, {})
    assert found and "10-gateway.json" in found[0]


def test_windows_managed_settings_paths_are_listed() -> None:
    names = {str(path).replace("\\", "/") for path in harness.CLAUDE_MANAGED_SETTINGS}
    assert "C:/Program Files/ClaudeCode/managed-settings.json" in names


def test_a_relative_settings_file_resolves_from_the_fixture(
    tmp_path: Path, _no_managed: Path
) -> None:
    repo = tmp_path / "repo"
    _write(repo / "extra.json", ROUTE)
    found = harness.probe_settings_routes(repo, [*RUN_SOURCES, "--settings", "extra.json"], {})
    assert found == ["--settings file sets ANTHROPIC_BASE_URL"]
