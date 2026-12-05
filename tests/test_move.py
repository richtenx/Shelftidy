"""Tests for moving (`organise --move`) and undoing moves.

The most important tests stop the program at each risky moment, the way a crash
or a pulled plug would, and then check that undo puts everything back.
"""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy.cli import app
from shelftidy.executor import PARTIAL_SUFFIX, execute
from shelftidy.metadata import describe_books
from shelftidy.planner import make_plan
from shelftidy.presets import PRESETS
from shelftidy.runlog import read_log, read_run
from shelftidy.scanner import scan
from shelftidy.undo import execute_undo, plan_undo

ABS = PRESETS["audiobookshelf"].template
BOOKS = (
    "Frank Herbert - Dune/01.mp3",
    "Frank Herbert - Dune/02.mp3",
    "Frank Herbert - Dune/cover.jpg",
    "Andy Weir - Martian.m4b",
)
runner = CliRunner()


@pytest.fixture
def library(tmp_path):
    """A small library whose files contain their own name."""

    def make(*relative_paths: str) -> Path:
        root = tmp_path / "library"
        root.mkdir(exist_ok=True)
        for relative in relative_paths:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(relative, encoding="utf-8")
        return root

    return make


@pytest.fixture
def other_drive(monkeypatch):
    """Pretend the destination is on another drive, so files are copied then removed."""
    monkeypatch.setattr("shelftidy.executor.same_drive", lambda a, b: False)


def move(root: Path, destination: Path, **options):
    books = describe_books(scan(root).books, root, lambda path: {})
    return execute(make_plan(books, ABS, destination), root, move=True, **options)


def snapshot(folder: Path) -> dict[str, str]:
    """{relative path: content}, folders as "<dir>"; the .shelftidy folder is left out."""
    return {
        p.relative_to(folder).as_posix(): "<dir>" if p.is_dir() else p.read_text("utf-8")
        for p in sorted(folder.rglob("*"))
        if ".shelftidy" not in p.relative_to(folder).parts
    }


def undo_latest(log_path: Path):
    return execute_undo(plan_undo(read_run(log_path)))


def the_log(destination: Path) -> Path:
    [log] = [p for p in (destination / ".shelftidy/runs").glob("*.jsonl") if "undo" not in p.name]
    return log


# --- moving ---


def test_move_puts_files_in_their_new_folders(library, tmp_path):
    root = library(*BOOKS)
    result = move(root, tmp_path / "out")
    assert result.files == 4
    assert snapshot(tmp_path / "out") == {
        "Andy Weir": "<dir>",
        "Andy Weir/Martian": "<dir>",
        "Andy Weir/Martian/Andy Weir - Martian.m4b": "Andy Weir - Martian.m4b",
        "Frank Herbert": "<dir>",
        "Frank Herbert/Dune": "<dir>",
        "Frank Herbert/Dune/01.mp3": "Frank Herbert - Dune/01.mp3",
        "Frank Herbert/Dune/02.mp3": "Frank Herbert - Dune/02.mp3",
        "Frank Herbert/Dune/cover.jpg": "Frank Herbert - Dune/cover.jpg",
    }
    assert snapshot(root) == {}  # emptied folders removed, but the library folder is kept
    assert root.is_dir()


