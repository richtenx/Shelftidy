"""Look books up on Open Library (https://openlibrary.org), a free, open book catalogue.

Used unless ``--offline`` is given. For each book, Shelftidy sends the title and author it
has worked out (nothing else) to Open Library's search, and gets back what Open
Library knows: the proper title and author, series and number, and genre.
(Not the year: its catalogue has too many stray dates, and the year ends up in
folder names.)

Being polite to a free service, following https://openlibrary.org/developers/api:

- One request at a time, never several at once.
- Requests say they come from Shelftidy. If the SHELFTIDY_CONTACT environment
  variable is set (e.g. to an email address), it's added, as Open Library asks of
  programs that make many requests.
- At most one request per second, or three with contact details: Open Library's
  limits for anonymous and identified programs.
- If Open Library says it's busy (HTTP 429 or 503), Shelftidy waits as long as it
  asks (its Retry-After header), slows down for the rest of the run, and stops
  asking if it's told to wait more than a minute.
- Answers are remembered on this computer for 30 days (see ``Cache``), so running
  scan, then preview, then organise only asks once.

Open Library's data is patchy, so ``find_work`` only returns a match it's confident
about (see ``_pick``). If Open Library can't be reached, lookups just return
nothing and Shelftidy carries on as if offline.
"""

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from platformdirs import user_cache_dir

from shelftidy import __version__
from shelftidy.names import format_number

SEARCH_URL = "https://openlibrary.org/search.json"
FIELDS = "key,title,author_name,edition_count,series_name,series_position,genre_name,subject"
CACHE_DAYS = 30
SECONDS_BETWEEN_REQUESTS = 1.0  # Open Library's limit: 1 request a second...
SECONDS_BETWEEN_IDENTIFIED_REQUESTS = 0.34  # ...or 3 with contact details
SLOWEST = 10.0  # seconds between requests, at most, after being told to slow down
BUSY = {429, 503}  # "Too Many Requests", "Service Unavailable"
BUSY_WAIT = 10.0  # seconds, when Open Library says it's busy but not for how long
LONGEST_WAIT = 60.0  # asked to wait longer: stop asking for this run
BUSY_RETRIES = 3
TIMEOUT_SECONDS = 15
GIVE_UP_AFTER_FAILURES = 3  # in a row: Open Library is probably unreachable

#: Fetches a URL and returns the decoded JSON (or raises OSError / ValueError).
Fetch = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class Work:
    """What Open Library knows about one book."""

    key: str  # e.g. "/works/OL893415W"
    title: str
    author: str | None
    series: str | None
    series_number: str | None
    genre: str | None


class Mode(StrEnum):
    """Where Shelftidy looks books up (the --mode option)."""

    ONLINE = "online"  # openlibrary.org
    OFFLINE = "offline"  # nowhere: only what's in the files
    DUMP = "dump"  # a local copy built from Open Library's data dumps (localdb.py)


