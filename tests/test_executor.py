"""Tests for executor.py (copying) and the `shelftidy organise` command.

Files here have a little content (their own name), so copies can be checked.
"""

import errno
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy.cli import app
from shelftidy.executor import PARTIAL_SUFFIX, _copy_file, execute
from shelftidy.metadata import describe_books
from shelftidy.planner import make_plan
from shelftidy.presets import PRESETS
from shelftidy.scanner import scan

ABS = PRESETS["audiobookshelf"].template
runner = CliRunner()


@pytest.fixture
def library(tmp_path):
    """A small library whose files contain their own name."""

    def make(*relative_paths: str) -> Path:
        root = tmp_path / "library"
        for relative in relative_paths:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(relative, encoding="utf-8")
        return root

    return make


def plan_for(root: Path, destination: Path):
    books = describe_books(scan(root).books, root, lambda path: {})
    return make_plan(books, ABS, destination)


def snapshot(folder: Path) -> dict[str, str]:
    """{relative path: content} for every file, plus folders (content "<dir>")."""
    return {
        p.relative_to(folder).as_posix(): "<dir>" if p.is_dir() else p.read_text("utf-8")
        for p in sorted(folder.rglob("*"))
    }


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


TWO_BOOKS = (
    "Frank Herbert - Dune/01.mp3",
    "Frank Herbert - Dune/02.mp3",
    "Andy Weir - Martian.m4b",
)


# --- copying ---


def test_copies_books_into_their_new_folders(library, tmp_path):
    root = library(*TWO_BOOKS)
    out = tmp_path / "out"
    result = execute(plan_for(root, out), root)

    assert len(result.books_done) == 2
    assert result.files == 3
    assert result.errors == []
    copied = {k: v for k, v in snapshot(out).items() if not k.startswith(".shelftidy")}
    assert copied == {
        "Andy Weir": "<dir>",
        "Andy Weir/Martian": "<dir>",
        "Andy Weir/Martian/Andy Weir - Martian.m4b": "Andy Weir - Martian.m4b",
        "Frank Herbert": "<dir>",
        "Frank Herbert/Dune": "<dir>",
        "Frank Herbert/Dune/01.mp3": "Frank Herbert - Dune/01.mp3",
        "Frank Herbert/Dune/02.mp3": "Frank Herbert - Dune/02.mp3",
    }


def test_originals_are_left_alone(library, tmp_path):
    root = library(*TWO_BOOKS)
    before = snapshot(root)
    execute(plan_for(root, tmp_path / "out"), root)
    assert snapshot(root) == before


def test_copies_keep_the_file_dates(library, tmp_path):
    root = library("Andy Weir - Martian.m4b")
    original = root / "Andy Weir - Martian.m4b"
    execute(plan_for(root, tmp_path / "out"), root)
    copy = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    assert copy.stat().st_mtime_ns == original.stat().st_mtime_ns


def test_only_ready_books_are_copied(library, tmp_path):
    root = library(*TWO_BOOKS)
    (tmp_path / "out/Frank Herbert/Dune").mkdir(parents=True)  # a conflict for Dune
    plan = plan_for(root, tmp_path / "out")
    result = execute(plan, root)
    assert [b.book.get("title") for b in result.books_done] == ["Martian"]
    assert list((tmp_path / "out/Frank Herbert/Dune").iterdir()) == []


def test_copying_into_the_same_folder(library):
    root = library("Frank Herbert - Dune/01.mp3")
    execute(plan_for(root, root), root)
    assert (root / "Frank Herbert/Dune/01.mp3").read_text("utf-8") == "Frank Herbert - Dune/01.mp3"
    assert (root / "Frank Herbert - Dune/01.mp3").exists()  # the original stays


def test_organised_library_is_in_place_afterwards(library, tmp_path):
    # The tidy library, scanned again, needs nothing more (and the log folder is ignored).
    root = library(*TWO_BOOKS)
    out = tmp_path / "out"
    execute(plan_for(root, out), root)
    again = plan_for(out, out)
    assert [b.status for b in again.books] == ["in place", "in place"]


# --- the log ---


