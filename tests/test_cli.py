"""Tests for the command-line interface.

CliRunner runs the `shelftidy` command inside the test, the way it would run in
a terminal, and captures what it prints.
"""

import os
import subprocess
import sys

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


# --- shelftidy scan ---


def test_scan_shows_books_details_and_problems(make_library):
    root = make_library(
        "Frank Herbert/Dune/01.mp3",
        "Frank Herbert/Dune/02.mp3",
        "Herbert, Frank - Dune #2 - Dune Messiah [MP3]/01.mp3",
        "Mixed/book.m4b",
        "Mixed/extra.mp3",
    )
    result = runner.invoke(app, ["scan", str(root)])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Frank Herbert/Dune (2 files)" in out
    assert "Frank Herbert  (from parent folder)" in out
    assert "Herbert, Frank - Dune #2 - Dune Messiah [MP3] (1 file)" in out  # [MP3] still shown
    assert "Dune Messiah  (from folder name)" in out
    assert "Problems" in out and "Mixed" in out
    assert "Found 2 books and 1 problem." in out
    assert "Nothing was changed" in out


def test_scan_reports_books_without_an_author(make_library):
    root = make_library("Dune/01.mp3")
    result = runner.invoke(app, ["scan", str(root)])
    assert "author   unknown" in result.output
    assert '1 book has no author (would be filed under "Unknown Author")' in result.output


def test_scan_changes_nothing(make_library):
    root = make_library("Frank Herbert - Dune/01.mp3", "loose.mp3", "Mixed/a.m4b", "Mixed/b.mp3")
    before = sorted(p.as_posix() for p in root.rglob("*"))
    runner.invoke(app, ["scan", str(root)])
    assert sorted(p.as_posix() for p in root.rglob("*")) == before


def test_scan_empty_library(make_library):
    result = runner.invoke(app, ["scan", str(make_library())])
    assert result.exit_code == 0
    assert "Found 0 books and 0 problems." in result.output


def test_scan_something_that_is_not_a_folder(tmp_path):
    result = runner.invoke(app, ["scan", str(tmp_path / "nope")])
    assert result.exit_code == 2
    assert "Not a folder" in result.output


def test_scan_output_saved_to_a_file_handles_any_language(make_library):
    """Run the real command with its output going to a file (not the screen).

    On Windows this used to crash on names like 東野圭吾, because Python wrote the
    output in an old character set that can't hold them.
    """
    root = make_library("東野圭吾 - 容疑者Xの献身/01.mp3")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    finished = subprocess.run(
        [sys.executable, "-m", "shelftidy", "scan", str(root)],
        capture_output=True,
        env=env,
        check=False,
    )
    assert finished.returncode == 0, finished.stderr.decode("utf-8", "replace")
    assert "東野圭吾" in finished.stdout.decode("utf-8")
