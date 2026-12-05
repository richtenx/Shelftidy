"""Guess book details (author, title, series...) from folder and file names.

This is the fallback for when audio files have no tags. It understands the most
common ways people name audiobook folders, for example::

    Frank Herbert - Dune
    Frank_Herbert - Dune (Unabridged) [MP3] (1965)
    Frank Herbert - Dune #2 - Dune Messiah
    Frank Herbert - 1965 - Dune
    Herbert, Frank - Dune
    Dune Messiah (Dune, Book 2)
    Dune by Frank Herbert
    Vol 1 - 1994 - Wizard's First Rule {Sam Tsoutsouvas}    (Audiobookshelf style)

How a name is read, step by step:

1. Tidy up: underscores become spaces, long dashes become " - ".
2. Pull out the bracketed bits: ``{Narrator}``, ``(Read by X)``, ``(1965)``,
   ``(Dune #2)``. Junk such as ``(Unabridged)`` or ``[MP3]`` is thrown away.
3. Split the rest on " - " into pieces. A piece that is only a year, only a number
   (``Vol 2``, ``01``) or a series with a number (``Dune #2``) is recognised as such.
   **The last piece is always the title**, so ``George Orwell - 1984`` still works.
4. What's left: one piece is the title, two pieces are author and title, more than
   two are the author and then a title that contains " - ".

Anything that can't be worked out is ``None`` (meaning "unknown"). This module
never raises an error for a strange name.
"""

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class NameGuess:
    """What we could work out from a name. ``None`` means "unknown"."""

    author: str | None = None
    title: str | None = None
    series: str | None = None
    series_number: str | None = None
    narrator: str | None = None
    year: str | None = None