def test_move_keeps_file_dates(library, tmp_path):
    root = library("Andy Weir - Martian.m4b")
    date = (root / "Andy Weir - Martian.m4b").stat().st_mtime_ns
    move(root, tmp_path / "out")
    assert (tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b").stat().st_mtime_ns == date


def test_folders_with_other_things_left_in_them_stay(library, tmp_path):
    root = library("Frank Herbert/Dune - book/01.mp3", "Frank Herbert/notes.txt")
    move(root, tmp_path / "out")
    assert snapshot(root) == {
        "Frank Herbert": "<dir>",
        "Frank Herbert/notes.txt": "Frank Herbert/notes.txt",
    }


def test_move_log(library, tmp_path):
    root = library(*BOOKS)
    result = move(root, tmp_path / "out")
    lines = read_log(result.log_path)
    assert lines[0]["mode"] == "move"
    moves = [line for line in lines if line["type"] == "move"]
    assert len(moves) == 4
    assert moves[0]["source"] == str(root / "Andy Weir - Martian.m4b")
    assert [line["path"] for line in lines if line["type"] == "rmdir"] == [
        str(root / "Frank Herbert - Dune")
    ]
    assert read_run(result.log_path).mode == "move"


def test_move_to_another_drive(library, tmp_path, other_drive):
    root = library(*BOOKS)
    result = move(root, tmp_path / "out")
    assert result.files == 4
    assert snapshot(root) == {}
    assert "Frank Herbert/Dune/02.mp3" in snapshot(tmp_path / "out")
    assert not list(tmp_path.rglob(f"*{PARTIAL_SUFFIX}"))


# --- move, then undo: everything back as it was ---


@pytest.mark.parametrize("drive", ["same drive", "other drive"])
def test_move_then_undo(library, tmp_path, monkeypatch, drive):
    if drive == "other drive":
        monkeypatch.setattr("shelftidy.executor.same_drive", lambda a, b: False)
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    result = move(root, tmp_path / "out")
    undone = undo_latest(result.log_path)
    assert undone.returned == 4
    assert undone.skipped == []
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


def test_move_then_undo_in_the_same_folder(library):
    root = library(*BOOKS)
    before = snapshot(root)
    result = move(root, root)
    assert snapshot(root) != before
    undo_latest(result.log_path)
    assert snapshot(root) == before


def test_move_then_undo_when_the_book_moves_into_its_own_folder(library, tmp_path):
    # "Andy Weir/" becomes "Andy Weir/The Martian/"
    root = library("Andy Weir/01.mp3", "Andy Weir/02.mp3")
    books = describe_books(
        scan(root).books, root, lambda p: {"album": "The Martian", "author": "Andy Weir"}
    )
    before = snapshot(root)
    result = execute(make_plan(books, ABS, root), root, move=True)
    assert sorted(snapshot(root)) == [
        "Andy Weir",
        "Andy Weir/The Martian",
        "Andy Weir/The Martian/01.mp3",
        "Andy Weir/The Martian/02.mp3",
    ]
    undo_latest(result.log_path)
    assert snapshot(root) == before


def test_changed_file_is_left_in_the_new_place(library, tmp_path):
    root = library(*BOOKS)
    result = move(root, tmp_path / "out")
    changed = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    changed.write_text("I edited the tags, so it's longer now")
    undone = undo_latest(result.log_path)
    assert undone.returned == 3
    assert "changed since it was moved" in undone.skipped[0].reason
    assert changed.exists()


def test_something_new_where_a_file_came_from_is_never_touched(library, tmp_path):
    root = library(*BOOKS)
    result = move(root, tmp_path / "out")
    newcomer = root / "Andy Weir - Martian.m4b"
    newcomer.write_text("a different file with the same name")
    undone = undo_latest(result.log_path)
    assert "Something different is now where it came from" in undone.skipped[0].reason
    assert newcomer.read_text() == "a different file with the same name"
    assert (tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b").exists()


def test_undoing_twice_is_refused_and_running_an_interrupted_undo_again_works(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    result = move(root, tmp_path / "out")

    def crash(path):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute_undo(plan_undo(read_run(result.log_path)), on_file=crash)
    assert read_run(result.log_path).status == "undo interrupted"
    plan = plan_undo(read_run(result.log_path))
    assert plan.already_done == 1
    execute_undo(plan)
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}
    assert read_run(result.log_path).status == "undone"


# --- crashes at every risky moment, then undo ---


def crash_on_call(number: int, real):
    """A stand-in for ``real`` that stops the program on its ``number``th call."""
    calls = []

    def fake(*args, **kwargs):
        calls.append(args)
        if len(calls) == number:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    return fake


def crash_then_undo(root: Path, destination: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        move(root, destination)
    assert read_run(the_log(destination)).status == "interrupted"
    undo_latest(the_log(destination))


def test_crash_between_logging_and_renaming(library, tmp_path, monkeypatch):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    import os

    monkeypatch.setattr("shelftidy.executor.os.rename", crash_on_call(3, os.rename))
    with pytest.raises(KeyboardInterrupt):
        move(root, tmp_path / "out")
    monkeypatch.undo()
    # the third file was logged but never moved
    assert sum(1 for line in read_log(the_log(tmp_path / "out")) if line["type"] == "move") == 3
    undo_latest(the_log(tmp_path / "out"))
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


def test_crash_while_copying_to_another_drive(library, tmp_path, monkeypatch, other_drive):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    real_copy = shutil.copy2

    def copy_then_crash(source, target):
        if Path(source).name == "02.mp3":
            Path(target).write_text("half")  # a half-written file is left behind
            raise KeyboardInterrupt
        return real_copy(source, target)

    monkeypatch.setattr("shelftidy.executor.shutil.copy2", copy_then_crash)
    with pytest.raises(KeyboardInterrupt):
        move(root, tmp_path / "out")
    monkeypatch.setattr("shelftidy.executor.shutil.copy2", real_copy)
    assert list(tmp_path.rglob(f"*{PARTIAL_SUFFIX}"))
    undo_latest(the_log(tmp_path / "out"))
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}  # the half file is in the trash


def test_crash_before_removing_the_original(library, tmp_path, monkeypatch, other_drive):
    # Copied to the other drive and logged, but the original wasn't removed yet.
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    monkeypatch.setattr(Path, "unlink", crash_on_call(2, Path.unlink))
    with pytest.raises(KeyboardInterrupt):
        move(root, tmp_path / "out")
    monkeypatch.undo()
    assert (root / "Frank Herbert - Dune/01.mp3").exists()  # the 2nd file: original still there
    assert (tmp_path / "out/Frank Herbert/Dune/01.mp3").exists()  # ...and its copy

    plan = plan_undo(read_run(the_log(tmp_path / "out")))
    assert len(plan.to_trash) == 1  # the extra copy
    assert len(plan.to_return) == 1  # the first file, which was fully moved
    execute_undo(plan)
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


@pytest.mark.parametrize("stop_after", [1, 2, 3])
def test_crash_after_some_files(library, tmp_path, stop_after):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    done = []

    def stop(path, size):
        done.append(path)
        if len(done) == stop_after:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        move(root, tmp_path / "out", on_file=stop)
    undo_latest(the_log(tmp_path / "out"))
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


# --- the commands ---


def invoke(*args: str, answer: str | None = None):
    return runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})