def test_log_records_every_step(library, tmp_path):
    root = library("Andy Weir - Martian.m4b")
    out = tmp_path / "out"
    result = execute(plan_for(root, out), root)

    assert result.log_path == out / ".shelftidy" / "runs" / f"{result.run_id}.jsonl"
    lines = read_log(result.log_path)
    assert [line["type"] for line in lines] == ["run", "mkdir", "mkdir", "mkdir", "copy", "end"]
    assert lines[0]["mode"] == "copy"
    assert lines[0]["source"] == str(root)
    assert [line["path"] for line in lines[1:4]] == [
        str(out),
        str(out / "Andy Weir"),
        str(out / "Andy Weir" / "Martian"),
    ]
    copy = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    assert lines[4] == {
        "type": "copy",
        "source": str(root / "Andy Weir - Martian.m4b"),
        "target": str(copy),
        "size": copy.stat().st_size,
        "mtime_ns": copy.stat().st_mtime_ns,
    }
    assert lines[5]["files"] == 1
    assert lines[5]["errors"] == 0


def test_folders_that_already_existed_are_not_logged(library, tmp_path):
    root = library("Andy Weir - Martian.m4b")
    (tmp_path / "out/Andy Weir").mkdir(parents=True)
    result = execute(plan_for(root, tmp_path / "out"), root)
    created = [line["path"] for line in read_log(result.log_path) if line["type"] == "mkdir"]
    assert created == [str(tmp_path / "out/Andy Weir/Martian")]


def test_log_is_saved_as_each_file_is_done(library, tmp_path):
    # Stop the program after the first file, as a crash would.
    root = library(*TWO_BOOKS)
    out = tmp_path / "out"

    def crash(path, size):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute(plan_for(root, out), root, on_file=crash)
    [log] = (out / ".shelftidy/runs").iterdir()
    types = [line["type"] for line in read_log(log)]
    assert types.count("copy") == 1  # the one file that was done is recorded
    assert "end" not in types


def test_each_run_gets_its_own_log(library, tmp_path):
    root = library("Andy Weir - Martian.m4b", "Frank Herbert - Dune/01.mp3")
    out = tmp_path / "out"
    first = execute(plan_for(root, out), root)
    (out / "Andy Weir").rename(out / "moved away")  # so there's something to copy again
    second = execute(plan_for(root, out), root)
    assert first.run_id != second.run_id
    assert first.log_path.exists() and second.log_path.exists()


# --- nothing is ever overwritten ---


def test_book_folder_that_appeared_since_the_preview_is_skipped(library, tmp_path):
    root = library(*TWO_BOOKS)
    plan = plan_for(root, tmp_path / "out")
    sneaky = tmp_path / "out/Frank Herbert/Dune/01.mp3"
    sneaky.parent.mkdir(parents=True)
    sneaky.write_text("mine")
    result = execute(plan, root)
    assert sneaky.read_text() == "mine"
    assert result.errors[0].message == "'Dune' appeared since the preview."
    assert [b.book.get("title") for b in result.books_done] == ["Martian"]


def test_copy_file_never_overwrites(tmp_path):
    source, target = tmp_path / "a.mp3", tmp_path / "b.mp3"
    source.write_text("new")
    target.write_text("old")
    with pytest.raises(FileExistsError):
        _copy_file(source, target)
    assert target.read_text() == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.mp3", "b.mp3"]


# --- when copying fails ---


def failing_copy(fail_on: str, error: OSError):
    real_copy = shutil.copy2

    def copy(source, target):
        if Path(source).name == fail_on:
            Path(target).write_text("half")  # a half-written file, as a real failure leaves
            raise error
        return real_copy(source, target)

    return copy


def test_a_failed_book_is_reported_and_the_rest_carry_on(library, tmp_path, monkeypatch):
    root = library(*TWO_BOOKS)
    error = PermissionError(errno.EACCES, "Permission denied", "02.mp3")
    monkeypatch.setattr("shelftidy.executor.shutil.copy2", failing_copy("02.mp3", error))
    result = execute(plan_for(root, tmp_path / "out"), root)

    assert [b.book.get("title") for b in result.books_done] == ["Martian"]
    assert result.errors[0].message == "Permission denied (02.mp3)"
    assert not list((tmp_path / "out").rglob(f"*{PARTIAL_SUFFIX}"))  # half copy tidied
    assert read_log(result.log_path)[-2]["type"] == "error"


def test_a_full_disk_stops_the_run(library, tmp_path, monkeypatch):
    root = library(*TWO_BOOKS)
    error = OSError(errno.ENOSPC, "No space left on device", "Andy Weir - Martian.m4b")
    monkeypatch.setattr(
        "shelftidy.executor.shutil.copy2", failing_copy("Andy Weir - Martian.m4b", error)
    )
    result = execute(plan_for(root, tmp_path / "out"), root)
    assert result.stopped_early == "The destination drive is full."
    assert result.books_done == []  # Dune comes after Martian, so it was never tried
    assert read_log(result.log_path)[-1]["stopped_early"] == "The destination drive is full."


