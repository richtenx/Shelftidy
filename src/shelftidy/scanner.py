"""Find the audiobooks in a folder and decide which files belong to which book.

The scanner only reads; it never changes anything on disk.

How it decides what one book is:

- A folder of .mp3 files (or .flac, .ogg...) is one book.
- A folder holding one .m4b/.m4a file is one book.
- A folder holding several .m4b/.m4a files: if they all share an album tag they are
  one book in parts; otherwise each file (or each group with the same album) is
  its own book.
- A folder whose subfolders are all discs (``CD1``, ``Disc 2``, ``Dune - Disk 3``...)
  is one book, discs included. A disc folder anywhere else is reported as a problem.
- "Loose" files are audio files sitting next to other book folders, directly in
  the folder you scanned, or in a generic folder like ``Downloads`` (see
  ``GENERIC_FOLDERS``), which is never treated as a book itself. Loose .m4b/.m4a
  files are each their own book. Loose .mp3-style files are grouped by album tag
  (ignoring "Part 1"-style differences). One without an album tag is a book of
  its own if its name has no track number ("The Eleventh Metal.mp3"); numbered
  ones ("Chapter 01.mp3") are reported as problems, because there's no telling
  which book they belong to.
- Hidden and system folders (``.shelftidy``, ``@eaDir``, ``$RECYCLE.BIN``...) and
  macOS ``._`` helper files are ignored.

The folder you scan is never treated as a book itself: point Shelftidy at the
folder *containing* your books.
"""

import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from shelftidy.names import AUDIO_EXTENSIONS, remove_junk, remove_part_markers

#: Formats that usually hold a whole book in one file.
SINGLE_FILE_FORMATS = {".m4b", ".m4a"}

#: Folders that are never books (compared ignoring upper/lower case).
IGNORED_FOLDERS = {"@eadir", "#recycle", "$recycle.bin", "system volume information", "__macosx"}

#: Folder names that are just containers, never a book, author or series.
GENERIC_FOLDERS = {
    "audiobooks",
    "audio books",
    "audiobook",
    "books",
    "library",
    "media",
    "downloads",
    "download",
    "incoming",
    "new",
    "unsorted",
    "complete",
    "completed",
    "torrents",
}

# A file name ending in a number, like "Chapter 01" or "Superior Saturday CD01 (01 of 18)"
_NUMBERED = re.compile(r"\d+\)?\s*$")

# "CD1", "Disc 2", "disk 003", "Dune - CD 1", "Dune_Disc1" (case ignored)
_DISC_FOLDER = re.compile(r"(?i)(?:^|[\s_-])(?:cd|disc|disk)\s*\d+$")

#: A function that returns a file's album tag (or None). tags.py provides one later.
AlbumReader = Callable[[Path], str | None]


@dataclass(frozen=True)
class FoundBook:
    """One book found on disk.

    ``kind`` is "folder" when the whole folder is the book (it will be moved as a
    whole, cover images and all), or "files" when the book is just some files in
    a folder that holds other things too.
    """

    kind: Literal["folder", "files"]
    path: Path  # the book's folder, or the folder its files are in
    files: tuple[Path, ...]  # the book's audio files, sorted


@dataclass(frozen=True)
class Problem:
    """Something the scanner couldn't sort out. It's left alone and reported."""

    path: Path
    reason: str


@dataclass
class ScanResult:
    books: list[FoundBook] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)


def scan(root: str | Path, album_of: AlbumReader | None = None) -> ScanResult:
    """Find every book inside ``root``.

    ``album_of`` is optional. Without it, files can't be grouped by album tag, so
    several .m4b files in one folder count as separate books and loose .mp3 files
    are reported as problems.
    """
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(f"Not a folder: {root}")
    result = ScanResult()
    _scan_folder(root, root, album_of, result)
    result.books.sort(key=lambda b: _sort_key(b.files[0]))
    result.problems.sort(key=lambda p: _sort_key(p.path))
    return result


def is_audio_file(path: Path) -> bool:
    # "._Dune.m4b" is a macOS helper file, not audio, despite the extension.
    return path.suffix.lower() in AUDIO_EXTENSIONS and not path.name.startswith(".")


def is_disc_folder(path: Path) -> bool:
    return bool(_DISC_FOLDER.search(path.name))


def _scan_folder(folder: Path, root: Path, album_of: AlbumReader | None, result: ScanResult):
    try:
        entries = list(folder.iterdir())
    except OSError as error:
        result.problems.append(Problem(folder, f"Couldn't read this folder ({error.strerror})."))
        return

    audio = sorted((e for e in entries if e.is_file() and is_audio_file(e)), key=_sort_key)
    subfolders = sorted((e for e in entries if _is_scannable_folder(e)), key=_sort_key)
    is_root = folder == root
    is_container = is_root or folder.name.strip().casefold() in GENERIC_FOLDERS
    audio_subfolders = [d for d in subfolders if _contains_audio(d)]

    # A folder whose audio subfolders are ALL discs (CD1, CD2...) is one book.
    if not is_container and audio_subfolders and all(is_disc_folder(d) for d in audio_subfolders):
        files = tuple(sorted(_audio_files_under(folder), key=_sort_key))
        result.books.append(FoundBook("folder", folder, files))
        return

    if audio:
        if is_container or audio_subfolders:
            _add_loose_files(folder, audio, album_of, result)
        else:
            _add_book_folder(folder, audio, album_of, result)

    for subfolder in subfolders:
        if subfolder in audio_subfolders and is_disc_folder(subfolder):
            # If its parent were a book folder we'd have returned above.
            result.problems.append(
                Problem(
                    subfolder,
                    "Looks like one disc of a book, but isn't in a folder of its own "
                    "with the book's other discs.",
                )
            )
        else:
            _scan_folder(subfolder, root, album_of, result)


