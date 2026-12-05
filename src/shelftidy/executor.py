"""Carry out a plan: copy each ready book's files to their new home.

Safety rules kept here:

- **Only the plan is carried out.** Books that aren't "ready" are not touched.
- **Nothing is overwritten.** Each file is first copied under a temporary name
  ("x.mp3.shelftidy-partial") and only renamed to its real name if nothing is
  there yet. If a book's folder has appeared since the preview, the book is skipped.
- **Nothing is deleted.** Copying leaves every original where it was.
- **Every step is logged straight away**, one JSON line per step, flushed to disk
  before the next file starts. If the program stops halfway, the log still says
  exactly what was done, so it can be undone.

The log lives in ``<destination>/.shelftidy/runs/<run id>.jsonl``. Its lines:

    {"type": "run", "run_id": ..., "mode": "copy", "source": ..., "destination": ..., ...}
    {"type": "mkdir", "path": ...}                  a folder Shelftidy created
    {"type": "copy", "source": ..., "target": ..., "size": ..., "mtime_ns": ...}
    {"type": "error", "book": ..., "path": ..., "message": ...}
    {"type": "end", "finished": ..., "files": ..., "errors": ...}

``size`` and ``mtime_ns`` describe the new copy, so undo can tell whether it has
been changed since.
"""

import errno
import json
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from shelftidy import __version__
from shelftidy.planner import BookPlan, Plan

LOG_FOLDER = Path(".shelftidy") / "runs"
PARTIAL_SUFFIX = ".shelftidy-partial"

#: Called after each file is copied, with the file and its size.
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


def execute(plan: Plan, source: Path, on_file: FileDone | None = None) -> RunResult:
    """Copy every "ready" book in ``plan`` (made from the ``source`` folder)."""
    destination = plan.destination
    created = _make_folders(destination, logged=None)  # needed to hold the log
    log_path, run_id = _new_log_path(destination)
    result = RunResult(run_id, log_path)

    with _Log(log_path) as log:
        log.write(
            type="run",
            run_id=run_id,
            mode="copy",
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
                _copy_book(book_plan, log, result, on_file)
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


def _copy_book(book_plan: BookPlan, log: "_Log", result: RunResult, on_file) -> None:
    title = book_plan.book.get("title") or ""
    if book_plan.target.exists():
        _fail(book_plan, f"'{book_plan.target.name}' appeared since the preview.", log, result)
        return
    try:
        for source, target in _file_pairs(book_plan):
            _make_folders(target.parent, logged=log)
            size = _copy_file(source, target)
            stat = target.stat()
            log.write(
                type="copy",
                source=str(source),
                target=str(target),
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
            )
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
    result.books_done.append(book_plan)


def _fail(book_plan: BookPlan, message: str, log: "_Log", result: RunResult) -> None:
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


def _make_folders(folder: Path, logged: "_Log | None") -> list[Path]:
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
    folder = destination / LOG_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_id, number = stamp, 1
    while (folder / f"{run_id}.jsonl").exists():
        number += 1
        run_id = f"{stamp}-{number}"
    return folder / f"{run_id}.jsonl", run_id


class _Log:
    """A JSON-lines file where each line is saved to disk as soon as it's written."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: IO[str] | None = None

    def __enter__(self) -> "_Log":
        self._file = open(self.path, "x", encoding="utf-8")  # a new file, never overwritten
        return self

    def write(self, **entry: Any) -> None:
        assert self._file is not None
        self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())

    def __exit__(self, *exc_info) -> None:
        assert self._file is not None
        self._file.close()


def _describe(error: OSError) -> str:
    where = f" ({Path(error.filename).name})" if error.filename else ""
    return f"{error.strerror or error}{where}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
