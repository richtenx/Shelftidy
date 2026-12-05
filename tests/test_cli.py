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


def test_presets_lists_every_preset_with_examples():
    result = runner.invoke(app, ["presets"])
    assert result.exit_code == 0
    for name in ["audiobookshelf (default)", "author", "author-series", "genre", "narrator"]:
        assert name in result.output
    # the [ ] in templates must be shown, not swallowed as colour codes
    assert "[{series}/]" in result.output
    assert "Frank Herbert/Dune/Vol 2 - 1969 - Dune Messiah {Scott Brick}" in result.output


def test_presets_tries_a_custom_template():
    result = runner.invoke(app, ["presets", "--template", "{genre}/[{series}/]{title}"])
    assert result.exit_code == 0
    assert "Science Fiction/Dune/Dune Messiah" in result.output
    assert "Science Fiction/Project Hail Mary" in result.output


def test_presets_explains_template_mistakes():
    result = runner.invoke(app, ["presets", "--template", "{autor}/{title}"])
    assert result.exit_code == 1
    assert "Did you mean {author}?" in result.output
