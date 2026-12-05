"""Undo an organise run, using its log.

Like organising, this happens in two steps: ``plan_undo`` works out what would
happen (only reading the disk), and ``execute_undo`` does it.

Undoing a copy never deletes anything:

- Each copy is **moved into the trash folder**,
  ``<destination>/.shelftidy/trash/<run id>/``, keeping its folder layout.
  Empty that folder yourself once you're sure.
- A copy that has **changed since** the run (different size or date) is left where
  it is, with a warning: it might hold something you want.
- Afterwards, folders **Shelftidy created** for the run are removed, but only if
  they're now empty. Folders that were already there are never touched.
- Your original files aren't touched at all: copying never changed them.

Undoing a move puts each file back where it was (recreating its old folder if
needed), again skipping any that changed since. If the program had stopped in
the middle of moving a file to another drive, the original may still be there
next to a finished copy: then only that copy goes to the trash.

Undo writes its own log as it goes, so an interrupted undo can simply be run again:
copies already in the trash are recognised and skipped.
"""

import filecmp
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from shelftidy.executor import PARTIAL_SUFFIX, move_file
from shelftidy.runlog import TRASH_FOLDER, JsonLog, RunInfo, read_log


class UndoError(Exception):
    """This run can't be undone (the message says why)."""


@dataclass(frozen=True)
class ToTrash:
    path: Path  # the copy, in the organised library
    trash: Path  # where it goes in the trash folder
    size: int


@dataclass(frozen=True)
class Skip:
    path: Path
    reason: str


@dataclass(frozen=True)
class ToReturn:
    path: Path  # where the move put it
    back_to: Path  # where it was before
    size: int


@dataclass
class UndoPlan:
    run: RunInfo
    destination: Path
    trash_folder: Path
    to_trash: list[ToTrash] = field(default_factory=list)
    to_return: list[ToReturn] = field(default_factory=list)  # moved files to put back
    skipped: list[Skip] = field(default_factory=list)
    already_done: int = 0  # already undone (by an earlier, interrupted undo)
    folders: list[Path] = field(default_factory=list)  # created by the run, deepest first


@dataclass
class UndoResult:
    trashed: int = 0
    returned: int = 0
    skipped: list[Skip] = field(default_factory=list)
    folders_removed: int = 0


def plan_undo(run: RunInfo) -> UndoPlan:
    """Work out what undoing ``run`` would do. Only reads the disk."""
    if run.undo == "done":
        raise UndoError(f"Run {run.run_id} has already been undone.")
    entries = read_log(run.log_path)
    header = entries[0]
    mode = header.get("mode", "copy")
    if mode not in ("copy", "move"):
        raise UndoError(f"Undoing a '{mode}' run isn't supported.")

    destination = Path(header["destination"])
    trash_folder = destination / TRASH_FOLDER / run.run_id
    plan = UndoPlan(run, destination, trash_folder)

    for entry in entries:
        if entry.get("type") == "move":
            _plan_return(entry, plan)
            continue
        if entry.get("type") != "copy":
            continue
        path = Path(entry["target"])
        trash = _trash_path(path, destination, trash_folder)
        if not path.exists():
            if trash.exists():
                plan.already_done += 1
            else:
                plan.skipped.append(Skip(path, "It's no longer there."))
            continue
        if _changed(path, entry):
            plan.skipped.append(Skip(path, "It has changed since it was copied, so it was kept."))
            continue
        plan.to_trash.append(ToTrash(path, trash, path.stat().st_size))

    created = [Path(e["path"]) for e in entries if e.get("type") == "mkdir"]
    plan.folders = sorted(created, key=lambda p: len(p.parts), reverse=True)

    # A copy that was cut short by a crash is left under a temporary name: ours too.
    used = [item.path.parent for item in [*plan.to_trash, *plan.to_return]]
    for folder in {*created, *used}:
        if folder.is_dir():
            for partial in sorted(folder.glob(f"*{PARTIAL_SUFFIX}")):
                trash = _trash_path(partial, destination, trash_folder)
                plan.to_trash.append(ToTrash(partial, trash, partial.stat().st_size))
    return plan


def _plan_return(entry: dict, plan: UndoPlan) -> None:
    """What to do about one moved file."""
    path, back_to = Path(entry["target"]), Path(entry["source"])
    moved, original = path.exists(), back_to.exists()
    if not moved:
        if original:
            plan.already_done += 1  # never moved (stopped just before), or already put back
        else:
            plan.skipped.append(Skip(path, "It's no longer there."))
    elif _changed(path, entry):
        plan.skipped.append(Skip(path, "It has changed since it was moved, so it was left here."))
    elif original:
        if not filecmp.cmp(path, back_to, shallow=False):
            reason = "Something different is now where it came from, so it was left here."
            plan.skipped.append(Skip(path, reason))
            return
        # Stopped while moving to another drive: the original is still there,
        # so this is just an extra copy.
        trash = _trash_path(path, plan.destination, plan.trash_folder)
        plan.to_trash.append(ToTrash(path, trash, entry["size"]))
    else:
        plan.to_return.append(ToReturn(path, back_to, entry["size"]))


def _changed(path: Path, entry: dict) -> bool:
    stat = path.stat()
    return stat.st_size != entry.get("size") or stat.st_mtime_ns != entry.get("mtime_ns")


def execute_undo(plan: UndoPlan, on_file: Callable[[Path], None] | None = None) -> UndoResult:
    """Move the copies into the trash folder and tidy up empty folders."""
    result = UndoResult(skipped=list(plan.skipped))
    with JsonLog(plan.run.undo_log_path, append=True) as log:
        log.write(type="undo", run_id=plan.run.run_id, started=_now())
        for skip in plan.skipped:
            log.write(type="skip", path=str(skip.path), reason=skip.reason)

        for item in plan.to_trash:
            try:
                _move_to_trash(item)
            except OSError as error:
                skip = Skip(item.path, f"Couldn't move it to the trash: {error.strerror or error}")
                result.skipped.append(skip)
                log.write(type="skip", path=str(skip.path), reason=skip.reason)
                continue
            log.write(type="trash", path=str(item.path), trash=str(item.trash))
            result.trashed += 1
            if on_file:
                on_file(item.path)

        for item in plan.to_return:
            try:
                item.back_to.parent.mkdir(parents=True, exist_ok=True)
                move_file(item.path, item.back_to, log.write, "return")
            except OSError as error:
                skip = Skip(item.path, f"Couldn't move it back: {error.strerror or error}")
                result.skipped.append(skip)
                log.write(type="skip", path=str(skip.path), reason=skip.reason)
                continue
            result.returned += 1
            if on_file:
                on_file(item.path)

        for folder in plan.folders:
            try:
                folder.rmdir()  # only works if the folder is empty
            except OSError:
                continue  # not empty (or already gone): leave it
            log.write(type="rmdir", path=str(folder))
            result.folders_removed += 1

        log.write(
            type="end",
            finished=_now(),
            trashed=result.trashed,
            returned=result.returned,
            skipped=len(result.skipped),
        )
    return result


def _move_to_trash(item: ToTrash) -> None:
    item.trash.parent.mkdir(parents=True, exist_ok=True)
    if item.trash.exists():  # never overwrite, even in the trash
        raise FileExistsError(0, "Something with that name is already in the trash")
    os.rename(item.path, item.trash)  # same drive, so this is quick


def _trash_path(path: Path, destination: Path, trash_folder: Path) -> Path:
    try:
        return trash_folder / path.relative_to(destination)
    except ValueError:  # shouldn't happen: copies are always inside the destination
        return trash_folder / path.name


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