class Searcher:
    """Anything that answers Open Library searches with search.json-style docs.

    ``OpenLibrary`` asks openlibrary.org; ``localdb.LocalCopy`` asks a local copy.
    Both decide which result is the book in the same way (``find_work``).
    """

    unreachable = False  # True once it has stopped answering (see the subclasses)
    busy = False

    def search(self, params: dict[str, str]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def find_work(self, title: str, author: str | None) -> Work | None:
        """The book Open Library has for ``title`` (and ``author``), if it's sure."""
        title = _query_title(title)
        if not title:
            return None
        if author:
            first_author = re.split(r"\s*&\s*", author)[0]  # "A & B": search for A
            searches = [
                {"title": title, "author": first_author},
                {"q": f"{title} {first_author}"},  # looser: finds slightly different spellings
            ]
        else:
            searches = [{"title": title}, {"q": title}]
        main_title = title.split(": ")[0].strip()
        if main_title != title and len(main_title) >= 4:  # without a subtitle
            searches.append({**searches[0], "title": main_title})
        for params in searches:
            docs = self.search(params)
            work = _pick(docs, title, author, loose="q" in params)
            if work:
                return work
        return None


class OpenLibrary(Searcher):
    """Searches Open Library, remembering answers and pacing requests."""

    def __init__(
        self,
        cache: "Cache | None" = None,
        fetch: Fetch | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = cache
        self._fetch = fetch or _fetch_json
        self._sleep = sleep
        self._clock = clock
        # Seconds between requests; doubled each time Open Library says it's busy.
        self.gap = SECONDS_BETWEEN_IDENTIFIED_REQUESTS if contact() else SECONDS_BETWEEN_REQUESTS
        self._last_request = -SLOWEST
        self._failures = 0
        self.unreachable = False  # True once Shelftidy has stopped asking (see below)
        self.busy = False  # True if that's because Open Library asked it to wait
        self.requests = 0  # actually sent (not answered from the cache)

    def _pace(self) -> None:
        """Wait until it's been ``gap`` seconds since the last request started."""
        wait = self.gap - (self._clock() - self._last_request)
        if wait > 0:
            self._sleep(wait)
        self._last_request = self._clock()
        self.requests += 1

    def _failed(self) -> list[dict[str, Any]]:
        self._failures += 1
        if self._failures >= GIVE_UP_AFTER_FAILURES:
            self.unreachable = True
        return []

    def search(self, params: dict[str, str]) -> list[dict[str, Any]]:
        """Raw search results (docs) for ``params``; empty if anything goes wrong."""
        url = f"{SEARCH_URL}?{urllib.parse.urlencode({**params, 'fields': FIELDS, 'limit': 5})}"
        if self.cache is not None:
            cached = self.cache.get(url)
            if cached is not None:
                return cached
        if self.unreachable:
            return []

        for attempt in range(BUSY_RETRIES + 1):
            self._pace()
            try:
                docs = list(self._fetch(url).get("docs", []))
                break
            except urllib.error.HTTPError as error:
                if error.code not in BUSY:
                    return self._failed()
                # Open Library is asking Shelftidy to back off.
                self.gap = min(self.gap * 2, SLOWEST)
                wait = _retry_after(error.headers)
                if wait > LONGEST_WAIT or attempt == BUSY_RETRIES:
                    self.unreachable = self.busy = True
                    return []
                self._sleep(wait)
            except (OSError, ValueError):
                return self._failed()
        self._failures = 0
        if self.cache is not None:
            self.cache.put(url, docs)
        return docs


class Cache:
    """Open Library answers saved in one JSON file, each kept for CACHE_DAYS."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self.path = path or Path(user_cache_dir("shelftidy", appauthor=False)) / "openlibrary.json"
        self._clock = clock
        self._entries: dict[str, dict[str, Any]] = {}
        self._changed = False
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self._entries = loaded
        except (OSError, ValueError):
            pass  # no cache yet, or a damaged one: start afresh

    def get(self, url: str) -> list[dict[str, Any]] | None:
        entry = self._entries.get(url)
        if not entry or self._clock() - entry.get("saved", 0) > CACHE_DAYS * 86400:
            return None
        return entry.get("docs")

    def put(self, url: str, docs: list[dict[str, Any]]) -> None:
        self._entries[url] = {"saved": self._clock(), "docs": docs}
        self._changed = True

    def save(self) -> None:
        """Write the cache to disk (via a temporary file, so it's never half-written)."""
        if not self._changed:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps(self._entries, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
            self._changed = False
        except OSError:
            pass  # not being able to save the cache only makes the next run slower


def contact() -> str:
    """Contact details to send to Open Library (SHELFTIDY_CONTACT), or ""."""
    return os.environ.get("SHELFTIDY_CONTACT", "").strip()


def user_agent() -> str:
    return f"Shelftidy/{__version__}" + (f" ({contact()})" if contact() else "")


def _retry_after(headers: Any) -> float:
    """Seconds to wait, from a Retry-After header: "120", or a date and time."""
    value = (headers.get("Retry-After") if headers else None) or ""
    if value.strip().isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return BUSY_WAIT
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _fetch_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent()})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


# --- choosing the right result ---


def _pick(docs: list[dict[str, Any]], title: str, author: str | None, loose: bool) -> Work | None:
    """The result that is clearly our book, or None.

    - If we know the author, one of the result's authors must match it, and the
      titles must be nearly the same (or Open Library's title must appear inside
      ours, as in "F1- Assassin's Apprentice").
    - If we don't, the titles must be exactly the same once punctuation and case
      are ignored, and longer than one word ("It" could be anything).
    - In a general (``loose``) search without an author, our "title" may really be
      a whole file name like "Dune Messiah Frank Herbert": then both the result's
      title and one of its authors must appear in it.
    Among the good results, the one with the most editions wins.
    """
    ours = simplify(title)
    good = []
    for doc in docs:
        theirs = simplify(doc.get("title", ""))
        if not theirs:
            continue
        if author:
            if _author_index(doc, author) is None:
                continue
            similar = SequenceMatcher(None, ours, theirs).ratio() >= 0.85
            if not (similar or _contains(ours, theirs)):
                continue
        elif loose:
            if not (_contains(ours, theirs) and _author_named_in(doc, ours) is not None):
                continue
        elif theirs != ours or len(ours.split()) < 2:
            continue
        good.append(doc)
    if not good:
        return None
    best = max(good, key=lambda doc: doc.get("edition_count", 0))
    return _work(best, author, ours if loose and not author else None)


def _work(doc: dict[str, Any], author: str | None, file_name: str | None = None) -> Work:
    authors = doc.get("author_name") or []
    if author:
        index = _author_index(doc, author)
    elif file_name:
        index = _author_named_in(doc, file_name)
    else:
        index = 0
    name = authors[index] if authors and index is not None else None
    if name and not _has_latin_letters(name):
        name = None  # e.g. a Russian spelling for a book we know by its English title
    series = (doc.get("series_name") or [None])[0]
    position = (doc.get("series_position") or [None])[0]
    number = (
        format_number(position) if position and re.fullmatch(r"\d+(\.\d+)?", position) else None
    )
    return Work(
        key=doc.get("key", ""),
        title=doc.get("title", "").strip(),
        author=name,
        series=series.strip() if series else None,
        series_number=number if series else None,
        genre=genre_of(doc),
    )


def _author_index(doc: dict[str, Any], author: str) -> int | None:
    """Which of the result's authors is ``author`` (or the first of "A & B")."""
    wanted = [name_key(a) for a in re.split(r"\s*&\s*", author) if a.strip()]
    for index, name in enumerate(doc.get("author_name") or []):
        key = name_key(name)
        if any(SequenceMatcher(None, key, w).ratio() >= 0.85 for w in wanted):
            return index
    return None


def _author_named_in(doc: dict[str, Any], text: str) -> int | None:
    """Which of the result's authors appears in ``text`` (simplified), first or last name first."""
    for index, name in enumerate(doc.get("author_name") or []):
        words = simplify(name, drop_article=False).split()
        if len(words) >= 2 and (
            _contains(text, " ".join(words)) or _contains(text, " ".join(words[-1:] + words[:-1]))
        ):
            return index
    return None


def _contains(text: str, phrase: str) -> bool:
    """True if the (simplified) ``phrase`` appears in ``text`` as whole words."""
    return len(phrase) >= 4 and f" {phrase} " in f" {text} "


def name_key(name: str) -> str:
    """Name words in order, so "Herbert, Frank" and "Frank Herbert" compare equal."""
    return " ".join(sorted(simplify(name, drop_article=False).split()))


# --- genres ---

# Story genres, and the words in Open Library's genres or subjects that suggest them.
_STORY_GENRES = {
    "Science Fiction": ("science fiction", "sci-fi", "science-fiction"),
    "Fantasy": ("fantasy",),
    "Horror": ("horror",),
    "Mystery": ("mystery", "detective"),
    "Thriller": ("thriller", "suspense"),
    "Romance": ("romance", "love stories"),
    "Historical Fiction": ("historical fiction",),
    "Biography": ("biography", "autobiography", "memoir"),
    "History": ("history",),
    "Self-Help": ("self-help", "self help"),
    "Business": ("business", "management"),
    "Poetry": ("poetry",),
    "Humour": ("humor", "humour"),
}
# Who a book is for, rather than what it is: only used when nothing above matches.
_AUDIENCE_GENRES = {
    "Young Adult": ("young adult",),
    "Children's": ("juvenile", "children's"),
}


def genre_of(doc: dict[str, Any]) -> str | None:
    """One simple genre for a result.

    Open Library's own genres come first, in its order (Sabriel: "Fantasy",
    "Sci-Fi" -> Fantasy). Otherwise its subjects vote: the genre suggested by the
    most subjects wins, earlier subjects breaking ties.
    """
    for genres in (_STORY_GENRES, _AUDIENCE_GENRES):
        for text in _texts(doc, "genre_name"):
            for genre in _genres_in(text, genres):
                return genre
        votes: Counter[str] = Counter()
        first_seen: dict[str, int] = {}
        for position, text in enumerate(_texts(doc, "subject")[:30]):  # main subjects first
            for genre in _genres_in(text, genres):
                votes[genre] += 1
                first_seen.setdefault(genre, position)
        if votes:
            return max(votes, key=lambda g: (votes[g], -first_seen[g]))
    return None


def suggests_genre(text: str) -> bool:
    """True if ``text`` (a subject) has a word ``genre_of`` looks for."""
    folded = text.casefold()
    return any(_genres_in(folded, genres) for genres in (_STORY_GENRES, _AUDIENCE_GENRES))


def _texts(doc: dict[str, Any], field: str) -> list[str]:
    return [t.casefold() for t in doc.get(field) or [] if isinstance(t, str)]


def _genres_in(text: str, genres: dict[str, tuple[str, ...]]) -> list[str]:
    return [genre for genre, words in genres.items() if any(word in text for word in words)]


# --- comparing text ---

_NOT_WORD = re.compile(r"[\W_]+")
_ARTICLE = re.compile(r"^(?:the|a|an) ")


def simplify(text: str, drop_article: bool = True) -> str:
    """Lower case, accents and punctuation removed, no leading "The": for comparing."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("’", "").replace("'", "")  # "Anarchist’s" == "Anarchists"
    simple = _NOT_WORD.sub(" ", text.casefold()).strip()
    return _ARTICLE.sub("", simple) if drop_article else simple


# A code in front of a title: "F1- ", "CD2 - ", "01 - ", "3. " (but not "2001: ")
_CODE = re.compile(r"^(?:[A-Za-z]{1,3}\d{1,2}\s*[-_.:]|\d{1,3}\s*[-_.])\s*")


def _query_title(title: str) -> str:
    """The title to search for, without a code like "F1-" or "01 -" in front."""
    return _CODE.sub("", title.strip()).strip() or title.strip()


def _has_latin_letters(text: str) -> bool:
    return any("LATIN" in unicodedata.name(ch, "") for ch in text if ch.isalpha())
