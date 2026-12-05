"""Carry out a plan: copy (or move) each ready book's files to their new home.

Moving works file by file, the same way, and is explained in ``move_file``.
Folders a move leaves empty are removed afterwards (logged as "rmdir"); the
scanned folder itself is always kept.

Safety rules kept here:

- **Only the plan is carried out.** Books that aren't "ready" are not touched.
- **Nothing is overwritten.** Each file is first copied under a temporary name
  ("x.mp3.shelftidy-partial") and only renamed to its real name if nothing is
  there yet. If a book's folder has appeared since the preview, the book is skipped.
- **Nothing is deleted.** Copying leaves every original where it was; moving
  only removes an original once it's safely in its new place.
- **Every step is logged straight away**, one JSON line per step, flushed to disk
  before the next file starts. If the program stops halfway, the log still says
  exactly what was done, so it can be undone.

The log lives in ``<destination>/.shelftidy/runs/<run id>.jsonl``. Its lines:

    {"type": "run", "run_id": ..., "mode": "copy", "source": ..., "destination": ..., ...}
    {"type": "mkdir", "path": ...}                  a folder Shelftidy created
    {"type": "copy", "source": ..., "target": ..., "size": ..., "mtime_ns": ...}
    {"type": "move", "source": ..., "target": ..., "size": ..., "mtime_ns": ...}
    {"type": "rmdir", "path": ...}                  a folder a move left empty
    {"type": "error", "book": ..., "path": ..., "message": ...}
    {"type": "end", "finished": ..., "files": ..., "errors": ...}

``size`` and ``mtime_ns`` describe the new copy, so undo can tell whether it has
been changed since.
"""

import errno
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from shelftidy import __version__
from shelftidy.planner import BookPlan, Plan
from shelftidy.runlog import RUNS_FOLDER, JsonLog

PARTIAL_SUFFIX = ".shelftidy-partial"

#: Called after each file is copied or moved, with the file and its size.
FileDone = Callable[[Path, int], None]


@dataclass
class BookError:
    book: BookPlan
    message: str


@dataclass
class RunResult:
    run_id: str
    log_path: Path
    books_done: list[BookPlan] = field(default_factory=list)
    errors: list[BookError] = field(default_factory=list)
    files: int = 0
    bytes: int = 0
    stopped_early: str = ""  # why the whole run stopped (e.g. the disk is full)


class _StopRun(Exception):
    """Something that will make every later file fail too, like a full disk."""


def execute(
    plan: Plan, source: Path, on_file: FileDone | None = None, move: bool = False
) -> RunResult:
    """Copy (or with ``move=True``, move) every "ready" book in ``plan``.

    ``source`` is the folder the plan was made from. When moving, folders inside
    it that end up empty are removed (and logged), but never ``source`` itself.
    """
    destination = plan.destination
    created = _make_folders(destination, logged=None)  # needed to hold the log
    log_path, run_id = _new_log_path(destination)
    result = RunResult(run_id, log_path)

    with JsonLog(log_path) as log:
        log.write(
            type="run",
            run_id=run_id,
            mode="move" if move else "copy",
            source=str(source),
            destination=str(destination),
            template=plan.template,
            started=_now(),
            shelftidy=__version__,
        )
        for folder in created:
            log.write(type="mkdir", path=str(folder))

        for book_plan in plan.with_status("ready"):
            try:
                _do_book(book_plan, log, result, on_file, source if move else None)
            except _StopRun as stop:
                result.stopped_early = str(stop)
                break

        log.write(
            type="end",
            finished=_now(),
            files=result.files,
            errors=len(result.errors),
            stopped_early=result.stopped_early,
        )
    return result


def _do_book(
    book_plan: BookPlan, log: JsonLog, result: RunResult, on_file, move_from: Path | None
) -> None:
    """Copy one book's files, or move them if ``move_from`` (the source root) is given."""
    title = book_plan.book.get("title") or ""
    if book_plan.target.exists():
        _fail(book_plan, f"'{book_plan.target.name}' appeared since the preview.", log, result)
        return
    left_folders: set[Path] = set()
    try:
        for source, target in _file_pairs(book_plan):
            _make_folders(target.parent, logged=log)
            if move_from is None:
                size = _copy_file(source, target)
                stat = target.stat()
                log.write(
                    type="copy",
                    source=str(source),
                    target=str(target),
                    size=stat.st_size,
                    mtime_ns=stat.st_mtime_ns,
                )
            else:
                size = move_file(source, target, log.write, "move")
                left_folders.add(source.parent)
            result.files += 1
            result.bytes += size
            if on_file:
                on_file(source, size)
    except OSError as error:
        log.write(type="error", book=title, path=str(error.filename or ""), message=str(error))
        result.errors.append(BookError(book_plan, _describe(error)))
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise _StopRun("The destination drive is full.") from error
        return
    finally:
        if move_from is not None:
            _remove_empty_folders(left_folders, move_from, log)
    result.books_done.append(book_plan)


