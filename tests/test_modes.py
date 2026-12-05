"""Tests for the three ways of looking books up: --mode online, offline and dump.

Dump mode uses a local copy built from the tiny made-up dumps in tests/fixtures/dumps.
"""

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy import settings
from shelftidy.cli import Lookup, app
from shelftidy.dumps import build, find_dumps
from shelftidy.localdb import DB_NAME, LocalCopy
from shelftidy.openlibrary import Mode

FIXTURES = Path(__file__).parent / "fixtures" / "dumps"
LOCAL = "(from Open Library (local copy))"

runner = CliRunner()


def invoke(*args: str, answer: str | None = None, code: int = 0):
    result = runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})
    assert result.exit_code == code, result.output
    return result


@pytest.fixture
def copy_folder(tmp_path) -> Path:
    """A local copy, set up as the one Shelftidy uses."""
    folder = tmp_path / "OpenLibrary"
    build(find_dumps([FIXTURES]), folder)
    settings.set_local_copy_folder(folder)
    return folder


@pytest.fixture
def library(make_library) -> Path:
    return make_library("Garth Nix/Sabriel/01.mp3", "Garth Nix/Sabriel/02.mp3")


def test_dump_mode_looks_books_up_in_the_local_copy(library, copy_folder):
    result = invoke("scan", str(library), "--mode", "dump")
    assert f"Old Kingdom  {LOCAL}" in result.output
    assert f"Fantasy  {LOCAL}" in result.output


def test_dump_mode_says_when_the_copy_is_old(library, copy_folder):
    result = invoke("scan", str(library), "--mode", "dump")  # the fixtures are from 2026-01
    assert "Your local copy of Open Library is from 2026-01-31" in result.output
    assert "shelftidy dumps update" in result.output


def test_dump_mode_without_a_copy_stops_with_a_clear_message(library):
    result = invoke("scan", str(library), "--mode", "dump", code=1)
    assert "There's no local copy of Open Library yet" in result.output
    assert "shelftidy dumps download" in result.output
    assert "Sabriel" not in result.output  # stopped before scanning


def test_dump_mode_with_a_damaged_copy_carries_on_with_the_files(library, tmp_path):
    folder = tmp_path / "broken"
    folder.mkdir()
    (folder / DB_NAME).write_bytes(b"not a database" * 100)
    settings.set_local_copy_folder(folder)
    result = invoke("scan", str(library), "--mode", "dump")
    assert "The local copy of Open Library can't be read" in result.output
    assert result.output.count("can't be read") == 1
    assert "Sabriel" in result.output
    assert LOCAL not in result.output


def test_offline_mode_looks_nothing_up(library, copy_folder):
    result = invoke("scan", str(library), "--mode", "offline")
    assert "Open Library" not in result.output
    assert "Sabriel" in result.output


@pytest.mark.parametrize("args", [["--offline"], ["--mode", "OFFLINE"], ["--mode", "Offline"]])
def test_offline_can_be_written_other_ways(library, args):
    assert "Sabriel" in invoke("scan", str(library), *args).output


def test_online_is_the_default_and_has_the_old_flag_too(library):
    for args in ([], ["--online"], ["--mode", "online"], ["--online", "--mode", "online"]):
        assert "Sabriel" in invoke("scan", str(library), *args).output


@pytest.mark.parametrize(
    "args",
    [["--online", "--offline"], ["--mode", "dump", "--offline"], ["--mode", "offline", "--online"]],
)
def test_two_different_modes_are_refused(library, args):
    result = invoke("scan", str(library), *args, code=2)
    assert "Choose one way to look books up" in result.output


def test_an_unknown_mode_is_refused(library):
    assert invoke("scan", str(library), "--mode", "carrier-pigeon", code=2).exit_code == 2


def test_preview_and_organise_use_dump_mode(library, copy_folder, tmp_path):
    tidy = tmp_path / "tidy"
    preview = invoke(
        "preview", str(library), str(tidy), "--mode", "dump", "--template", "{series}/{title}"
    )
    assert "Old Kingdom" in preview.output
    invoke(
        "organise",
        str(library),
        str(tidy),
        "--mode",
        "dump",
        "--template",
        "{series}/{title}",
        "--no-open-log",
        answer="y\n",
    )
    assert (tidy / "Old Kingdom" / "Sabriel").is_dir()


def test_each_mode_remembers_books_separately(library, copy_folder):
    invoke("scan", str(library), "--mode", "dump")
    assert "remembered" in invoke("scan", str(library), "--mode", "dump").output
    assert "remembered" not in invoke("scan", str(library), "--mode", "offline").output
    assert "remembered" in invoke("scan", str(library), "--mode", "offline").output


def test_a_rebuilt_copy_means_books_are_looked_up_again(library, copy_folder):
    invoke("scan", str(library), "--mode", "dump")
    db = sqlite3.connect(copy_folder / DB_NAME)
    db.execute("UPDATE info SET value = '2099-01-01T00:00:00+00:00' WHERE name = 'built'")
    db.commit()
    db.close()
    result = invoke("scan", str(library), "--mode", "dump")
    assert "remembered" not in result.output
    assert LOCAL in result.output


def test_lookup_labels(copy_folder):
    copy = LocalCopy.open(copy_folder)
    assert Lookup(Mode.ONLINE).label == "online"
    assert Lookup(Mode.OFFLINE).label == "offline"
    assert Lookup(Mode.DUMP, copy).label == f"dump {copy.built}"
    copy.close()