#: File extensions of audio files (stripped before reading a file name).
AUDIO_EXTENSIONS = {".mp3", ".m4b", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma"}

# Regular expressions (patterns for finding text). (?i) means "ignore upper/lower case".
_CURLY = re.compile(r"\{([^{}]*)\}")  # {Narrator}
_BRACKETS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")  # (anything) or [anything]
_LONG_DASH = re.compile(r"\s+[–—]\s+")  # " – " or " — "
_SPACES = re.compile(r"\s+")
_YEAR = re.compile(r"^(1[5-9]\d\d|20\d\d)$")  # 1500-2099
_NARRATOR = re.compile(r"(?i)^(?:read|narrated)\s+by\s+(.+)$")
_JUNK = re.compile(
    r"""(?ix)^(
        un-?abridged | abridged | audio\s*book | retail
      | mp3 | m4b | m4a | aac | flac | ogg | opus
      | \d{2,3}\s*k(bps)?                     # 64k, 128 kbps
      | (asin\s*)?B0[0-9A-Z]{8}               # Amazon/Audible ID like B00ABC1234
      | .*audio                               # publisher: "Tantor Audio", "HarperAudio"
    )$"""
)
# "#2", "Book 2", "Bk. 2", "Vol 2", "Vol. 2", "Volume 2" (but not a bare "2")
_NUMBER = r"(?:\#\s*|(?:book|bk\.?|vol\.?|volume)\s*)(?P<number>\d+(?:\.\d+)?)"
_NUMBER_ONLY = re.compile(rf"(?i)^{_NUMBER}$")  # "Vol 1"
_BARE_NUMBER = re.compile(r"^(?P<number>\d{1,3}(?:\.\d+)?)$")  # "01" as in "01 - Dune"
_SERIES_AND_NUMBER = re.compile(rf"(?i)^(?P<series>.+?),?\s+{_NUMBER}$")  # "Dune #2"
# "Mistborn 01" in "Brandon Sanderson - Mistborn 01 - The Final Empire" (middle pieces only)
_SERIES_BARE_NUMBER = re.compile(r"^(?P<series>.*\D)\s+(?P<number>\d{1,3}(?:\.\d+)?)$")
# "The Dungeon Anarchist's Cookbook: Dungeon Crawler Carl, Book 3"
_COLON_SERIES = re.compile(rf"(?i):\s*(?P<series>[^:]+?),?\s+{_NUMBER}\s*$")
# "Part 1", ", Part 2", ": Pt.1", "Part 3 of 5": one part of a book split into files
_PART = re.compile(r"(?i)[\s,:-]*\b(?:part|pt)\.?\s*\d+(?:\s*of\s*\d+)?\b")
# People who aren't authors: "Susan Bernofsky (translator)"
_ROLE = re.compile(
    r"(?i)[(\[]\s*(?:translator|translated by|editor|edited by|foreword|introduction"
    r"|afterword|contributor|illustrator|narrator|adapter|adaptation)\s*[)\]]"
)
# Little words allowed in lower case inside an author's name: "Ursula le Guin"
_NAME_PARTICLES = {"de", "van", "von", "der", "den", "le", "la", "du", "da", "di", "del"}


def parse_name(name: str, *, split: bool = True, title_by_author: bool = True) -> NameGuess:
    """Guess book details from a folder name such as ``Author - Series #2 - Title``.

    ``split=False`` reads the whole name as a title (with " - " kept), and
    ``title_by_author=False`` stops "Title by Author" being split up.
    """
    text = _tidy(name)
    found: dict[str, str] = {}

    text = _pull_out_curly_narrator(text, found)
    text = _pull_out_brackets(text, found)

    pieces = [p.strip(" -") for p in text.split(" - ")] if split else [text]
    pieces = [p for p in pieces if p and not _JUNK.match(p)]  # "Dune - Unabridged"
    leftover = _classify_pieces(pieces, found)

    if len(leftover) == 1:
        title, author = leftover[0], None
        if title_by_author:
            title, author = _split_title_by_author(title)
        found["title"] = title
        if author:
            found.setdefault("author", author)
    elif len(leftover) >= 2:
        found["author"] = leftover[0]
        found["title"] = " - ".join(leftover[1:])

    if "title" in found:
        found["title"] = _tidy_title(found["title"], found)
    if "author" in found:
        found["author"] = normalise_author(found["author"])
    return NameGuess(**found)


def parse_file_name(file_name: str | Path) -> NameGuess:
    """Like ``parse_name``, but first removes an audio extension such as ``.m4b``.

    Only known audio extensions are removed, so ``Dr. Who - Title`` isn't mistaken
    for a file called "Dr" with the extension " Who - Title".
    """
    name = Path(file_name).name
    path = Path(name)
    if path.suffix.lower() in AUDIO_EXTENSIONS:
        name = path.stem
    return parse_name(name)


def parse_tag_title(title: str, author: str | None = None) -> NameGuess:
    """Read extra details out of a title (album) tag.

    Tags are often filled in carelessly, for example
    ``Brandon Sanderson - Mistborn 01 - The Final Empire`` or
    ``A Court of Mist and Fury: Part 1 (A Court of Thorns and Roses #2)``.

    The name is only split at " - " when its first piece is the book's known
    ``author``; otherwise " - " is treated as part of the title, as in
    "Wizards First Rule - A Really Good Subtitle".
    """
    guess = parse_name(title, title_by_author=False)
    if guess.author is None:
        return guess
    if author and guess.author.casefold() == normalise_author(author).casefold():
        return guess
    return parse_name(title, split=False, title_by_author=False)


def remove_contributors(people: str) -> str:
    """Drop translators, editors and so on from an author list.

    "Franz Kafka, Susan Bernofsky (translator)" becomes "Franz Kafka". Lists
    without such notes are returned unchanged.
    """
    if not _ROLE.search(people):
        return people
    parts = [p.strip() for p in re.split(r"\s*(?:[,;&]|\band\b)\s*", people)]
    kept = [p for p in parts if p and not _ROLE.search(p)]
    if kept:
        return " & ".join(kept)
    # Everyone listed is a contributor: keep the names, just drop the notes.
    return _SPACES.sub(" ", _ROLE.sub("", people)).strip()


def remove_part_markers(text: str) -> str:
    """Remove "Part 1", "Pt.2", "Part 3 of 5" from a title.

    Used for books split into several files, so all the parts end up with the
    same title. If nothing would be left, the text is returned unchanged.
    """
    cleaned = _SPACES.sub(" ", _PART.sub(" ", text)).strip(" ,:-")
    return cleaned or text


def normalise_author(author: str) -> str:
    """Turn "Herbert, Frank" into "Frank Herbert", so both spellings share one folder.

    Only simple "Last, First" names are flipped: the surname must be one word, or
    a surname with a particle like "Le Guin". So two authors such as
    "Douglas Preston, Lincoln Child" are left exactly as they are.
    """
    author = _SPACES.sub(" ", author).strip()
    parts = [p.strip() for p in author.split(",")]
    if len(parts) != 2 or not all(parts):
        return author
    last, first = parts
    last_words, first_words = last.split(), first.split()
    surname_ok = len(last_words) == 1 or (
        len(last_words) == 2 and last_words[0].lower() in _NAME_PARTICLES
    )
    first_ok = 1 <= len(first_words) <= 3
    has_digits_or_joiner = any(ch.isdigit() for ch in author) or any(
        word in {"&", "and"} for word in author.lower().split()
    )
    if surname_ok and first_ok and not has_digits_or_joiner:
        return f"{first} {last}"
    return author


def remove_junk(text: str) -> str:
    """Remove junk like "(Unabridged)" or "[MP3]" from a tag value, keeping the rest.

    Unlike ``parse_name`` this doesn't split anything up, so "Dune: Book One" and
    "Dune (Dramatised)" stay as they are.
    """

    def drop_junk(match: re.Match[str]) -> str:
        inside = (match.group(1) or match.group(2) or "").strip()
        return " " if not inside or _JUNK.match(inside) else match.group(0)

    return _SPACES.sub(" ", _BRACKETS.sub(drop_junk, text)).strip()


def format_number(number: str) -> str:
    """Remove leading zeros from a series number: "02" -> "2", "01.5" -> "1.5"."""
    whole, dot, fraction = number.partition(".")
    whole = whole.lstrip("0") or "0"
    return f"{whole}.{fraction}" if dot else whole


def _tidy(name: str) -> str:
    text = name.replace("_", " ")
    # "Frank.Herbert.-.Dune" uses dots instead of spaces
    if " " not in text and text.count(".") >= 2:
        text = text.replace(".", " ")
    text = _LONG_DASH.sub(" - ", text)
    return _SPACES.sub(" ", text).strip()


def _pull_out_curly_narrator(text: str, found: dict[str, str]) -> str:
    def take(match: re.Match[str]) -> str:
        if match.group(1).strip():
            found.setdefault("narrator", match.group(1).strip())
        return " "

    return _SPACES.sub(" ", _CURLY.sub(take, text)).strip()


def _pull_out_brackets(text: str, found: dict[str, str]) -> str:
    def take(match: re.Match[str]) -> str:
        inside = (match.group(1) or match.group(2) or "").strip()
        if not inside or _JUNK.match(inside):
            return " "
        if _YEAR.match(inside) and "year" not in found:
            found["year"] = inside
            return " "
        if (narrator := _NARRATOR.match(inside)) and "narrator" not in found:
            found["narrator"] = narrator.group(1).strip()
            return " "
        if (series := _SERIES_AND_NUMBER.match(inside)) and "series" not in found:
            found["series"] = series.group("series").strip()
            found["series_number"] = format_number(series.group("number"))
            return " "
        return match.group(0)  # something else, e.g. "(Dramatised)": keep it

    return _SPACES.sub(" ", _BRACKETS.sub(take, text)).strip()


def _classify_pieces(pieces: list[str], found: dict[str, str]) -> list[str]:
    """Recognise year/number/series pieces; return the pieces that are left."""
    leftover = []
    for i, piece in enumerate(pieces):
        is_last = i == len(pieces) - 1
        if is_last:  # the last piece is always the title
            leftover.append(piece)
        elif _YEAR.match(piece) and "year" not in found:
            found["year"] = piece
        elif (
            number := _NUMBER_ONLY.match(piece) or _BARE_NUMBER.match(piece)
        ) and "series_number" not in found:
            found["series_number"] = format_number(number.group("number"))
        elif (series := _SERIES_AND_NUMBER.match(piece)) and "series" not in found:
            found["series"] = series.group("series").strip()
            found["series_number"] = format_number(series.group("number"))
        elif (
            i > 0  # a middle piece, between the author and the title
            and (series := _SERIES_BARE_NUMBER.match(piece))
            and "series" not in found
        ):
            found["series"] = series.group("series").strip()
            found["series_number"] = format_number(series.group("number"))
        elif (narrator := _NARRATOR.match(piece)) and "narrator" not in found:
            found["narrator"] = narrator.group(1).strip()
        else:
            leftover.append(piece)
    return leftover


def _tidy_title(title: str, found: dict[str, str]) -> str:
    """Remove "Part 1" markers and pull out a ": Series, Book 3" ending."""
    title = remove_part_markers(title)
    if "series" not in found and (series := _COLON_SERIES.search(title)):
        before = title[: series.start()].strip()
        if before:
            found["series"] = series.group("series").strip()
            found["series_number"] = format_number(series.group("number"))
            title = before
    return title


def _split_title_by_author(text: str) -> tuple[str, str | None]:
    """Split "Dune by Frank Herbert" into ("Dune", "Frank Herbert").

    Only when the part after "by" looks like a person's name (2-4 capitalised
    words), so "Stand by Me" and "Death by Chocolate" stay whole titles.
    """
    title, sep, author = text.rpartition(" by ")
    if not sep or not title.strip():
        return text, None
    words = author.split()
    capitalised = all(w[0].isupper() or w in _NAME_PARTICLES for w in words)
    if 2 <= len(words) <= 4 and capitalised and words[0][0].isupper():
        return title.strip(), author.strip()
    return text, None
