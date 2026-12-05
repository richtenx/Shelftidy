"""Tests for undo.py, runlog.py and the `history` / `undo` commands.

Most tests do a real copy with the executor first, then undo it.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy.cli import app
from shelftidy.executor import PARTIAL_SUFFIX, execute
from shelftidy.metadata import describe_books
from shelftidy.planner import make_plan
from shelftidy.presets import PRESETS
from shelftidy.runlog import JsonLog, list_runs, read_log, read_run
from shelftidy.scanner import scan
from shelftidy.undo import UndoError, execute_undo, plan_undo

ABS = PRESETS["audiobookshelf"].template
BOOKS = ("Frank Herbert - Dune/01.mp3", "Frank Herbert - Dune/02.mp3", "Andy Weir - Martian.m4b")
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


def organise(root: Path, destination: Path):
    """Copy ``root`` into ``destination``; returns the run's RunInfo."""
    books = describe_books(scan(root).books, root, lambda path: {})
    result = execute(make_plan(books, ABS, destination), root)
    return read_run(result.log_path)


def snapshot(folder: Path, skip_shelftidy: bool = True) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): "<dir>" if p.is_dir() else p.read_text("utf-8")
        for p in sorted(folder.rglob("*"))
        if not (skip_shelftidy and ".shelftidy" in p.relative_to(folder).parts)
    }


def undo(run):
    return execute_undo(plan_undo(run))


# --- round trips: copy, undo, and everything is as before ---