# --- the organise command ---


def organise(*args: str, answer: str | None = None):
    return runner.invoke(app, ["organise", *args], input=answer, env={"COLUMNS": "200"})


def test_organise_asks_first_and_copies_on_yes(library, tmp_path):
    root = library(*TWO_BOOKS)
    result = organise(str(root), str(tmp_path / "out"), answer="y\n")
    assert result.exit_code == 0, result.output
    assert "Ready (2)" in result.output  # the preview is shown first
    assert "Copy 2 books (3 files, " in result.output
    assert "Copied 2 books (3 files" in result.output
    assert "was logged in" in result.output
    assert (tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b").exists()


@pytest.mark.parametrize("answer", ["n\n", "\n", None])  # no, just Enter, or nothing typed
def test_organise_changes_nothing_unless_you_say_yes(library, tmp_path, answer):
    root = library(*TWO_BOOKS)
    before = snapshot(tmp_path)
    organise(str(root), str(tmp_path / "out"), answer=answer)
    assert snapshot(tmp_path) == before


def test_organise_has_no_way_to_skip_the_question(library, tmp_path):
    root = library(*TWO_BOOKS)
    for flag in ("--yes", "-y", "--force"):
        assert organise(str(root), str(tmp_path / "out"), flag).exit_code == 2


def test_organise_with_nothing_to_do_doesnt_ask(library):
    root = library("Frank Herbert/Dune/01.mp3")
    result = organise(str(root), str(root))
    assert "Nothing to copy." in result.output
    assert "Copy " not in result.output


def test_organise_refuses_when_the_drive_is_too_full(library, tmp_path, monkeypatch):
    root = library(*TWO_BOOKS)
    monkeypatch.setattr("shelftidy.cli.free_space", lambda folder: 1)
    result = organise(str(root), str(tmp_path / "out"), answer="y\n")
    assert result.exit_code == 1
    assert "Not enough free space" in result.output
    assert not (tmp_path / "out").exists()


def test_organise_warns_about_copying_within_the_same_folder(library):
    root = library("Frank Herbert - Dune/01.mp3")
    result = organise(str(root), str(root), answer="n\n")
    assert "keeps the originals" in result.output


def test_organise_reports_failed_books(library, tmp_path, monkeypatch):
    root = library(*TWO_BOOKS)
    error = PermissionError(errno.EACCES, "Permission denied", "02.mp3")
    monkeypatch.setattr("shelftidy.executor.shutil.copy2", failing_copy("02.mp3", error))
    result = organise(str(root), str(tmp_path / "out"), answer="y\n")
    assert result.exit_code == 1
    assert "1 book could not be copied" in result.output
    assert "Dune: Permission denied (02.mp3)" in result.output


def test_american_spelling_works_too(library, tmp_path):
    root = library(*TWO_BOOKS)
    result = runner.invoke(app, ["organize", str(root), str(tmp_path / "out")], input="y\n")
    assert result.exit_code == 0, result.output
    assert (tmp_path / "out/Frank Herbert/Dune/01.mp3").exists()


# --- extra checks, added after breaking the code on purpose ---


def test_conflicting_books_are_never_tried(library, tmp_path):
    # Both would go to "Frank Herbert/Dune": a conflict only the plan knows about.
    root = library("Frank Herbert - Dune/01.mp3", "Frank Herbert - Dune (Unabridged)/01.mp3")
    plan = plan_for(root, tmp_path / "out")
    assert [b.status for b in plan.books] == ["conflict", "conflict"]
    result = execute(plan, root)
    assert result.errors == []
    assert result.files == 0
    assert not (tmp_path / "out/Frank Herbert").exists()


def test_existing_target_isnt_even_copied(tmp_path, monkeypatch):
    # Checked before copying, so a big file isn't copied for nothing.
    source, target = tmp_path / "a.mp3", tmp_path / "b.mp3"
    source.write_text("new")
    target.write_text("old")
    copies = []
    monkeypatch.setattr("shelftidy.executor.shutil.copy2", lambda *args: copies.append(args))
    with pytest.raises(FileExistsError):
        _copy_file(source, target)
    assert copies == []


def test_each_log_line_is_forced_onto_the_disk(library, tmp_path, monkeypatch):
    root = library("Andy Weir - Martian.m4b")
    synced = []
    real_fsync = __import__("os").fsync
    monkeypatch.setattr(
        "shelftidy.executor.os.fsync", lambda fd: (synced.append(fd), real_fsync(fd))
    )
    result = execute(plan_for(root, tmp_path / "out"), root)
    assert len(synced) == len(read_log(result.log_path))