def _add_book_folder(
    folder: Path, audio: list[Path], album_of: AlbumReader | None, result: ScanResult
) -> None:
    """``folder`` contains audio files and no other books: work out what it holds."""
    single_file = [f for f in audio if f.suffix.lower() in SINGLE_FILE_FORMATS]
    multi_file = [f for f in audio if f.suffix.lower() not in SINGLE_FILE_FORMATS]

    if single_file and multi_file:
        result.problems.append(
            Problem(
                folder,
                "Has both .m4b/.m4a files and .mp3-style files, "
                "so it's unclear whether this is one book or several.",
            )
        )
    elif multi_file or len(single_file) == 1:
        result.books.append(FoundBook("folder", folder, tuple(audio)))
    else:
        groups, no_album = _group_by_album(single_file, album_of)
        if len(groups) == 1 and not no_album:  # every file has the same album
            result.books.append(FoundBook("folder", folder, tuple(audio)))
        else:
            for files in groups + [(f,) for f in no_album]:
                result.books.append(FoundBook("files", folder, files))


def _add_loose_files(
    folder: Path, audio: list[Path], album_of: AlbumReader | None, result: ScanResult
) -> None:
    """Audio files sitting next to other books (or in the scanned folder itself)."""
    single_file = [f for f in audio if f.suffix.lower() in SINGLE_FILE_FORMATS]
    multi_file = [f for f in audio if f.suffix.lower() not in SINGLE_FILE_FORMATS]

    groups, no_album = _group_by_album(single_file, album_of)
    for files in groups + [(f,) for f in no_album]:  # .m4b files: each is a book
        result.books.append(FoundBook("files", folder, files))

    groups, no_album = _group_by_album(multi_file, album_of)
    for files in groups:  # .mp3 files: only together when they share an album
        result.books.append(FoundBook("files", folder, files))

    # A lone file whose name has no track number ("The Eleventh Metal.mp3") is a
    # whole book; numbered ones ("Chapter 01.mp3") are parts of something unknown.
    unmatched = []
    for f in no_album:
        if _NUMBERED.search(f.stem):
            unmatched.append(f)
        else:
            result.books.append(FoundBook("files", folder, (f,)))
    if unmatched:
        count = f"{len(unmatched)} loose audio file{'s' if len(unmatched) != 1 else ''}"
        names = ", ".join(f.name for f in unmatched[:3])
        if len(unmatched) > 3:
            names += f" and {len(unmatched) - 3} more"
        result.problems.append(
            Problem(
                folder,
                f"{count} here can't be matched to a book (no album tag): {names}. "
                "Put each book's files in a folder of its own.",
            )
        )


def _group_by_album(
    files: list[Path], album_of: AlbumReader | None
) -> tuple[list[tuple[Path, ...]], list[Path]]:
    """Split ``files`` into groups sharing an album tag, plus files with no album."""
    if album_of is None:
        return [], list(files)
    groups: dict[str, list[Path]] = {}
    no_album: list[Path] = []
    for f in files:
        album = (album_of(f) or "").strip()
        if album:
            groups.setdefault(_album_key(album), []).append(f)
        else:
            no_album.append(f)
    return [tuple(g) for g in groups.values()], no_album


def _album_key(album: str) -> str:
    """What makes two album tags "the same book".

    Parts of one book often have album tags that differ only by the part, like
    "A Court of Mist and Fury: Part 1 (Unabridged)" and "...: Part 2".
    """
    return remove_part_markers(remove_junk(album)).casefold()


def _is_scannable_folder(path: Path) -> bool:
    if not path.is_dir() or path.is_symlink():
        return False
    name = path.name
    return not name.startswith(".") and name.casefold() not in IGNORED_FOLDERS


def _audio_files_under(folder: Path) -> Iterator[Path]:
    """Every audio file in ``folder`` and its subfolders (skipping ignored ones)."""
    for dirpath, dirnames, filenames in os.walk(folder):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if _is_scannable_folder(here / d)]
        for name in filenames:
            if is_audio_file(here / name):
                yield here / name


def _contains_audio(folder: Path) -> bool:
    return next(_audio_files_under(folder), None) is not None


def _sort_key(path: Path) -> tuple[str, ...]:
    # Compare folder by folder, so "Dune/..." sorts before "Dune Messiah/..."
    # (as plain text, the space in "Dune Messiah" would sort before the "/").
    return tuple(part.casefold() for part in path.parts)
