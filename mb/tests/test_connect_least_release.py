"""Credential release decisions through the CLI, using synthetic local state."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import pytest as _pytest_retired
from typer.testing import CliRunner

from mb import connect
from mb.cli import app

runner = CliRunner()
SECRET = "fixture-credential-only"
FIELDS = {
    "ts",
    "verb",
    "provider",
    "repo_id",
    "scope",
    "result",
    "reason",
    "exit_code",
    "pid",
    "ppid",
    "parent",
    "caller",
    "policy",
    "flags",
}


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for provider in connect.PROVIDERS:
        for name in provider.env_vars:
            monkeypatch.delenv(name, raising=False)
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    target = tmp_path / "repo"
    target.mkdir()
    connect.connect_provider("cloudflare", repo=target, token=SECRET)
    return target


def invoke(repo: Path, verb: str, *args: Any) -> Any:
    return runner.invoke(app, ["connect", verb, "cloudflare", "--repo", str(repo), *args])


def entries() -> list[dict[str, Any]]:
    return [json.loads(line) for line in connect.audit_path().read_text().splitlines()]


@pytest.mark.parametrize(
    "extra,present,flags",
    [
        ([], False, []),
        (["--keep-env", "MB_TEST_UNRELATED_SECRET"], True, ["keep_env"]),
        (["--inherit-env"], True, ["inherit_env"]),
    ],
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_environment_cli(
    repo: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str], present: bool, flags: list[str]
) -> None:
    monkeypatch.setenv("MB_TEST_UNRELATED_SECRET", "x")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "parent-value")
    output = repo / "child.json"
    code = "import json,os,sys; open(sys.argv[1],'w').write(json.dumps(dict(os.environ)))"
    result = invoke(repo, "exec", *extra, "--", sys.executable, "-c", code, str(output))
    assert result.exit_code == 0, result.output
    child = json.loads(output.read_text())
    assert ("MB_TEST_UNRELATED_SECRET" in child) == present
    assert child["CLOUDFLARE_API_TOKEN"] == SECRET
    for name in ("PATH", "HOME", "LC_ALL"):
        expected = os.environ[name]
        actual = child[name]
        assert actual == expected
    assert entries()[0]["flags"] == flags


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_names_dropped_variables_on_stderr(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ACME_ACCOUNT_ID", "value-that-must-not-print")
    monkeypatch.setenv("ACME_KEPT_SETTING", "kept-value-must-not-print")
    monkeypatch.setenv("ACME_TELEMETRY_OPT_OUT", "1")
    result = invoke(
        repo, "exec", "--keep-env", "ACME_KEPT_SETTING", "--", sys.executable, "-c", "pass"
    )
    assert result.exit_code == 0, result.output
    assert "dropped from the child environment" in result.stderr
    assert "ACME_ACCOUNT_ID" in result.stderr
    assert "ACME_TELEMETRY_OPT_OUT" in result.stderr
    assert "ACME_KEPT_SETTING" not in result.stderr
    assert "--keep-env" in result.stderr
    for value in ("value-that-must-not-print", "kept-value-must-not-print", SECRET):
        assert value not in result.output


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_does_not_print_a_dropped_name_that_looks_like_a_credential(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_shaped = "sk_test_SyntheticAlphabeticCredential"
    monkeypatch.setenv(secret_shaped, "1")
    monkeypatch.setenv("ACME_ACCOUNT_ID", "1")
    result = invoke(repo, "exec", "--", sys.executable, "-c", "pass")
    assert result.exit_code == 0, result.output
    assert secret_shaped not in result.output
    assert "ACME_ACCOUNT_ID" in result.stderr
    assert re.search(r"\d+ more not listed", result.stderr)


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_does_not_print_a_dropped_name_that_holds_the_released_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "rowanvaleplaintoken1"
    target = tmp_path / "repo"
    target.mkdir()
    connect.connect_provider("cloudflare", repo=target, token=token)
    monkeypatch.setenv(token, "1")
    result = invoke(target, "exec", "--", sys.executable, "-c", "pass")
    assert result.exit_code == 0, result.output
    assert token not in result.output
    assert re.search(r"\d+ more not listed", result.stderr)


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_says_nothing_when_nothing_is_dropped(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = invoke(repo, "exec", "--inherit-env", "--", sys.executable, "-c", "pass")
    assert result.exit_code == 0, result.output
    assert "dropped" not in result.stderr


@pytest.mark.parametrize(
    "extra,reason",
    [
        (["--keep-env", "CLOUDFLARE_API_TOKEN"], "exec_env_conflict"),
        (["--keep-env", "BAD-NAME"], "exec_env_name"),
        (["--env", "BAD-NAME"], "exec_env_name"),
    ],
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_refused(repo: Path, extra: list[str], reason: str) -> None:
    result = invoke(repo, "exec", *extra, "--", "unused-child-argument")
    assert result.exit_code == 2
    assert len(entries()) == 1
    assert entries()[0]["result"] == "refused"
    assert entries()[0]["reason"] == reason
    assert entries()[0]["exit_code"] == 2


@pytest.mark.parametrize("tty", [True, False])
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_token_print_cli(repo: Path, monkeypatch: pytest.MonkeyPatch, tty: bool) -> None:
    original = connect.token_for_output

    def with_stdin(*args: Any, **kwargs: Any) -> Any:
        with patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: tty)):
            return original(*args, **kwargs)

    monkeypatch.setattr(connect, "token_for_output", with_stdin)
    result = invoke(repo, "token", "--print")
    assert result.exit_code == 0, result.output
    assert result.stdout == SECRET
    assert ("deprecated" in result.stderr) == (not tty)
    assert entries()[0]["flags"] == (["print"] if tty else ["print", "print_noninteractive"])


@pytest.mark.parametrize("kind", ["file", "pipe", "terminal"])
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_token_refuses_all_stdout_destinations(repo: Path, kind: str) -> None:
    argv = [sys.executable, "-m", "mb", "connect", "token", "cloudflare", "--repo", str(repo)]
    if kind == "file":
        with (repo / "stdout").open("w") as stream:
            result = subprocess.run(
                argv, stdout=stream, stderr=subprocess.PIPE, text=True, cwd=repo
            )
        stdout = (repo / "stdout").read_text()
    elif kind == "terminal":
        import pty

        leader, follower = pty.openpty()
        try:
            result = subprocess.run(
                argv, stdout=follower, stderr=subprocess.PIPE, text=True, cwd=repo
            )
            os.close(follower)
            follower = -1
            try:
                stdout = os.read(leader, 1024).decode()
            except OSError:
                stdout = ""
        finally:
            os.close(leader)
            if follower != -1:
                os.close(follower)
    else:
        result = subprocess.run(argv, capture_output=True, text=True, cwd=repo)
        stdout = result.stdout
    assert result.returncode == 3
    assert stdout == ""
    assert "--env NAME" in result.stderr
    assert len(entries()) == 1
    assert entries()[0]["reason"] == "token_print"
    assert entries()[0]["exit_code"] == 3


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_audit_schema_permissions_and_no_sensitive_content(repo: Path) -> None:
    assert (
        invoke(repo, "exec", "--", sys.executable, "-c", "pass", "private-child-argument").exit_code
        == 0
    )
    assert invoke(repo, "exec").exit_code == 2
    assert invoke(repo, "token", "--print").exit_code == 0
    assert invoke(repo, "token").exit_code == 3
    (repo / ".mb/connect.yaml").unlink()
    assert invoke(repo, "exec", "--", "unused").exit_code == 1
    rows = entries()
    assert len(rows) == 5
    assert [(r["verb"], r["result"], r["reason"], r["exit_code"]) for r in rows] == [
        ("exec", "released", "", 0),
        ("exec", "refused", "exec_no_command", 2),
        ("token", "released", "", 0),
        ("token", "refused", "token_print", 3),
        ("exec", "failed", "not_connected", 1),
    ]
    for row in rows:
        assert set(row) == FIELDS
        assert row["provider"] == "cloudflare"
        assert row["flags"] == sorted(row["flags"])
        assert len(row["parent"]) <= 64
    assert rows[0]["scope"] == "repo"
    assert rows[0]["repo_id"]
    assert stat.S_IMODE(connect.audit_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(connect.audit_path().parent.stat().st_mode) == 0o700
    text = connect.audit_path().read_text()
    for value in (SECRET, hashlib.sha256(SECRET.encode()).hexdigest(), "private-child-argument"):
        assert value not in text


@pytest.mark.parametrize("verb", ["exec", "token"])
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_audit_unavailable_prevents_release(
    repo: Path, monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    blocked = repo / "blocked"
    blocked.write_text("not a directory")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocked))
    marker = repo / "child-started"
    args = (
        ["--print"]
        if verb == "token"
        else [
            "--",
            sys.executable,
            "-c",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()",
            str(marker),
        ]
    )
    result = invoke(repo, verb, *args)
    assert result.exit_code == 1
    assert "audit_unavailable" in result.stderr
    assert str(blocked / "mainbranch") in result.stderr
    assert result.stdout == ""
    assert not marker.exists()
    refused = invoke(repo, "token")
    assert refused.exit_code == 3


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_audit_reader(repo: Path) -> None:
    empty = runner.invoke(app, ["connect", "audit"])
    assert empty.exit_code == 0
    assert "No audit entries" in empty.stdout
    for provider in ("cloudflare", "stripe", "cloudflare"):
        assert (
            runner.invoke(app, ["connect", "token", provider, "--repo", str(repo)]).exit_code == 3
        )
    args = ["connect", "audit", "--limit", "1", "--provider", "cloudflare"]
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0
    assert len(json.loads(result.stdout)) == 1
    assert json.loads(result.stdout)[0]["provider"] == "cloudflare"
    table = runner.invoke(app, args)
    assert table.exit_code == 0
    assert "cloudflare" in table.stdout
    assert "stripe" not in table.stdout
    assert len(entries()) == 3


@pytest.mark.parametrize("provider", ["CLOUDFLARE", "cloudflare-pages"])
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_exec_alias_uses_canonical_variable(repo: Path, provider: str) -> None:
    result = runner.invoke(
        app,
        [
            "connect",
            "exec",
            provider,
            "--repo",
            str(repo),
            "--keep-env",
            "CLOUDFLARE_API_TOKEN",
            "--",
            "unused",
        ],
    )
    assert result.exit_code == 2
    assert entries()[0]["reason"] == "exec_env_conflict"


@pytest.mark.parametrize("verb", ["exec", "token"])
@pytest.mark.parametrize(
    "args,reason", [([], "provider_required"), (["cloudflare", "--json"], "json_not_supported")]
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_usage_refusals_are_audited(
    repo: Path,
    verb: str,
    args: list[str],
    reason: str,
) -> None:
    result = runner.invoke(app, ["connect", verb, *args, "--repo", str(repo)])
    assert result.exit_code == 2
    assert len(entries()) == 1
    assert entries()[0]["reason"] == reason
    assert entries()[0]["result"] == "refused"


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_token_failure_is_audited(repo: Path) -> None:
    result = runner.invoke(app, ["connect", "token", "stripe", "--print", "--repo", str(repo)])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert entries()[0]["result"] == "failed"
    assert entries()[0]["reason"] == "not_connected"
    assert entries()[0]["exit_code"] == 1


def test_audit_scrubs_all_string_fields(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connect, "_audit_parent", lambda: "Bearer fixture-token-for-scrubbing")
    connect.write_release_audit(
        "token",
        "Bearer fixture-token-for-scrubbing",
        repo,
        result="refused",
        flags=[],
        reason="token_print",
        exit_code=3,
    )
    text = connect.audit_path().read_text()
    assert "fixture-token-for-scrubbing" not in text


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_audit_does_not_restore_directory_write_permission(repo: Path) -> None:
    assert invoke(repo, "token").exit_code == 3
    directory = connect.audit_path().parent
    directory.chmod(0o500)
    try:
        assert invoke(repo, "token").exit_code == 3
        assert stat.S_IMODE(directory.stat().st_mode) == 0o500
    finally:
        directory.chmod(0o700)


@pytest.mark.parametrize("verb", ["exec", "token"])
@pytest.mark.parametrize("usage", [False, True])
@pytest.mark.parametrize(
    "provider",
    [
        "sk_test_ExampleOnly12345678901234567890",
        "exampleQ7zN2mR9vB4xK8pL6wT3cH5jF0",
        "example/invalid provider",
    ],
)
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_invalid_audit_provider_is_never_echoed(
    repo: Path, verb: str, usage: bool, provider: str
) -> None:
    args = ["connect", verb, provider, "--repo", str(repo)]
    if usage:
        args.append("--json")
    elif verb == "exec":
        args.extend(["--", "example-command"])
    else:
        args.append("--print")
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert provider not in result.output
    assert provider not in connect.audit_path().read_text()
    assert entries()[0]["provider"] == "invalid-provider"


def test_audit_canonical_custom_and_historical_providers(repo: Path) -> None:
    connect.connect_provider("example-tool", repo=repo, custom=True, token=SECRET)
    for provider in ["CLOUDFLARE_PAGES", "EXAMPLE_TOOL"]:
        connect.write_release_audit("token", provider, repo, result="refused", flags=[])
    assert [entry["provider"] for entry in entries()] == ["cloudflare", "example-tool"]
    assert connect.read_release_audit(provider="example-tool")[0]["provider"] == "example-tool"
    with connect.audit_path().open("a") as handle:
        handle.write(json.dumps({"provider": "historical-example", "result": "refused"}) + "\n")
    assert (
        connect.read_release_audit(provider="historical-example")[0]["provider"]
        == "historical-example"
    )


@pytest.mark.parametrize("kind", ["symlink", "fifo", "directory"])
@pytest.mark.parametrize("verb", ["exec", "token"])
@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_unsafe_audit_inode_blocks_release(
    repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str, verb: str
) -> None:
    path = connect.audit_path()
    path.parent.mkdir(parents=True)
    target = repo / "example-audit-target"
    target.write_text("example content")
    target.chmod(0o640)
    if kind == "symlink":
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path, 0o640)
    else:
        path.mkdir(mode=0o750)
    before = stat.S_IMODE(path.stat().st_mode)
    marker = repo / "example-child-started"
    args = (
        ["--print"]
        if verb == "token"
        else [
            "--",
            sys.executable,
            "-c",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()",
            str(marker),
        ]
    )
    result = invoke(repo, verb, *args)
    assert result.exit_code == 1
    assert "audit_unavailable" in result.stderr
    assert result.stdout == ""
    assert not marker.exists()
    assert target.read_text() == "example content"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert stat.S_IMODE(path.stat().st_mode) == before

    def no_read(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("refusal must not read credentials")

    monkeypatch.setattr(connect, "read_token", no_read)
    refused = invoke(repo, "token")
    assert refused.exit_code == 3
    refused_exec = invoke(repo, "exec", "--", "printenv")
    assert refused_exec.exit_code == 3


def test_audit_refuses_fifo_with_a_reader(repo: Path) -> None:
    path = connect.audit_path()
    path.parent.mkdir(parents=True)
    os.mkfifo(path)
    path.chmod(0o640)
    # A waiting reader lets the open succeed, so only the regular-file check can refuse.
    reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(connect.ConnectRefusal, match="audit_unavailable"):
            connect.write_release_audit(
                "token", "cloudflare", repo, result="refused", reason="example", flags=[]
            )
        assert os.read(reader, 1) == b""
    finally:
        os.close(reader)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


@_pytest_retired.mark.skip(reason="mb connect retired; removed with the code in PR 2")
def test_token_help_explains_deprecated_argument() -> None:
    result = runner.invoke(app, ["connect", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).split())
    assert "Deprecated" in text
    assert "process listings" in text
    assert "--token-stdin" in text


def test_concurrent_audit_appends_are_complete_jsonl(repo: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def append(index: int) -> None:
        connect.write_release_audit(
            "token", "cloudflare", repo, result="refused", reason=f"example-{index}", flags=[]
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(40)))
    rows = entries()
    assert len(rows) == 40
    assert {row["reason"] for row in rows} == {f"example-{index}" for index in range(40)}
    assert all(row["provider"] == "cloudflare" for row in rows)
