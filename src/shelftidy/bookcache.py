"""Remembering books Shelftidy has already worked out, so it's quicker next time.

Working out a book means reading the tags of every file, and (unless --offline)
asking Open Library, which is slow. So the details of each book are kept in a file
on this computer (``books.json`` in the user cache folder), and used again when
Shelftidy sees exactly the same files: same place, same size, same date. After
``organise``, each book is also remembered in its new place, so the tidy library
is quick to scan too.

It can't go stale: a book is worked out again if any of its files has been
changed (editing tags changes a file's date), moved or renamed, if the folder
being scanned is different, if the lookup is different (--mode, or a rebuilt local
copy of Open Library), or once Shelftidy has been updated. Books not seen for
180 days are forgotten.
"""

import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from platformdirs import user_cache_dir

from shelftidy import __version__
from shelftidy.metadata import Detail

FORGET_AFTER_DAYS = 180


class BookCache:
    """Book details remembered from earlier runs."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self.path = path or Path(user_cache_dir("shelftidy", appauthor=False)) / "books.json"
        self._clock = clock
        self._books: dict[str, dict[str, Any]] = {}
        self._changed = False
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("books"), dict):
                self._books = saved["books"]
        except (OSError, ValueError):
            pass  # no file yet, or a damaged one: start afresh

    def get(self, files: Iterable[Path], root: Path, lookup: str) -> dict[str, Detail] | None:
        """The details remembered for a book made of exactly these ``files``, if any."""
        key = book_key(files, root, lookup)
        entry = self._books.get(key) if key else None
        if not entry:
            return None
        try:
            details = {
                name: Detail(value, source) for name, (value, source) in entry["details"].items()
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        entry["used"] = self._clock()
        self._changed = True
        return details

    def put(
        self, files: Iterable[Path], root: Path, lookup: str, details: dict[str, Detail]
    ) -> None:
        """Remember ``details`` for the book made of ``files`` (when scanning ``root``)."""
        key = book_key(files, root, lookup)
        if key:
            self._books[key] = {
                "details": {name: [d.value, d.source] for name, d in details.items()},
                "used": self._clock(),
            }
            self._changed = True

    def save(self) -> None:
        """Write the file (if anything changed), forgetting books not seen for a while."""
        if not self._changed:
            return
        oldest = self._clock() - FORGET_AFTER_DAYS * 86400
        books = {k: v for k, v in self._books.items() if v.get("used", 0) >= oldest}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps({"books": books}), encoding="utf-8")
            os.replace(temporary, self.path)  # all or nothing
        except OSError:
            pass  # only a cache: never stop the real work over it
        self._changed = False

    def __len__(self) -> int:
        return len(self._books)


def book_key(files: Iterable[Path], root: Path, lookup: str) -> str | None:
    """A fingerprint of a book's files as they are now (None if one can't be read).

    It covers each file's full path, size and date, plus the folder being scanned
    (folder names above a book can give details), how books were looked up
    (``lookup``: "online", "offline", or "dump" plus when the local copy was built),
    and the Shelftidy version (a new version may work books out differently).
    """
    try:
        stamps = sorted(
            (_normal(path), stat.st_size, stat.st_mtime_ns)
            for path in files
            for stat in [path.stat()]
        )
    except OSError:
        return None
    if not stamps:
        return None
    data = json.dumps([__version__, lookup, _normal(root), stamps])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _normal(path: Path) -> str:
    """The same text for the same place: absolute, and ignoring case on Windows."""
    return os.path.normcase(os.path.abspath(path))
