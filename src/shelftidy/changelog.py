"""Change logs: a plain-text account of what a run did, to read in Notepad.

The run logs (``.jsonl``, see executor.py and runlog.py) are written for Shelftidy
to read back. This turns one into ``<run id>.txt`` next to it, written for people:
what was copied or moved where, grouped by new folder, any problems, and whether
(and how) the run has been undone. It's rebuilt from the logs each time, so it's
always complete, even for a run that was interrupted.
"""

import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from shelftidy.display import count, human_size
from shelftidy.runlog import read_log, undo_log_path

WIDTH = 72


def change_log_path(log_path: Path) -> Path:
    """``.../runs/20261205-090858.jsonl`` -> ``.../runs/20261205-090858.txt``"""
    return log_path.with_name(log_path.name.removesuffix(".jsonl") + ".txt")


def write_change_log(log_path: Path) -> Path:
    """(Re)write the change log for the run logged in ``log_path``; returns its path."""
    path = change_log_path(log_path)
    undo_path = undo_log_path(log_path)
    undo_entries = read_log(undo_path) if undo_path.exists() else []
    text = render(read_log(log_path), undo_entries)
    path.write_text(text, encoding="utf-8")  # Windows line endings on Windows
    return path


def render(entries: list[dict[str, Any]], undo_entries: list[dict[str, Any]]) -> str:
    """The text of a change log, from a run's log entries (and its undo's, if any)."""
    header = entries[0] if entries else {}
    end = entries[-1] if entries and entries[-1].get("type") == "end" else None
    mode = header.get("mode", "copy")
    source = header.get("source", "")
    destination = header.get("destination", "")
    done = [e for e in entries if e.get("type") in ("copy", "move")]
    errors = [e for e in entries if e.get("type") == "error"]
    created = [e for e in entries if e.get("type") == "mkdir"]
    removed = [e for e in entries if e.get("type") == "rmdir"]
    verb = "Moved" if mode == "move" else "Copied"

    if not end:
        status = "INTERRUPTED: the run stopped before the end (everything below was done)"
    elif errors:
        status = f"Finished with {count(len(errors), 'problem')} (see below)"
    else:
        status = "Finished"
    if undo_entries:
        undone = undo_entries[-1].get("type") == "end"
        status += "; UNDONE" if undone else "; undo was INTERRUPTED"

    lines = [
        "Shelftidy change log",
        "=" * WIDTH,
        "",
        f"Run:        {header.get('run_id', '')}",
        f"Started:    {_local_time(header.get('started'))}",
        f"Finished:   {_local_time(end.get('finished')) if end else '(interrupted)'}",
        f"What:       {verb.lower()} {count(len(done), 'file')}"
        f" ({human_size(sum(e.get('size', 0) for e in done))})",
        f"From:       {source}",
        f"To:         {destination}",
        f"Layout:     {header.get('template', '')}",
        f"Status:     {status}",
        "",
        f'To undo it: shelftidy undo "{destination}" {header.get("run_id", "")}',
    ]

    by_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in done:
        by_folder[_parent(_relative(entry.get("target", ""), destination))].append(entry)
    folders = sorted(by_folder, key=str.casefold)

    lines += _section(f"New folders ({len(folders)})")
    for folder in folders:
        files = by_folder[folder]
        size = human_size(sum(e.get("size", 0) for e in files))
        lines.append(f"{_folder_name(folder)}   ({count(len(files), 'file')}, {size})")
    if not done:
        lines.append("(none)")

    lines += _section(f"{verb} files ({len(done)}), folder by folder")
    for folder in folders:
        lines += ["", _folder_name(folder)]
        lines += _files_from(by_folder[folder], source)

    if errors:
        lines += _section(f"Problems ({len(errors)}): these were left where they were")
        for entry in errors:
            lines += ["", f"{entry.get('book', '')}", f"    {entry.get('message', '')}"]

    lines += _section("Folders")
    lines.append(f"Created: {len(created)}")
    if mode == "move":
        lines.append(f"Left empty by the move, so removed: {len(removed)}")
        lines += [f"    {_relative(e.get('path', ''), source)}" for e in removed]

    if undo_entries:
        lines += _undo_section(undo_entries, destination, source)

    return "\n".join(lines) + "\n"


