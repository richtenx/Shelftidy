"""Tests for `shelftidy preview`, the CSV export and the size display."""

import csv

import pytest
from typer.testing import CliRunner

from shelftidy.cli import app
from shelftidy.display import human_size
from shelftidy.export import write_plan_csv
from shelftidy.metadata import describe_books
from shelftidy.planner import make_plan
from shelftidy.presets import PRESETS
from shelftidy.scanner import scan

runner = CliRunner()


def preview(*args: str):
    # A wide terminal, so long paths aren't wrapped in the middle of a check.
    return runner.invoke(app, ["preview", *args], env={"COLUMNS": "200"})


def snapshot(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


# --- the command ---


def test_preview_shows_where_books_go(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3", "Andy Weir - The Martian.m4b")
    result = preview(str(root), str(tmp_path / "out"))
    assert result.exit_code == 0, result.output
    assert "Ready (2)" in result.output
    assert "Frank Herbert/Dune" in result.output
    assert "Andy Weir/The Martian" in result.output
    assert "2 books ready (2 files, 0 bytes)" in result.output
    assert "Nothing was changed" in result.output


def test_preview_changes_nothing(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3", "Andy Weir - The Martian.m4b")
    before = snapshot(tmp_path)
    preview(str(root), str(tmp_path / "out"))
    assert snapshot(tmp_path) == before  # not even the destination folder is made


def test_preview_lists_conflicts_with_the_reason(make_library):
    root = make_library("Frank Herbert - Dune/01.mp3", "Frank Herbert/Dune/notes.txt")
    result = preview(str(root), str(root))
    assert "Conflicts: these will be skipped (1)" in result.output
    assert "A folder called 'Dune' already exists there." in result.output
    assert "1 book skipped because of a conflict" in result.output


def test_preview_counts_books_already_in_place(make_library):
    root = make_library("Frank Herbert/Dune/01.mp3")
    result = preview(str(root), str(root))
    assert "0 books ready" in result.output
    assert "1 book already in the right place" in result.output


def test_preview_shows_scan_problems(make_library):
    root = make_library("Frank Herbert/Dune/01.mp3", "Frank Herbert/stray 01.mp3")
    result = preview(str(root), str(root))
    assert "Problems found while scanning" in result.output
    assert "stray 01.mp3" in result.output


def test_preview_with_a_preset(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3")
    result = preview(str(root), str(tmp_path / "out"), "--preset", "AUTHOR")
    assert result.exit_code == 0, result.output
    assert f"Layout: {PRESETS['author'].template}" in result.output


def test_preview_with_a_template(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3")
    result = preview(str(root), str(tmp_path / "out"), "--template", "{title} [by {author}]")
    assert "Dune by Frank Herbert" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--preset", "nope"], "No preset called 'nope'"),
        (["--template", "{tittle}"], "Problem with the template"),
        (["--preset", "author", "--template", "{title}"], "either --preset or --template"),
    ],
)
def test_preview_bad_layout_options(make_library, tmp_path, args, message):
    root = make_library("Frank Herbert - Dune/01.mp3")
    result = preview(str(root), str(tmp_path / "out"), *args)
    assert result.exit_code == 2
    assert message in result.output


def test_preview_source_must_be_a_folder(tmp_path):
    result = preview(str(tmp_path / "missing"), str(tmp_path))
    assert result.exit_code == 2
    assert "Not a folder" in result.output


def test_preview_destination_cant_be_a_file(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3")
    (tmp_path / "file.txt").write_text("hi")
    result = preview(str(root), str(tmp_path / "file.txt"))
    assert result.exit_code == 2


def test_preview_saves_a_csv(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3", "Andy Weir - The Martian.m4b")
    result = preview(str(root), str(tmp_path / "out"), "--csv", str(tmp_path / "plan.csv"))
    assert result.exit_code == 0, result.output
    assert "Saved the plan to" in result.output
    assert (tmp_path / "plan.csv").exists()


def test_preview_wont_overwrite_a_csv(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3")
    existing = tmp_path / "plan.csv"
    existing.write_text("keep me")
    result = preview(str(root), str(tmp_path / "out"), "--csv", str(existing))
    assert result.exit_code == 2
    assert existing.read_text() == "keep me"


# --- the CSV file ---


def make_test_plan(root, destination):
    books = describe_books(scan(root).books, root, lambda path: {})
    return make_plan(books, PRESETS["audiobookshelf"].template, destination)


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def test_csv_has_one_row_per_move(make_library, tmp_path):
    root = make_library("Brontë - Jane Eyre/01.mp3", "Andy Weir - The Martian.m4b")
    plan = make_test_plan(root, tmp_path / "out")
    assert write_plan_csv(plan, tmp_path / "plan.csv") == 2
    rows = read_csv(tmp_path / "plan.csv")
    assert rows[0] == {
        "status": "ready",
        "author": "Andy Weir",
        "title": "The Martian",
        "from": str(root / "Andy Weir - The Martian.m4b"),
        "to": str(tmp_path / "out" / "Andy Weir" / "The Martian" / "Andy Weir - The Martian.m4b"),
        "reason": "",
    }
    assert rows[1]["author"] == "Brontë"  # accents survive the round trip


def test_csv_includes_books_with_nothing_to_move(make_library, tmp_path):
    root = make_library("Frank Herbert/Dune/01.mp3")
    write_plan_csv(make_test_plan(root, root), tmp_path / "plan.csv")
    [row] = read_csv(tmp_path / "plan.csv")
    assert row["status"] == "in place"


def test_csv_starts_with_a_marker_excel_understands(make_library, tmp_path):
    root = make_library("Frank Herbert/Dune/01.mp3")
    write_plan_csv(make_test_plan(root, root), tmp_path / "plan.csv")
    assert (tmp_path / "plan.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_csv_never_overwrites(make_library, tmp_path):
    root = make_library("Frank Herbert/Dune/01.mp3")
    (tmp_path / "plan.csv").write_text("keep me")
    with pytest.raises(FileExistsError):
        write_plan_csv(make_test_plan(root, root), tmp_path / "plan.csv")
    assert (tmp_path / "plan.csv").read_text() == "keep me"


# --- sizes ---


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (1, "1 byte"),
        (1023, "1023 bytes"),
        (1536, "1.5 KB"),
        (5 * 1024**2, "5.0 MB"),
        (1021 * 1024**2, "1.0 GB"),  # not "1021.0 MB"
        (8 * 1024**3, "8.0 GB"),
        (3 * 1024**5, "3072.0 TB"),
    ],
)
def test_human_size(size, text):
    assert human_size(size) == text


def test_preview_warns_when_there_isnt_room_to_copy(make_library, tmp_path, monkeypatch):
    root = make_library("Andy Weir - The Martian.m4b")
    (root / "Andy Weir - The Martian.m4b").write_bytes(b"x" * 2048)
    monkeypatch.setattr("shelftidy.display.free_space", lambda folder: 1024)
    result = preview(str(root), str(tmp_path / "out"))
    assert "Copying needs 2.0 KB, but only 1.0 KB is free there." in result.output


def test_preview_no_space_warning_when_there_is_room(make_library, tmp_path, monkeypatch):
    root = make_library("Andy Weir - The Martian.m4b")
    monkeypatch.setattr("shelftidy.display.free_space", lambda folder: 10**12)
    assert "Copying needs" not in preview(str(root), str(tmp_path / "out")).output