def test_copy_then_undo_into_a_new_folder(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    run = organise(root, tmp_path / "out")
    result = undo(run)

    assert result.trashed == 3
    assert result.skipped == []
    after = snapshot(tmp_path)
    assert after == {**before, "out": "<dir>"}  # "out" stays: it holds the log and trash


def test_copies_go_to_the_trash_folder_not_deleted(library, tmp_path):
    root = library(*BOOKS)
    run = organise(root, tmp_path / "out")
    undo(run)
    trash = tmp_path / "out" / ".shelftidy" / "trash" / run.run_id
    assert snapshot(trash) == {
        "Andy Weir": "<dir>",
        "Andy Weir/Martian": "<dir>",
        "Andy Weir/Martian/Andy Weir - Martian.m4b": "Andy Weir - Martian.m4b",
        "Frank Herbert": "<dir>",
        "Frank Herbert/Dune": "<dir>",
        "Frank Herbert/Dune/01.mp3": "Frank Herbert - Dune/01.mp3",
        "Frank Herbert/Dune/02.mp3": "Frank Herbert - Dune/02.mp3",
    }


def test_copy_then_undo_inside_an_existing_library(library, tmp_path):
    # Folders and files that were already there are never touched.
    out = tmp_path / "out"
    (out / "Andy Weir").mkdir(parents=True)  # already there, and empty
    (out / "Frank Herbert" / "Notes").mkdir(parents=True)
    (out / "Frank Herbert" / "Notes" / "mine.txt").write_text("mine")
    before = snapshot(out)
    root = library(*BOOKS)
    undo(organise(root, out))
    assert snapshot(out) == before


def test_copy_then_undo_in_the_same_folder(library):
    root = library(*BOOKS)
    before = snapshot(root)
    undo(organise(root, root))
    assert snapshot(root) == before


# --- files that changed or went missing are left alone ---


def test_changed_copy_is_kept(library, tmp_path):
    root = library(*BOOKS)
    run = organise(root, tmp_path / "out")
    changed = tmp_path / "out/Frank Herbert/Dune/01.mp3"
    changed.write_text("my edits, which are longer")

    plan = plan_undo(run)
    assert [skip.path for skip in plan.skipped] == [changed]
    assert "changed since" in plan.skipped[0].reason
    result = execute_undo(plan)
    assert result.trashed == 2
    assert changed.read_text() == "my edits, which are longer"


def test_copy_with_a_new_date_counts_as_changed(library, tmp_path):
    import os

    root = library("Andy Weir - Martian.m4b")
    run = organise(root, tmp_path / "out")
    copy = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    os.utime(copy, ns=(0, copy.stat().st_mtime_ns + 10**9))  # same size, new date
    assert len(plan_undo(run).skipped) == 1


def test_copy_with_a_new_size_counts_as_changed(library, tmp_path):
    import os

    root = library("Andy Weir - Martian.m4b")
    run = organise(root, tmp_path / "out")
    copy = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    date = copy.stat().st_mtime_ns
    copy.write_text("a different length")
    os.utime(copy, ns=(date, date))  # same date as before
    assert len(plan_undo(run).skipped) == 1


def test_missing_copy_is_reported(library, tmp_path):
    root = library(*BOOKS)
    run = organise(root, tmp_path / "out")
    gone = tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b"
    gone.rename(tmp_path / "elsewhere.m4b")
    plan = plan_undo(run)
    assert [(s.path, s.reason) for s in plan.skipped] == [(gone, "It's no longer there.")]


def test_nothing_in_the_trash_is_overwritten(library, tmp_path):
    root = library("Andy Weir - Martian.m4b")
    run = organise(root, tmp_path / "out")
    in_trash = tmp_path / f"out/.shelftidy/trash/{run.run_id}/Andy Weir/Martian/x.m4b"
    in_trash.parent.mkdir(parents=True)
    in_trash.write_text("already here")
    plan = plan_undo(run)
    # point the copy at that trash file, as if the names clashed
    plan.to_trash[0] = type(plan.to_trash[0])(plan.to_trash[0].path, in_trash, 1)
    result = execute_undo(plan)
    assert result.trashed == 0
    assert "already in the trash" in result.skipped[0].reason
    assert in_trash.read_text() == "already here"
    assert (tmp_path / "out/Andy Weir/Martian/Andy Weir - Martian.m4b").exists()


# --- interruptions ---


def test_interrupted_undo_can_be_run_again(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    run = organise(root, tmp_path / "out")

    def crash(path):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute_undo(plan_undo(run), on_file=crash)  # stops after the first copy

    run = read_run(run.log_path)
    assert run.status == "undo interrupted"
    plan = plan_undo(run)
    assert plan.already_done == 1
    assert len(plan.to_trash) == 2
    execute_undo(plan)
    assert read_run(run.log_path).status == "undone"
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


def test_undo_an_interrupted_copy_run(library, tmp_path):
    root = library(*BOOKS)
    out = tmp_path / "out"

    def crash(path, size):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        books = describe_books(scan(root).books, root, lambda path: {})
        execute(make_plan(books, ABS, out), root, on_file=crash)
    # leave a half-copied file, as a crash in the middle of copying would
    [log_path] = (out / ".shelftidy/runs").iterdir()
    partial = out / "Frank Herbert/Dune" / f"02.mp3{PARTIAL_SUFFIX}"
    partial.parent.mkdir(parents=True, exist_ok=True)
    partial.write_text("half")
    with JsonLog(log_path, append=True) as log:
        log.write(type="mkdir", path=str(out / "Frank Herbert"))
        log.write(type="mkdir", path=str(out / "Frank Herbert/Dune"))

    run = read_run(log_path)
    assert run.status == "interrupted"
    undo(run)
    assert snapshot(out) == {}  # the copy and the half-copied file are both in the trash


def test_already_undone_run_is_refused(library, tmp_path):
    run = organise(library(*BOOKS), tmp_path / "out")
    undo(run)
    with pytest.raises(UndoError, match="already been undone"):
        plan_undo(read_run(run.log_path))


# --- run logs ---


def test_log_line_cut_short_by_a_crash_is_ignored(tmp_path):
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps({"type": "run"}) + '\n{"type": "co')
    assert read_log(path) == [{"type": "run"}]


def test_new_log_never_replaces_an_old_one(tmp_path):
    path = tmp_path / "run.jsonl"
    path.write_text("keep")
    with pytest.raises(FileExistsError), JsonLog(path):
        pass
    assert path.read_text() == "keep"


def test_list_runs_and_their_status(library, tmp_path):
    root = library(*BOOKS)
    out = tmp_path / "out"
    first = organise(root, out)
    undo(first)
    second = organise(root, out)
    (out / ".shelftidy/runs/notes.jsonl").write_text('{"type": "something else"}\n')

    runs = list_runs(out)
    assert [run.run_id for run in runs] == [first.run_id, second.run_id]
    assert [run.status for run in runs] == ["undone", "finished"]
    assert runs[1].files == 3
    assert runs[1].source == str(root)


def test_list_runs_with_no_runs(tmp_path):
    assert list_runs(tmp_path) == []


# --- the commands ---


def invoke(*args: str, answer: str | None = None):
    return runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})


