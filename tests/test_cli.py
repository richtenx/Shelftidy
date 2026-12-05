"""Tests for the command-line interface.

CliRunner runs the `shelftidy` command inside the test, the way it would run in
a terminal, and captures what it prints.
"""

from typer.testing import CliRunner

from shelftidy import __version__
from shelftidy.cli import app

runner = CliRunner()


def test_version_prints_version_number():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"shelftidy {__version__}"


def test_version_matches_pyproject():
    assert __version__ == "0.1.0"


def test_help_works():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Organise audiobook files" in result.output
