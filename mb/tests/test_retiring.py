from typer.testing import CliRunner

from mb import retiring
from mb.cli import app

runner = CliRunner()


def test_retiring_list_is_pinned():
    assert set(retiring.RETIRING) == {
        "agent up",
        "card",
        "dashboard",
        "pulse",
        "fleet",
        "automation",
        "machine update",
    }


def test_help_marks_each_retiring_command():
    for command in retiring.RETIRING:
        result = runner.invoke(app, [*command.split(), "--help"], terminal_width=400)
        assert result.exit_code == 0, command
        assert "Retiring:" in result.output, command


def test_kept_commands_are_not_marked():
    for command in ("status", "agent check", "role list", "connect", "start", "machine doctor"):
        result = runner.invoke(app, [*command.split(), "--help"], terminal_width=400)
        assert result.exit_code == 0, command
        assert "Retiring:" not in result.output, command
