"""Tests for change logs (changelog.py) and the `shelftidy log` command.

conftest.py stops Notepad from really opening: the ``no_text_editor`` fixture
records what would have been opened.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy import changelog
from shelftidy.changelog import change_log_path, open_in_text_editor, render, write_change_log
from shelftidy.cli import app

runner = CliRunner()


def invoke(*args: str, answer: str | None = None):
    return runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})


@pytest.fixture
def library(make_library):
    return make_library(
        "Frank Herbert - Dune 02 - Dune Messiah/01.mp3",
        "Frank Herbert - Dune 02 - Dune Messiah/02.mp3",
        "Garth Nix - Sabriel.m4b",
    )


def organise(source: Path, destination: Path, *options: str):
    result = invoke("organise", str(source), str(destination), "--offline", *options, answer="y\n")
    assert result.exit_code == 0, result.output
    return result


def the_change_log(destination: Path) -> Path:
    [path] = (destination / ".shelftidy/runs").glob("*.txt")
    return path


# --- organise writes and opens it ---


def test_organise_writes_a_change_log(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    result = organise(library, out)
    path = the_change_log(out)
    text = path.read_text(encoding="utf-8")
    assert "The change log is in" in result.output
    assert "copied 3 files" in text
    assert f"From:       {library}" in text
    assert f"To:         {out}" in text
    assert "Status:     Finished" in text
    assert str(Path("Frank Herbert/Dune/Vol 2 - Dune Messiah")) in text
    assert "New folders (2)" in text
    dune = str(Path("Frank Herbert/Dune/Vol 2 - Dune Messiah"))
    assert f"{dune}   (2 files, 0 bytes)" in text
    # every file kept its name and came from one folder: that folder is given once
    from_dune = "    from: Frank Herbert - Dune 02 - Dune Messiah\n      01.mp3\n      02.mp3"
    assert f"{dune}\n{from_dune}" in text
    assert "    from: (the top of library)\n      Garth Nix - Sabriel.m4b" in text
    assert f'shelftidy undo "{out}" {path.stem}' in text
    assert no_text_editor == [[*no_text_editor[0][:-1], str(path)]]  # opened once


def test_change_log_sits_next_to_the_run_log(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out)
    [run_log] = (out / ".shelftidy/runs").glob("*.jsonl")
    assert the_change_log(out) == change_log_path(run_log)
    assert change_log_path(Path("runs/20261205-090858.jsonl")) == Path("runs/20261205-090858.txt")


def test_no_open_log_saves_it_without_opening(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    assert the_change_log(out).exists()
    assert no_text_editor == []


def test_move_lists_the_folders_it_emptied(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out, "--move")
    text = the_change_log(out).read_text(encoding="utf-8")
    assert "moved 3 files" in text
    assert "Left empty by the move, so removed: 1" in text
    assert "    Frank Herbert - Dune 02 - Dune Messiah" in text


def test_copy_doesnt_mention_removed_folders(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out)
    assert "removed" not in the_change_log(out).read_text(encoding="utf-8")


# --- undo adds to it ---


def test_undo_adds_an_undone_section(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    result = invoke("undo", str(out), answer="y\n")
    assert result.exit_code == 0, result.output
    text = the_change_log(out).read_text(encoding="utf-8")
    assert "Status:     Finished; UNDONE" in text
    assert "\nUndone\n" in text
    assert "Copies moved to the trash folder: 3" in text
    assert str(out / ".shelftidy" / "trash" / the_change_log(out).stem) in text
    assert len(no_text_editor) == 1


def test_undo_of_a_move_says_files_were_put_back(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out, "--move", "--no-open-log")
    invoke("undo", str(out), "--no-open-log", answer="y\n")
    text = the_change_log(out).read_text(encoding="utf-8")
    assert "Put back where they were: 3 files" in text


def test_undo_lists_copies_it_left_alone(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    changed = out / "Garth Nix/Sabriel/Garth Nix - Sabriel.m4b"
    changed.write_bytes(b"changed since")
    invoke("undo", str(out), "--no-open-log", answer="y\n")
    text = the_change_log(out).read_text(encoding="utf-8")
    assert "Left where they are (1):" in text
    assert str(Path("Garth Nix/Sabriel/Garth Nix - Sabriel.m4b")) in text


def test_undo_not_confirmed_writes_nothing(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    before = the_change_log(out).read_text(encoding="utf-8")
    invoke("undo", str(out), answer="n\n")
    assert the_change_log(out).read_text(encoding="utf-8") == before
    assert no_text_editor == []


# --- runs that went wrong ---


def run_log(*entries):
    return [
        {"type": "run", "run_id": "R", "mode": "copy", "source": "S", "destination": "D"},
        *entries,
    ]


def test_interrupted_run():
    text = render(run_log({"type": "copy", "source": "S/a.mp3", "target": "D/A/a.mp3"}), [])
    assert "INTERRUPTED" in text
    assert "Finished:   (interrupted)" in text
    assert "a.mp3" in text


def test_problems_are_listed():
    entries = run_log(
        {"type": "error", "book": "Dune Messiah", "path": "x", "message": "Disk full"},
        {"type": "end", "finished": "2026-12-05T09:08:59+00:00"},
    )
    text = render(entries, [])
    assert "Finished with 1 problem" in text
    assert "Problems (1)" in text
    assert "Dune Messiah\n    Disk full" in text


def test_interrupted_undo():
    undo = [{"type": "undo", "run_id": "R", "started": "2026-12-05T09:10:00+00:00"}]
    text = render(run_log({"type": "end"}), undo)
    assert "undo was INTERRUPTED" in text
    assert "Undo (INTERRUPTED" in text


def test_times_are_shown_in_local_time():
    entries = run_log({"type": "end", "finished": "2026-12-05T09:08:59+00:00"})
    entries[0]["started"] = "2026-12-05T09:08:58+00:00"
    text = render(entries, [])
    assert "+00:00" not in text
    assert "2026-12-0" in text  # local date (may differ by a day from UTC)


def test_nothing_done():
    assert "(none)" in render(run_log({"type": "end"}), [])


def test_rewriting_keeps_it_up_to_date(tmp_path):
    log = tmp_path / "R.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in run_log()) + "\n", encoding="utf-8")
    assert "INTERRUPTED" in write_change_log(log).read_text(encoding="utf-8")
    with open(log, "a", encoding="utf-8") as file:
        file.write(json.dumps({"type": "end"}) + "\n")
    assert "INTERRUPTED" not in write_change_log(log).read_text(encoding="utf-8")


# --- shelftidy log ---


def test_log_command_opens_the_latest_run(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    (library / "Andy Weir - The Martian.m4b").write_bytes(b"")
    organise(library, out, "--no-open-log")
    runs = sorted((out / ".shelftidy/runs").glob("*.txt"), key=lambda p: p.stem)
    runs[-1].unlink()  # `log` writes it again if it's missing
    result = invoke("log", str(out))
    assert result.exit_code == 0, result.output
    assert no_text_editor[-1][-1] == str(runs[-1])
    assert runs[-1].exists()


def test_log_command_for_a_particular_run(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    run_id = the_change_log(out).stem
    result = invoke("log", str(out), run_id)
    assert result.exit_code == 0, result.output
    assert no_text_editor[-1][-1] == str(the_change_log(out))


def test_log_command_shows_undone_runs_too(library, tmp_path, no_text_editor):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    invoke("undo", str(out), "--no-open-log", answer="y\n")
    assert invoke("log", str(out)).exit_code == 0
    assert no_text_editor[-1][-1] == str(the_change_log(out))


def test_log_command_with_no_runs(tmp_path):
    result = invoke("log", str(tmp_path))
    assert result.exit_code == 1
    assert "No runs have been logged" in result.output


def test_log_command_with_an_unknown_run(library, tmp_path):
    out = tmp_path / "out"
    organise(library, out, "--no-open-log")
    result = invoke("log", str(out), "20990101-000000")
    assert result.exit_code == 1
    assert "No run called 20990101-000000" in result.output


# --- opening Notepad ---


@pytest.mark.parametrize(
    ("platform", "program"),
    [("win32", ["notepad.exe"]), ("darwin", ["open", "-e"]), ("linux", ["xdg-open"])],
)
def test_opens_the_right_program(monkeypatch, no_text_editor, platform, program):
    monkeypatch.setattr(changelog.sys, "platform", platform)
    assert open_in_text_editor(Path("x.txt"))
    assert no_text_editor == [[*program, "x.txt"]]


def test_when_it_cant_be_opened(library, tmp_path, monkeypatch):
    def broken(command):
        raise OSError("no such program")

    monkeypatch.setattr(changelog, "_launch", broken)
    assert not open_in_text_editor(Path("x.txt"))
    result = organise(library, tmp_path / "out")
    assert "Couldn't open it automatically" in result.output


def test_when_it_cant_be_written(library, tmp_path, monkeypatch, no_text_editor):
    def broken(log_path):
        raise OSError("disk full")

    monkeypatch.setattr("shelftidy.cli.write_change_log", broken)
    result = organise(library, tmp_path / "out")
    assert "Couldn't write the change log" in result.output
    assert no_text_editor == []


def test_files_from_different_places_each_say_where_from():
    entries = run_log(
        {"type": "copy", "source": str(Path("S/CD1/a.mp3")), "target": str(Path("D/Book/a.mp3"))},
        {"type": "copy", "source": str(Path("S/CD2/b.mp3")), "target": str(Path("D/Book/b.mp3"))},
        {"type": "end"},
    )
    text = render(entries, [])
    assert f"      a.mp3   <-   {Path('CD1/a.mp3')}" in text
    assert f"      b.mp3   <-   {Path('CD2/b.mp3')}" in text


def test_renamed_files_say_where_from():
    entries = run_log(
        {"type": "copy", "source": str(Path("S/x/old.mp3")), "target": str(Path("D/Book/new.mp3"))},
        {"type": "end"},
    )
    assert f"      new.mp3   <-   {Path('x/old.mp3')}" in render(entries, [])