def _fail(book_plan: BookPlan, message: str, log: JsonLog, result: RunResult) -> None:
    log.write(
        type="error",
        book=book_plan.book.get("title") or "",
        path=str(book_plan.target),
        message=message,
    )
    result.errors.append(BookError(book_plan, message))


def _file_pairs(book_plan: BookPlan) -> Iterator[tuple[Path, Path]]:
    """(source file, target file) for every file the book's moves cover."""
    for move in book_plan.moves:
        if move.source.is_dir():
            files = sorted(f for f in move.source.rglob("*") if f.is_file() and not f.is_symlink())
            for file in files:
                yield file, move.target / file.relative_to(move.source)
        else:
            yield move.source, move.target


def _copy_file(source: Path, target: Path) -> int:
    """Copy one file without ever overwriting; returns its size."""
    if target.exists():
        raise FileExistsError(errno.EEXIST, "Already exists, so it was left alone", str(target))
    partial = target.with_name(target.name + PARTIAL_SUFFIX)
    try:
        shutil.copy2(source, partial)  # copy2 keeps the file's dates
    except OSError:
        # Only our own half-written copy is removed; the original is untouched.
        partial.unlink(missing_ok=True)
        raise
    if target.exists():  # appeared while copying (very unlikely)
        partial.unlink()
        raise FileExistsError(errno.EEXIST, "Already exists, so it was left alone", str(target))
    os.rename(partial, target)
    return source.stat().st_size


def move_file(source: Path, target: Path, write_log: Callable[..., None], kind: str) -> int:
    """Move one file without ever overwriting, logging it as ``kind``; returns its size.

    On the same drive the file is renamed, which is instant. The log line is
    written *before* the rename: if the program stops in between, the file is
    simply still where it was, which undo recognises.

    To another drive, it's copied (under a temporary name, then renamed), logged,
    and only then is the original removed. If the program stops before that, both
    exist, which undo also recognises.
    """
    if target.exists():
        raise FileExistsError(errno.EEXIST, "Already exists, so it was left alone", str(target))
    if same_drive(source, target.parent):
        stat = source.stat()  # a rename keeps the size and date
        write_log(
            type=kind,
            source=str(source),
            target=str(target),
            size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
        )
        os.rename(source, target)
        return stat.st_size
    size = _copy_file(source, target)
    stat = target.stat()
    write_log(
        type=kind,
        source=str(source),
        target=str(target),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )
    source.unlink()  # the copy is safely in place, so this completes the move
    return size


def same_drive(a: Path, b: Path) -> bool:
    """True if ``a`` and ``b`` are on the same drive, so a rename can move between them."""
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _remove_empty_folders(folders: set[Path], stop_at: Path, log: JsonLog) -> None:
    """Remove folders a move left empty, and their parents, up to (not including) ``stop_at``."""
    candidates: set[Path] = set()
    for folder in folders:
        for path in [folder, *folder.parents]:
            if stop_at not in path.parents:  # reached stop_at (or outside it)
                break
            candidates.add(path)
    for path in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
        try:
            path.rmdir()  # only works if it's empty
        except OSError:
            continue
        log.write(type="rmdir", path=str(path))


def _make_folders(folder: Path, logged: JsonLog | None) -> list[Path]:
    """Create ``folder`` and any missing parents; log and return the ones created."""
    missing = [p for p in [folder, *folder.parents] if not p.exists()]
    created = []
    for path in reversed(missing):  # outermost first
        path.mkdir()
        created.append(path)
        if logged is not None:
            logged.write(type="mkdir", path=str(path))
    return created


def _new_log_path(destination: Path) -> tuple[Path, str]:
    folder = destination / RUNS_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_id, number = stamp, 1
    while (folder / f"{run_id}.jsonl").exists():
        number += 1
        run_id = f"{stamp}-{number}"
    return folder / f"{run_id}.jsonl", run_id


def _describe(error: OSError) -> str:
    where = f" ({Path(error.filename).name})" if error.filename else ""
    return f"{error.strerror or error}{where}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
