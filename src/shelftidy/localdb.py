"""Looking books up in the local copy of Open Library (--mode dump).

The local copy is one SQLite file, ``openlibrary.sqlite``, built from Open Library's
data dumps by ``dumps.build``. Its tables:

    works       one row per work, in the shape of a search.json result ("doc"):
                key, title, author_name, edition_count, series_name,
                series_position, genre_name, subject (lists stored as JSON text)
    works_fts   a full-text index of each work's title and author names, written
                with ``openlibrary.simplify`` so searches match the same way
    info        name/value pairs: dump_month, built, rows, and the build options

``LocalCopy`` answers the same searches as ``openlibrary.OpenLibrary``, so
``find_work`` and ``_pick`` decide which result is the book in exactly the same
way. Nothing here uses the internet. Only the standard library's sqlite3 is used.
"""

import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from shelftidy.openlibrary import Searcher, simplify

DB_NAME = "openlibrary.sqlite"
RESULTS = 10
LIST_FIELDS = ("author_name", "series_name", "series_position", "genre_name", "subject")
OLD_AFTER_MONTHS = 3


class LocalCopy(Searcher):
    """The local copy of Open Library, opened read-only."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.info: dict[str, str] = {}
        self.damaged = False  # True if the file can't be read: lookups find nothing
        self.searches = 0
        try:
            self._db = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)
            self.info = dict(self._db.execute("SELECT name, value FROM info"))
        except sqlite3.Error:
            self._broken()

    @classmethod
    def open(cls, folder: Path) -> "LocalCopy | None":
        """The local copy in ``folder``, or None if there isn't one."""
        path = folder / DB_NAME
        return cls(path) if path.is_file() else None

    @property
    def dump_month(self) -> str:
        """Which month's dumps it was built from, e.g. "2026-11-30"."""
        return self.info.get("dump_month", "")

    @property
    def built(self) -> str:
        return self.info.get("built", "")

    def is_old(self, today: date | None = None) -> bool:
        """True if its dumps are more than three months old."""
        try:
            made = date.fromisoformat(self.dump_month)
        except ValueError:
            return False
        today = today or date.today()
        months = (today.year - made.year) * 12 + today.month - made.month
        return months > OLD_AFTER_MONTHS

    def search(self, params: dict[str, str]) -> list[dict[str, Any]]:
        """Search like openlibrary.org's search.json, for the params find_work sends."""
        if self.unreachable:
            return []
        query = fts_query(params)
        if not query:
            return []
        self.searches += 1
        try:
            rows = self._db.execute(
                "SELECT w.key, w.title, w.author_name, w.edition_count, w.series_name,"
                " w.series_position, w.genre_name, w.subject"
                " FROM works_fts JOIN works AS w ON w.rowid = works_fts.rowid"
                " WHERE works_fts MATCH ?"
                " ORDER BY bm25(works_fts), w.edition_count DESC LIMIT ?",
                (query, RESULTS),
            ).fetchall()
        except sqlite3.Error:
            self._broken()
            return []
        return [_doc(row) for row in rows]

    def close(self) -> None:
        db = getattr(self, "_db", None)
        if db is not None:
            db.close()

    def _broken(self) -> None:
        self.damaged = self.unreachable = True


def fts_query(params: dict[str, str]) -> str:
    """An FTS5 query for search params; every word is quoted, so punctuation is safe.

    - ``{"title": ..., "author": ...}``: all the title words in the title, and all
      the author's words in the authors (in any order: "Herbert, Frank" works).
    - ``{"title": ...}``: all the title words in the title.
    - ``{"q": ...}``: any of the words anywhere; the best matches come first.
    """
    if "q" in params:
        return " OR ".join(_words(params["q"]))
    parts = []
    for column, name in (("title", "title"), ("authors", "author")):
        words = _words(params.get(name, ""))
        if words:
            parts.append(f"{column} : ({' AND '.join(words)})")
    return " AND ".join(parts)


def index_text(text: str) -> str:
    """Text as it's stored in the full-text index (and searched for)."""
    return simplify(text, drop_article=False)


def _words(text: str) -> list[str]:
    return ['"' + word.replace('"', '""') + '"' for word in index_text(text).split()]


def _doc(row: tuple) -> dict[str, Any]:
    key, title, author_name, edition_count, *lists = row
    doc: dict[str, Any] = {"key": key, "title": title, "edition_count": edition_count or 0}
    for name, value in zip(LIST_FIELDS, (author_name, *lists), strict=True):
        if value:
            try:
                doc[name] = json.loads(value)
            except ValueError:
                pass
    return doc