def test_organise_move_asks_first(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    result = invoke("organise", str(root), str(tmp_path / "out"), "--move", answer="n\n")
    assert "Move 2 books (4 files, " in result.output
    assert snapshot(tmp_path) == before


def test_organise_move(library, tmp_path):
    root = library(*BOOKS)
    result = invoke("organise", str(root), str(tmp_path / "out"), "--move", answer="y\n")
    assert result.exit_code == 0, result.output
    assert "Moved 2 books (4 files" in result.output
    assert "Your original files were not changed" not in result.output
    assert snapshot(root) == {}


def test_moving_on_one_drive_needs_no_free_space(library, tmp_path, monkeypatch):
    root = library(*BOOKS)
    monkeypatch.setattr("shelftidy.cli.free_space", lambda folder: 0)
    result = invoke("organise", str(root), str(tmp_path / "out"), "--move", answer="y\n")
    assert result.exit_code == 0, result.output
    assert "Not enough free space" not in result.output


def test_moving_to_another_drive_needs_free_space(library, tmp_path, monkeypatch):
    root = library(*BOOKS)
    monkeypatch.setattr("shelftidy.cli.free_space", lambda folder: 0)
    monkeypatch.setattr("shelftidy.cli.same_drive", lambda a, b: False)
    result = invoke("organise", str(root), str(tmp_path / "out"), "--move", answer="y\n")
    assert result.exit_code == 1
    assert "Not enough free space to move" in result.output


def test_moving_within_the_same_folder_gives_no_duplicate_warning(library):
    root = library(*BOOKS)
    result = invoke("organise", str(root), str(root), "--move", answer="n\n")
    assert "keeps the originals" not in result.output


def test_undo_command_puts_moved_files_back(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    invoke("organise", str(root), str(tmp_path / "out"), "--move", answer="y\n")
    history = invoke("history", str(tmp_path / "out"))
    assert "move" in history.output
    result = invoke("undo", str(tmp_path / "out"), answer="y\n")
    assert result.exit_code == 0, result.output
    assert "4 files moved from" in result.output
    assert "putting 4 files back where they were?" in result.output
    assert "Put 4 files back where they were." in result.output
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


@pytest.mark.parametrize("drive", ["same drive", "other drive"])
def test_move_file_never_overwrites(tmp_path, monkeypatch, drive):
    # Important on a Mac, where a plain rename would silently replace the file.
    from shelftidy.executor import move_file

    if drive == "other drive":
        monkeypatch.setattr("shelftidy.executor.same_drive", lambda a, b: False)
    source, target = tmp_path / "a.mp3", tmp_path / "b.mp3"
    source.write_text("new")
    target.write_text("old")
    logged = []
    with pytest.raises(FileExistsError):
        move_file(source, target, lambda **entry: logged.append(entry), "move")
    assert logged == []  # nothing recorded as moved
    assert source.read_text() == "new"
    assert target.read_text() == "old"
