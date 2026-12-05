"""Decide each book's final details by combining tags and names.

For every detail (author, title, series...) the sources are tried in this order,
and the first one that has a value wins:

1. **tags**: the tags inside the book's first audio file (see tags.py)
2. **folder name** / **file name**: the book's own name (see names.py)
3. **parent folder**: for libraries that are already partly organised, like
   ``Frank Herbert/Dune`` or ``Frank Herbert/Dune/2 - Dune Messiah``
4. otherwise the detail is unknown, and the template shows e.g. "Unknown Author"

Then **Open Library** is asked, unless ``--offline`` (see ``add_online_details``).
It fills in details that are still missing, and tidies titles and authors that were
only guessed from names, but it never overrules your tags.

Each value remembers where it came from, so the preview can say "Frank Herbert
(from parent folder)" and wrong guesses are easy to spot.

The book title deserves a special mention. In audiobooks the **album** tag is
usually the book title, while the title tag is usually a chapter ("Chapter 01").
So the album is used, and the title tag only for single-file books.
"""

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from shelftidy.names import (
    normalise_author,
    parse_file_name,
    parse_name,
    parse_tag_title,
    remove_contributors,
    remove_junk,
)
from shelftidy.openlibrary import Work, name_key, simplify
from shelftidy.scanner import GENERIC_FOLDERS, FoundBook
from shelftidy.tags import read_tags
from shelftidy.template import FIELDS

Source = Literal[
    "tags",
    "folder name",
    "file name",
    "parent folder",
    "Open Library",
    "Open Library (local copy)",
]

#: A function that reads one file's tags into a dict (tags.read_tags, or a fake in tests).
TagReader = Callable[[Path], dict[str, str]]


@dataclass(frozen=True)
class Detail:
    value: str
    source: Source


@dataclass(frozen=True)
class Book:
    """A book found on disk, plus everything we worked out about it."""

    found: FoundBook
    details: dict[str, Detail] = field(default_factory=dict)  # only details we know

    def fields(self) -> dict[str, str]:
        """Just the values, ready for template.render()."""
        return {name: detail.value for name, detail in self.details.items()}

    def get(self, name: str) -> str | None:
        detail = self.details.get(name)
        return detail.value if detail else None


def describe_book(found: FoundBook, root: Path, read: TagReader = read_tags) -> Book:
    """Work out the details of one book found by the scanner.

    ``root`` is the folder that was scanned; parent folders above it are never used.
    """
    details: dict[str, Detail] = {}

    def offer(name: str, value: str | None, source: Source) -> None:
        """Use ``value`` for ``name`` unless an earlier (better) source gave one."""
        if value and value.strip() and name not in details:
            details[name] = Detail(value.strip(), source)

    # 1. Tags
    tags = read(found.files[0])
    author = normalise_author(remove_contributors(tags.get("author", "")))
    offer("author", author, "tags")
    offer("series", remove_junk(tags.get("series", "")), "tags")
    for name in ("narrator", "series_number", "genre", "year"):
        offer(name, tags.get(name), "tags")

    title = tags.get("album")
    if not title and len(found.files) == 1:  # a single-file book's own title tag
        title = tags.get("track_title")
    if title and any(ch.isalpha() for ch in title):  # " - 06/16" is a track number
        # The title tag often holds more than the title: "Mistborn 01 - ...",
        # "(A Court of Thorns and Roses #2)", "Part 1", "(Unabridged)"...
        from_title = parse_tag_title(title, author or None)
        for name in ("title", "series", "series_number", "year", "narrator"):
            offer(name, getattr(from_title, name), "tags")

    # 2. The book's own folder or file name
    if found.kind == "folder":
        guess, source = parse_name(found.path.name), "folder name"
    else:
        guess, source = parse_file_name(found.files[0]), "file name"
    for name in FIELDS:
        offer(name, getattr(guess, name, None), source)

    # 3. Parent folders, e.g. Author/Series/Book
    known = {name: detail.value for name, detail in details.items()}
    for name, value in _from_parent_folders(found, root, known).items():
        offer(name, value, "parent folder")

    return Book(found, details)


def describe_books(found_books: list[FoundBook], root: Path, read: TagReader = read_tags):
    """``describe_book`` for a whole list."""
    return [describe_book(found, root, read) for found in found_books]