def _undo_section(entries: list[dict[str, Any]], destination: str, source: str) -> list[str]:
    start = entries[0] if entries and entries[0].get("type") == "undo" else {}
    end = entries[-1] if entries[-1].get("type") == "end" else None
    trashed = [e for e in entries if e.get("type") == "trash"]
    returned = [e for e in entries if e.get("type") == "return"]
    skipped = [e for e in entries if e.get("type") == "skip"]
    removed = [e for e in entries if e.get("type") == "rmdir"]
    lines = _section("Undone" if end else "Undo (INTERRUPTED: stopped before the end)")
    lines += [
        f"Started:    {_local_time(start.get('started'))}",
        f"Finished:   {_local_time(end.get('finished')) if end else '(interrupted)'}",
    ]
    if returned:
        lines.append(f"Put back where they were: {count(len(returned), 'file')}")
    if trashed:
        trash = _parent(trashed[0].get("trash", ""))
        lines.append(f"Copies moved to the trash folder: {len(trashed)}")
        lines.append(f"    {_trash_root(trash)}")
        lines.append("    (empty it yourself when you're sure)")
    lines.append(f"Empty folders removed: {len(removed)}")
    if skipped:
        lines += ["", f"Left where they are ({len(skipped)}):"]
        for entry in skipped:
            lines.append(f"    {_relative(entry.get('path', ''), destination)}")
            lines.append(f"        {entry.get('reason', '')}")
    return lines


# --- opening it ---


def open_in_text_editor(path: Path) -> bool:
    """Open ``path`` in Notepad (Windows) or TextEdit (macOS). False if it couldn't."""
    if sys.platform == "win32":
        command = ["notepad.exe", str(path)]
    elif sys.platform == "darwin":
        command = ["open", "-e", str(path)]
    else:
        command = ["xdg-open", str(path)]
    try:
        _launch(command)
    except OSError:
        return False
    return True


def _launch(command: list[str]) -> None:
    """Start a program without waiting for it to close."""
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- small helpers ---


def _files_from(entries: list[dict[str, Any]], source: str) -> list[str]:
    """The files that went into one folder, and where they came from.

    If they all came from one folder and kept their names, that folder is given
    once; otherwise each file says where it came from.
    """
    origins = [_relative(e.get("source", ""), source) for e in entries]
    names = [Path(e.get("target", "")).name for e in entries]
    from_folders = {_parent(origin) for origin in origins}
    kept_names = all(Path(o).name == n for o, n in zip(origins, names, strict=True))
    if len(from_folders) == 1 and kept_names:
        [from_folder] = from_folders
        lines = [f"    from: {from_folder or '(the top of ' + _name_of(source) + ')'}"]
        return lines + [f"      {name}" for name in names]
    return [f"      {name}   <-   {origin}" for name, origin in zip(names, origins, strict=True)]


def _folder_name(folder: str) -> str:
    return folder or "(the library folder itself)"


def _name_of(folder: str) -> str:
    return Path(folder).name or folder


def _section(title: str) -> list[str]:
    return ["", "", title, "-" * WIDTH]


def _relative(path: str, root: str) -> str:
    """``path`` inside ``root``, without ``root`` in front (or all of it if outside)."""
    try:
        return str(Path(path).relative_to(root)) if root else path
    except ValueError:
        return path


def _parent(path: str) -> str:
    parent = str(Path(path).parent)
    return "" if parent == "." else parent


def _trash_root(folder: str) -> str:
    """The run's trash folder (``.../.shelftidy/trash/<run id>``) from a file's folder."""
    path = Path(folder)
    for parent in [path, *path.parents]:
        if parent.parent.name == "trash" and parent.parent.parent.name == ".shelftidy":
            return str(parent)
    return folder


def _local_time(value: Any) -> str:
    if not value:
        return "(unknown)"
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return str(value)
