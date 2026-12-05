"""Work out where every book should go, and spot clashes, before anything is touched.

The planner only *reads* the disk (to see what already exists). Its result, a
``Plan``, lists for every book exactly which files or folders would be copied or
moved, and where to. The preview shows this plan, and the executor later carries
out exactly this plan and nothing else.

Each book gets one of three statuses:

- **ready**: it will be copied/moved when you confirm.
- **in place**: it's already exactly where the template says. Nothing to do.
- **conflict**: something is in the way, so the book is skipped. The reason
  says what. Shelftidy never overwrites anything, so these are always skipped:

  - the target folder already exists
  - two or more books would go to the same folder
  - one book's folder would end up inside another book's folder
  - a path would be too long for Windows
  - the destination folder is inside the book's own folder

What moves:

- A book that is a whole folder is moved as that folder, extras (covers, .cue
  files...) included. If its new home is *inside* its current folder (for example
  ``Andy Weir/`` becoming ``Andy Weir/The Martian/``) its contents are moved in
  one by one instead.
- A book made of loose files takes its audio files plus any "companion" files
  next to them: covers, .cue, .nfo or .pdf files whose name matches the book (see
  ``find_companions``). Files that match no book, or several, stay where they are.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from shelftidy.metadata import Book
from shelftidy.names import AUDIO_EXTENSIONS
from shelftidy.sanitize import comparison_key, is_too_long_for_windows
from shelftidy.scanner import is_audio_file
from shelftidy.template import render

Status = Literal["ready", "in place", "conflict"]


@dataclass(frozen=True)
class Move:
    """One file or folder to copy/move: ``source`` ends up at ``target``."""

    source: Path
    target: Path


@dataclass
class BookPlan:
    book: Book
    target: Path  # the book's new folder
    moves: list[Move] = field(default_factory=list)
    status: Status = "ready"
    reason: str = ""  # why there's a conflict

    def conflict(self, reason: str) -> None:
        if self.status != "conflict":  # keep the first reason found
            self.status, self.reason = "conflict", reason


@dataclass
class Plan:
    destination: Path
    template: str
    books: list[BookPlan] = field(default_factory=list)

    def with_status(self, status: Status) -> list[BookPlan]:
        return [b for b in self.books if b.status == status]


def make_plan(books: list[Book], template: str, destination: Path) -> Plan:
    """Plan where each book goes, using ``template`` inside ``destination``."""
    destination = Path(destination)
    plan = Plan(destination, template)
    targets = _consistent_case([destination.joinpath(*render(template, b.fields())) for b in books])
    companions = find_companions(books)

    for book, target in zip(books, targets, strict=True):
        book_plan = BookPlan(book, target)
        _plan_moves(book_plan, companions.get(id(book), []))
        plan.books.append(book_plan)

    # Everything that's going to move away, so it doesn't count as "in the way".
    leaving = {_key(m.source) for b in plan.books for m in b.moves}
    for book_plan in plan.books:
        _check_on_disk(book_plan, destination, leaving)
    _check_against_each_other(plan.books)
    return plan


def find_companions(books: list[Book]) -> dict[int, list[Path]]:
    """Find covers, .cue/.nfo/.pdf files etc. that belong to books made of loose files.

    A non-audio file belongs to a book when it sits in the same folder and either
    has the same name as one of the book's audio files ("The Trial.jpg" for
    "The Trial.m4b") or its name contains the book's title ("cover - Sabriel.jpg").
    A file that matches several books, or none ("Cover.jpg"), is left alone.

    Returns {id(book): [files]} so callers can look books up quickly.
    """
    claims: dict[Path, list[Book]] = defaultdict(list)
    for book in books:
        if book.found.kind != "files":
            continue
        stems = {f.stem.casefold() for f in book.found.files}
        title = _simplify(book.get("title") or "")
        for other in _non_audio_files(book.found.path):
            name = _simplify(other.stem)
            if other.stem.casefold() in stems or (len(title) >= 4 and title in name):
                claims[other].append(book)

    result: dict[int, list[Path]] = defaultdict(list)
    for file, claimants in claims.items():
        if len(claimants) == 1:
            result[id(claimants[0])].append(file)
    return result


# --- working out the moves ---


def _plan_moves(book_plan: BookPlan, companions: list[Path]) -> None:
    found, target = book_plan.book.found, book_plan.target
    if found.kind == "folder":
        source = found.path
        if _key(source) == _key(target):
            book_plan.status = "in place"
        elif _is_inside(target, source):
            # e.g. "Andy Weir/" -> "Andy Weir/The Martian/": move the contents in.
            for child in sorted(source.iterdir()):
                book_plan.moves.append(Move(child, target / child.name))
        else:
            book_plan.moves.append(Move(source, target))
    else:
        for file in [*found.files, *sorted(companions)]:
            book_plan.moves.append(Move(file, target / file.name))
        if book_plan.moves and all(_key(m.source) == _key(m.target) for m in book_plan.moves):
            book_plan.status, book_plan.moves = "in place", []


# --- checks ---


def _check_on_disk(book_plan: BookPlan, destination: Path, leaving: set[tuple]) -> None:
    if book_plan.status == "in place":
        return
    found, target = book_plan.book.found, book_plan.target

    if found.kind == "folder" and _is_inside(destination, found.path):
        book_plan.conflict("The destination folder is inside this book's own folder.")
    if target.exists():  # (so nothing inside it can be overwritten either)
        book_plan.conflict(f"A folder called '{target.name}' already exists there.")
    for ancestor in _ancestors_within(target, destination):
        staying = [f for f in _audio_files_in(ancestor) if _key(f) not in leaving]
        if staying:
            book_plan.conflict(
                f"It would end up inside '{ancestor.name}', which holds another book's files."
            )
            break
    for path in _final_paths(book_plan):
        if is_too_long_for_windows(path):
            book_plan.conflict("A path would be too long for Windows (over 259 characters).")
            break


def _check_against_each_other(book_plans: list[BookPlan]) -> None:
    """Two books aiming for the same folder, or one inside the other's."""
    by_target: dict[tuple, list[BookPlan]] = defaultdict(list)
    for book_plan in book_plans:
        by_target[_key(book_plan.target)].append(book_plan)

    for same in by_target.values():
        if len(same) > 1:
            for book_plan in same:
                book_plan.conflict(f"{len(same)} books would go to the same folder.")

    for target, book_plans_here in by_target.items():
        for length in range(1, len(target)):
            outer = by_target.get(target[:length])  # a book whose folder contains this one
            if outer:
                for book_plan in outer + book_plans_here:
                    book_plan.conflict(
                        "One book's folder would end up inside another book's folder."
                    )