def _from_parent_folders(found: FoundBook, root: Path, known: dict[str, str]) -> dict[str, str]:
    """Guess author (and maybe series) from the folders above the book.

    - ``Author/Book``: the parent is the author.
    - ``Author/Series/Book``: the parent is the series (and the grandparent the
      author) when the parent's name matches the series we already know, or when
      we know the book's number in a series but not the series' name.
    """
    book_folder = found.path if found.kind == "folder" else found.path / found.files[0].name
    try:
        above = book_folder.relative_to(root).parts[:-1]  # folders between root and book
    except ValueError:  # not inside root
        return {}
    above = [name for name in above if name.strip().casefold() not in GENERIC_FOLDERS]
    if not above:
        return {}

    series = known.get("series")
    parent_is_series = (series and above[-1].casefold() == series.casefold()) or (
        known.get("series_number") and not series
    )
    if parent_is_series:
        result = {"series": above[-1]}
        if len(above) >= 2:
            result["author"] = normalise_author(above[-2])
        return result
    return {"author": normalise_author(above[-1])}


# --- Open Library (skipped with --offline) ---

#: Finds a book on Open Library from its title and author (OpenLibrary.find_work).
FindWork = Callable[[str, str | None], Work | None]


def add_online_details(
    books: list[Book],
    find: FindWork,
    on_book: Callable[[], None] | None = None,
    source: Source = "Open Library",
) -> list[Book]:
    """Improve each book with what Open Library knows about it.

    - Books whose **tags already give everything** Open Library could add (author,
      series and number, genre) aren't looked up at all.
    - Details that are still **missing** are filled in: author, series and number,
      genre.
    - A title or author that was only **guessed from a name** (not from tags) is
      replaced by Open Library's spelling, e.g. "dune messiah" -> "Dune Messiah".
    - **Tags are kept**, except that a tag title with extra bits around the real
      title is trimmed: "F1- Assassin's Apprentice" -> "Assassin's Apprentice".
    - Finally, series names are made consistent (see ``unify_series``).
    """
    improved = []
    for book in books:
        title = book.get("title")
        work = find(title, book.get("author")) if title and _worth_looking_up(book) else None
        improved.append(_with_work(book, work, source) if work else book)
        if on_book:
            on_book()
    return unify_series(improved)


def _worth_looking_up(book: Book) -> bool:
    """False if the tags already give everything Open Library could add.

    Tags always win (see ``_with_work``), so asking would change nothing, apart
    from perhaps trimming a tagged title, which isn't worth a request.
    """
    wanted = ("author", "series", "series_number", "genre")
    return any(name not in book.details or book.details[name].source != "tags" for name in wanted)


def _with_work(book: Book, work: Work, source: Source = "Open Library") -> Book:
    details = dict(book.details)

    def use(name: str, value: str | None) -> None:
        if value:
            details[name] = Detail(value, source)

    title = details["title"]
    ours, theirs = simplify(title.value), simplify(work.title)
    if title.source != "tags":
        # A guess from a name: use Open Library's spelling, unless ours only
        # differs in punctuation and already has proper capitals.
        if ours != theirs or title.value in (title.value.lower(), title.value.upper()):
            use("title", work.title)
    elif ours != theirs and f" {theirs} " in f" {ours} ":
        use("title", work.title)  # a tag with extra bits around the real title

    author = details.get("author")
    if author is None:
        use("author", work.author)
    elif author.source != "tags" and work.author and author.value != work.author:
        use("author", work.author)  # e.g. "frank herbert" -> "Frank Herbert"

    series = details.get("series")
    if work.series and series is None:
        use("series", work.series)
        if "series_number" not in details:
            use("series_number", work.series_number)
    elif work.series and series and simplify(series.value) == simplify(work.series):
        if "series_number" not in details:
            use("series_number", work.series_number)

    if "genre" not in details:
        use("genre", work.genre)
    return Book(book.found, details)


def unify_series(books: list[Book]) -> list[Book]:
    """Spell each series the same way for all of an author's books.

    If one book's tags say "Old Kingdom" and Open Library says "The Old Kingdom"
    for another, they'd end up in two different folders. The spelling from tags
    wins (then the most common one).
    """
    groups: dict[tuple[str, str], list[Detail]] = defaultdict(list)
    for book in books:
        series = book.details.get("series")
        if series:
            groups[_series_key(book, series)].append(series)

    spelling = {}
    for key, details in groups.items():
        from_tags = [d.value for d in details if d.source == "tags"]
        spelling[key] = Counter(from_tags or [d.value for d in details]).most_common(1)[0][0]

    result = []
    for book in books:
        series = book.details.get("series")
        if series:
            best = spelling[_series_key(book, series)]
            if best != series.value:
                book = Book(book.found, {**book.details, "series": Detail(best, series.source)})
        result.append(book)
    return result


def _series_key(book: Book, series: Detail) -> tuple[str, str]:
    return name_key(book.get("author") or ""), simplify(series.value)