def test_history_command(library, tmp_path):
    run = organise(library(*BOOKS), tmp_path / "out")
    result = invoke("history", str(tmp_path / "out"))
    assert result.exit_code == 0, result.output
    assert run.run_id in result.output
    assert "finished" in result.output


def test_history_with_no_runs(tmp_path):
    result = invoke("history", str(tmp_path))
    assert "No runs have been logged" in result.output


def test_undo_command_asks_first(library, tmp_path):
    run = organise(library(*BOOKS), tmp_path / "out")
    before = snapshot(tmp_path, skip_shelftidy=False)
    for answer in ("n\n", "\n", None):
        result = invoke("undo", str(tmp_path / "out"), answer=answer)
        assert "3 copies" in result.output
        assert snapshot(tmp_path, skip_shelftidy=False) == before
    assert read_run(run.log_path).status == "finished"


def test_undo_command_latest_run(library, tmp_path):
    root = library(*BOOKS)
    before = snapshot(tmp_path)
    organise(root, tmp_path / "out")
    result = invoke("undo", str(tmp_path / "out"), answer="y\n")
    assert result.exit_code == 0, result.output
    assert "Moved 3 copies to the trash folder" in result.output
    assert snapshot(tmp_path) == {**before, "out": "<dir>"}


def test_undo_command_named_run(library, tmp_path):
    root = library(*BOOKS)
    out = tmp_path / "out"
    first = organise(root, out)
    (out / "Andy Weir").rename(out / "Moved")  # so the second run copies Martian again
    second = organise(root, out)
    result = invoke("undo", str(out), first.run_id, answer="y\n")
    assert result.exit_code == 0, result.output
    assert read_run(first.log_path).status == "undone"
    assert read_run(second.log_path).status == "finished"


def test_undo_command_skips_runs_already_undone(library, tmp_path):
    root = library(*BOOKS)
    out = tmp_path / "out"
    first = organise(root, out)
    (out / "Andy Weir").rename(out / "Moved")
    second = organise(root, out)
    undo(second)
    result = invoke("undo", str(out), answer="y\n")  # the latest not yet undone: first
    assert f"Run {first.run_id} (" in result.output  # "(": not mistaken for "...-2"
    assert read_run(first.log_path).status == "undone"


def test_undo_command_unknown_run(library, tmp_path):
    organise(library(*BOOKS), tmp_path / "out")
    result = invoke("undo", str(tmp_path / "out"), "19990101-000000")
    assert result.exit_code == 1
    assert "No run called 19990101-000000" in result.output


def test_undo_command_no_runs(tmp_path):
    result = invoke("undo", str(tmp_path))
    assert result.exit_code == 1
    assert "No runs have been logged" in result.output


def test_undo_command_everything_already_undone(library, tmp_path):
    undo(organise(library(*BOOKS), tmp_path / "out"))
    result = invoke("undo", str(tmp_path / "out"))
    assert result.exit_code == 1
    assert "already been undone" in result.output


def test_undo_command_refuses_a_run_already_undone(library, tmp_path):
    run = organise(library(*BOOKS), tmp_path / "out")
    undo(run)
    result = invoke("undo", str(tmp_path / "out"), run.run_id)
    assert result.exit_code == 1
    assert "already been undone" in result.output


def test_undo_command_lists_files_it_keeps(library, tmp_path):
    organise(library(*BOOKS), tmp_path / "out")
    (tmp_path / "out/Frank Herbert/Dune/01.mp3").write_text("changed!!!!!!!!!!!!!!")
    result = invoke("undo", str(tmp_path / "out"), answer="y\n")
    assert "1 file will be left alone" in result.output
    assert "Frank Herbert/Dune/01.mp3: It has changed since" in result.output
