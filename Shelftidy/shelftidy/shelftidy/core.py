"""Core logic: read audiobook folder names and plan a tidy library layout.

Target layout (matches what Audiobookshelf expects)::

    Author/Title
    Author/Series/Vol N - Title
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Optional

AUDIO_EXTS = {".mp3", ".m4b", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma"}

_BRACKET = re.compile(r"[\[\(\{]([^\]\)\}]*)[\]\)\}]")
_JUNK_WORDS = re.compile(
    r"^\s*(unabridged|abridged|audiobook|mp3|m4b|m4a|flac|\d{2,3}\s*k(bps)?)\s*$",
    re.I,
)
_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")
_SERIES = re.compile(r"^(?P<series>.+?)\s*#(?P<idx>\d+(?:\.\d+)?)$")
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class ParsedBook:
    author: str
    title: str
    series: Optional[str] = None
    index: Optional[str] = None
    year: Optional[int] = None


@dataclass
class Action:
    source: Path
    target: Optional[Path]
    status: str  # "move" | "ok" | "review" | "conflict"
    note: str = ""


def clean_name(raw: str) -> str:
    """Strip junk like (Unabridged), [MP3], [128k] and underscores."""
    s = raw.replace("_", " ")

    def drop(match: re.Match) -> str:
        return "" if _JUNK_WORDS.match(match.group(1)) else match.group(0)

    s = _BRACKET.sub(drop, s)
    return re.sub(r"\s+", " ", s).strip(" -.")


def _format_index(idx: str) -> str:
    return idx if "." in idx else str(int(idx))


def parse_folder_name(name: str) -> Optional[ParsedBook]:
    """Parse ``Author - Title``, ``Author - Title (Year)`` or
    ``Author - Series #N - Title``. Returns None if the name is not understood."""
    s = clean_name(name)
    year = None
    m = _YEAR.search(s)
    if m:
        year = int(m.group(1))
        s = s[: m.start()].strip()

    parts = [p.strip() for p in s.split(" - ")]
    series = index = None
    if len(parts) == 2:
        author, title = parts
    elif len(parts) == 3:
        author, middle, title = parts
        sm = _SERIES.match(middle)
        if not sm:
            return None
        series, index = sm.group("series").strip(), _format_index(sm.group("idx"))
    else:
        return None

    if not author or not title:
        return None
    return ParsedBook(author, title, series, index, year)


def safe_component(text: str) -> str:
    """Make text safe as a single Windows/macOS/Linux path component."""
    s = _INVALID.sub("", text)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s or "Unknown"


def target_path(book: ParsedBook, dest_root: Path) -> Path:
    author = safe_component(book.author)
    if book.series and book.index:
        return (
            dest_root
            / author
            / safe_component(book.series)
            / f"Vol {book.index} - {safe_component(book.title)}"
        )
    return dest_root / author / safe_component(book.title)


def find_books(root: Path) -> Iterator[Path]:
    """Yield folders that directly contain audio files (never the root itself)."""
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        if here == root:
            continue
        if any(Path(f).suffix.lower() in AUDIO_EXTS for f in filenames):
            dirnames[:] = []  # a book folder; don't descend into it
            yield here


def plan(root: Path, dest: Optional[Path] = None) -> List[Action]:
    root = root.resolve()
    dest = (dest or root).resolve()
    actions: List[Action] = []
    claimed = set()

    for src in sorted(find_books(root)):
        parsed = parse_folder_name(src.name)
        if parsed is None:
            rel_depth = len(src.relative_to(root).parts)
            if rel_depth >= 2:
                actions.append(Action(src, None, "ok", "already in a subfolder"))
            else:
                actions.append(Action(src, None, "review", "could not read the folder name"))
            continue

        tgt = target_path(parsed, dest)
        if tgt == src:
            actions.append(Action(src, tgt, "ok", "already tidy"))
        elif tgt in claimed or tgt.exists():
            actions.append(Action(src, tgt, "conflict", "target already exists"))
        elif any(_nested(tgt, c) for c in claimed):
            actions.append(
                Action(
                    src,
                    tgt,
                    "conflict",
                    "would nest inside another book's folder; "
                    "give the standalone book a series number too (e.g. 'Series #1 - Title')",
                )
            )
        else:
            claimed.add(tgt)
            actions.append(Action(src, tgt, "move"))
    return actions


def _nested(a: Path, b: Path) -> bool:
    """True if one path is inside the other."""
    return a in b.parents or b in a.parents


def apply(actions: List[Action], root: Path, undo_file: Path) -> int:
    """Perform the planned moves and write an undo log. Returns number moved."""
    moved = []
    for a in actions:
        if a.status != "move" or a.target is None:
            continue
        if a.target.exists():
            a.status, a.note = "conflict", "target appeared during run"
            continue
        a.target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(a.source), str(a.target))
        moved.append({"from": str(a.source), "to": str(a.target)})
        # Log after every move so a crash mid-run is still undoable.
        undo_file.write_text(
            json.dumps({"root": str(root), "moves": moved}, indent=2), encoding="utf-8"
        )
    return len(moved)


def undo(undo_file: Path) -> int:
    """Reverse the moves recorded in an undo log. Returns number restored."""
    data = json.loads(undo_file.read_text(encoding="utf-8"))
    root = Path(data["root"])
    restored = 0
    for move in reversed(data["moves"]):
        src, dst = Path(move["from"]), Path(move["to"])
        if not dst.exists() or src.exists():
            continue
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        restored += 1
        parent = dst.parent
        while parent != root and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    return restored
