"""Run logs: writing them safely, and reading them back for `history` and `undo`.

Each `organise` run writes ``<destination>/.shelftidy/runs/<run id>.jsonl`` (see
executor.py for its lines). Undoing it writes ``<run id>.undo.jsonl`` next to it:

    {"type": "undo", "run_id": ..., "started": ...}
    {"type": "trash", "path": ..., "trash": ...}     a copy moved into the trash folder
    {"type": "return", "source": ..., "target": ...}  a moved file put back where it was
    {"type": "skip", "path": ..., "reason": ...}     a copy left where it is, and why
    {"type": "rmdir", "path": ...}                    an empty folder Shelftidy had made
    {"type": "end", "finished": ..., "trashed": ..., "skipped": ...}
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

SHELFTIDY_FOLDER = ".shelftidy"
RUNS_FOLDER = Path(SHELFTIDY_FOLDER) / "runs"
TRASH_FOLDER = Path(SHELFTIDY_FOLDER) / "trash"
UNDO_SUFFIX = ".undo.jsonl"


class JsonLog:
    """A JSON-lines file where each line is saved to disk as soon as it's written.

    ``append=False`` makes a new file and refuses to touch an existing one;
    ``append=True`` adds to the end of a file (creating it if needed).
    """

    def __init__(self, path: Path, append: bool = False) -> None:
        self.path = path
        self._mode = "a" if append else "x"
        self._file: IO[str] | None = None

    def __enter__(self) -> "JsonLog":
        self._file = open(self.path, self._mode, encoding="utf-8")
        return self

    def write(self, **entry: Any) -> None:
        assert self._file is not None
        self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())  # really on the disk, even if the power goes

    def __exit__(self, *exc_info) -> None:
        assert self._file is not None
        self._file.close()


def read_log(path: Path) -> list[dict[str, Any]]:
    """Every entry in a log. A last line cut short by a crash is ignored."""
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            break  # only possible for a line that was being written when it stopped
    return entries


@dataclass
class RunInfo:
    """One organise run, as `history` shows it."""

    run_id: str
    log_path: Path
    started: str
    mode: str
    source: str
    files: int  # files copied (or moved)
    errors: int
    finished: bool  # False if the run was interrupted
    undo: str  # "", "done" or "interrupted"

    @property
    def undo_log_path(self) -> Path:
        return undo_log_path(self.log_path)

    @property
    def status(self) -> str:
        if self.undo == "done":
            return "undone"
        if self.undo == "interrupted":
            return "undo interrupted"
        if not self.finished:
            return "interrupted"
        if self.errors:
            return f"finished with {self.errors} error{'s' if self.errors != 1 else ''}"
        return "finished"


def undo_log_path(log_path: Path) -> Path:
    return log_path.with_name(log_path.name.removesuffix(".jsonl") + UNDO_SUFFIX)


def list_runs(destination: Path) -> list[RunInfo]:
    """Every run logged in ``destination``, oldest first."""
    folder = destination / RUNS_FOLDER
    if not folder.is_dir():
        return []
    logs = [p for p in folder.glob("*.jsonl") if not p.name.endswith(UNDO_SUFFIX)]
    runs = [run for run in (read_run(p) for p in logs) if run is not None]
    return sorted(runs, key=lambda run: run.run_id)


def read_run(log_path: Path) -> RunInfo | None:
    """Summarise one run's log (None if it isn't a Shelftidy run log)."""
    entries = read_log(log_path)
    if not entries or entries[0].get("type") != "run":
        return None
    header = entries[0]
    undo = ""
    undo_path = undo_log_path(log_path)
    if undo_path.exists():
        undo_entries = read_log(undo_path)
        undo = "done" if undo_entries and undo_entries[-1].get("type") == "end" else "interrupted"
    return RunInfo(
        run_id=header.get("run_id", log_path.stem),
        log_path=log_path,
        started=header.get("started", ""),
        mode=header.get("mode", "copy"),
        source=header.get("source", ""),
        files=sum(1 for e in entries if e.get("type") in ("copy", "move")),
        errors=sum(1 for e in entries if e.get("type") == "error"),
        finished=entries[-1].get("type") == "end",
        undo=undo,
    )
