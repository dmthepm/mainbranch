from typer.testing import CliRunner

from mb import retiring
from mb.cli import app


def test_notice_names_only_retiring_commands():
    assert retiring.notice("status") is None
    assert retiring.notice("books") is None
    for command in retiring.RETIRING:
        note = retiring.notice(command)
        assert note is not None
        assert f"`mb {command}`" in note


def test_notice_goes_to_stderr_not_stdout():
    result = CliRunner().invoke(app, ["card", "--help"])
    assert result.exit_code == 0
    assert "being retired" in result.stderr
    assert "being retired" not in result.stdout


def test_kept_command_prints_no_notice():
    result = CliRunner().invoke(app, ["status", "--help"])
    assert result.exit_code == 0
    assert "being retired" not in result.stderr