# --- helpers ---


def _consistent_case(targets: list[Path]) -> list[Path]:
    """Spell folders that differ only in upper/lower case the same way.

    Windows and macOS treat "stephen king" and "Stephen King" as one folder anyway;
    this makes the preview show it that way too (the first spelling wins).
    """
    spelling: dict[str, str] = {}
    result = []
    for target in targets:
        parts: list[str] = []
        for part in target.parts:
            key = comparison_key(Path(*parts, part))
            spelling.setdefault(key, part)
            parts.append(spelling[key])
        result.append(Path(*parts))
    return result


def _final_paths(book_plan: BookPlan) -> list[Path]:
    """Every file path that would exist after the move (to check their length)."""
    paths = []
    for move in book_plan.moves:
        if move.source.is_dir():
            paths.extend(move.target / f.relative_to(move.source) for f in move.source.rglob("*"))
        paths.append(move.target)
    return paths


def _key(path: Path) -> tuple[str, ...]:
    """A path as a tuple of comparison keys: compares folder by folder, ignoring case."""
    return tuple(comparison_key(part) for part in path.parts)


def _ancestors_within(path: Path, root: Path) -> list[Path]:
    """Folders between ``root`` and ``path`` (both excluded)."""
    return [p for p in path.parents if _is_inside(p, root) and _key(p) != _key(root)]


def _is_inside(path: Path, folder: Path) -> bool:
    """True if ``path`` is ``folder`` or somewhere inside it (ignoring case)."""
    path_key, folder_key = _key(path), _key(folder)
    return path_key[: len(folder_key)] == folder_key


def _audio_files_in(folder: Path) -> list[Path]:
    try:
        return [f for f in folder.iterdir() if f.is_file() and is_audio_file(f)]
    except OSError:
        return []


def _non_audio_files(folder: Path) -> list[Path]:
    try:
        return sorted(
            f
            for f in folder.iterdir()
            if f.is_file()
            and f.suffix.lower() not in AUDIO_EXTENSIONS
            and not f.name.startswith(".")
        )
    except OSError:
        return []


_NOT_LETTERS = re.compile(r"[\W_]+")
_ARTICLE = re.compile(r"^(the|a|an) ")


def _simplify(text: str) -> str:
    """Lower case, punctuation to spaces, no leading "The": for loose name matching."""
    simple = _NOT_LETTERS.sub(" ", text.casefold()).strip()
    return _ARTICLE.sub("", simple)
