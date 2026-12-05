"""Read audiobook details from the tags inside audio files, using mutagen.

This is the only module that talks to mutagen, so the rest of Shelftidy works with
plain dictionaries and never needs to know how each file format stores its tags.

``read_tags`` returns a dictionary with any of these keys (missing ones are left out):

    album, track_title, author, narrator, series, series_number, genre, year

It deliberately does **not** decide the book's title. In audiobooks the album tag
is usually the book title and the title tag is usually the chapter name
("Chapter 01"), but a single-file .m4b often has the book title in both. Choosing
between them is metadata.py's job, because it knows how many files the book has.

Where each value is looked for, in order of preference:

=============  ===============================  ============================  ======================
Value          .mp3 (ID3)                       .m4b/.m4a (MP4)               .flac/.ogg/.opus
=============  ===============================  ============================  ======================
album          TALB                             ©alb                          ALBUM
track_title    TIT2                             ©nam                          TITLE
author         TPE2 (album artist), TPE1        aART, ©ART                    ALBUMARTIST, ARTIST
narrator       TXXX:NARRATOR, TCOM (composer)   NARRATOR, ©nrt, ©wrt          NARRATOR, COMPOSER
series         TXXX:SERIES, MVNM                SERIES, ©mvn                  SERIES, MOVEMENTNAME
series_number  TXXX:SERIES-PART, MVIN           SERIES-PART, ©mvi             SERIES-PART, MOVEMENT
genre          TCON                             ©gen                          GENRE
year           TDRC (or TYER)                   ©day                          DATE, YEAR
=============  ===============================  ============================  ======================

(.wma files are read too, using their WM/... equivalents.)

Two clean-ups: when there's no narrator tag, a comment starting "Read by X" or
"Narrated by X" supplies the narrator; and genres that say nothing useful, like
"Audiobook" or "Speech", are dropped (see ``GENERIC_GENRES``).

Reading never changes a file, and a file that can't be read gives an empty dictionary
instead of an error.
"""

import re
from collections.abc import Callable, Iterable
from pathlib import Path

import mutagen
from mutagen.asf import ASFTags
from mutagen.id3 import ID3
from mutagen.mp4 import MP4Tags

from shelftidy.names import format_number

#: Every key read_tags can return.
TAG_KEYS = (
    "album",
    "track_title",
    "author",
    "narrator",
    "series",
    "series_number",
    "genre",
    "year",
)

# Several people (e.g. two authors) are joined with " & ", which Audiobookshelf
# understands and which can't be mistaken for "Surname, First name".
_PEOPLE = {"author", "narrator"}

#: Genres that say nothing useful, treated as "no genre".
GENERIC_GENRES = {
    "audiobook",
    "audiobooks",
    "audio book",
    "audio books",
    "audio",
    "books",
    "book",
    "speech",
    "spoken word",
    "spoken & audio",
    "books & spoken",
    "other",
    "unknown",
}

_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# A comment that starts "Read by X" or "Narrated by X." (up to a full stop or bracket)
_NARRATOR_IN_COMMENT = re.compile(r"(?i)^\s*(?:read|narrated)\s+by[:\s]+([^.(\[\n]+)")

# Where to look for each value, per tag system (first match wins).
_ID3_KEYS = {
    "album": ["TALB"],
    "track_title": ["TIT2"],
    "author": ["TPE2", "TPE1"],
    "narrator": ["TXXX:NARRATOR", "TCOM"],
    "series": ["TXXX:SERIES", "MVNM"],
    "series_number": ["TXXX:SERIES-PART", "MVIN"],
    "genre": ["TCON"],
    "year": ["TDRC", "TYER"],
    "comment": ["COMM"],
}
_FREEFORM = "----:com.apple.iTunes:"  # how MP4 files store custom tags
_MP4_KEYS = {
    "album": ["©alb"],
    "track_title": ["©nam"],
    "author": ["aART", "©ART"],
    "narrator": [_FREEFORM + "NARRATOR", "©nrt", "©wrt"],
    "series": [_FREEFORM + "SERIES", "©mvn"],
    "series_number": [_FREEFORM + "SERIES-PART", "©mvi"],
    "genre": ["©gen"],
    "year": ["©day"],
    "comment": ["©cmt"],
}
_VORBIS_KEYS = {
    "album": ["ALBUM"],
    "track_title": ["TITLE"],
    "author": ["ALBUMARTIST", "ARTIST"],
    "narrator": ["NARRATOR", "COMPOSER"],
    "series": ["SERIES", "MOVEMENTNAME"],
    "series_number": ["SERIES-PART", "MOVEMENT"],
    "genre": ["GENRE"],
    "year": ["DATE", "YEAR"],
    "comment": ["COMMENT", "DESCRIPTION"],
}
_ASF_KEYS = {
    "album": ["WM/AlbumTitle"],
    "track_title": ["Title"],
    "author": ["WM/AlbumArtist", "Author"],
    "narrator": ["WM/Composer"],
    "genre": ["WM/Genre"],
    "year": ["WM/Year"],
    "comment": ["Description"],
}


def read_tags(path: str | Path) -> dict[str, str]:
    """Read the tags of one audio file into a plain dictionary (see module notes)."""
    try:
        audio = mutagen.File(path)
    except Exception:  # corrupt, unreadable or vanished file: treat as "no tags"
        return {}
    if audio is None or audio.tags is None:
        return {}

    tags = audio.tags
    if isinstance(tags, ID3):
        found = _lookup(_ID3_KEYS, _id3_values(tags))
    elif isinstance(tags, MP4Tags):
        found = _lookup(_MP4_KEYS, _mp4_values(tags))
    elif isinstance(tags, ASFTags):
        found = _lookup(_ASF_KEYS, _simple_values(tags))
    else:  # FLAC, Ogg Vorbis and Opus all use "Vorbis comments"
        found = _lookup(_VORBIS_KEYS, _simple_values(tags))
    return _tidy(found)


def read_album(path: str | Path) -> str | None:
    """Just the album tag, for grouping files into books (see scanner.py)."""
    return read_tags(path).get("album")


# --- turning each format's tags into {upper-case key: [text values]} ---


def _id3_values(tags: ID3) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for frame in tags.values():
        if frame.FrameID == "TXXX":
            key = f"TXXX:{frame.desc}"  # custom tags: "TXXX:SERIES"
        else:
            key = frame.FrameID
        if frame.FrameID == "TCON":
            texts = list(frame.genres)  # turns old numeric genres like "(18)" into "Rock"
        elif hasattr(frame, "text"):
            texts = [str(t) for t in frame.text]
        else:
            continue  # pictures, comments and other non-text frames
        values.setdefault(key, []).extend(texts)
    return values


def _mp4_values(tags: MP4Tags) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for key, items in tags.items():
        texts = []
        for item in items if isinstance(items, list) else [items]:
            if isinstance(item, bytes):  # custom tags are stored as raw bytes
                item = item.decode("utf-8", errors="replace")
            texts.append(str(item))
        values[key] = texts
    return values


def _simple_values(tags: Iterable) -> dict[str, list[str]]:
    """Vorbis comments and WMA tags: lists of (key, value) pairs."""
    values: dict[str, list[str]] = {}
    for key, value in tags.items() if hasattr(tags, "items") else tags:
        items = value if isinstance(value, list) else [value]
        values.setdefault(key, []).extend(str(v) for v in items)
    return values


# --- picking and cleaning values ---


def _lookup(where: dict[str, list[str]], values: dict[str, list[str]]) -> dict[str, list[str]]:
    # Tag names are compared ignoring case: files written by different programs
    # use "SERIES", "Series" or "series" for the same thing.
    by_upper: dict[str, list[str]] = {}
    for key, texts in values.items():
        by_upper.setdefault(key.upper(), []).extend(texts)

    found = {}
    for name, keys in where.items():
        for key in keys:
            texts = [t.strip() for t in by_upper.get(key.upper(), []) if t and t.strip()]
            if texts:
                found[name] = texts
                break
    return found


_CLEANERS: dict[str, Callable[[str], str | None]] = {
    "year": lambda text: m.group(1) if (m := _YEAR.search(text)) else None,
    # "2", "02", "2/7" (part 2 of 7), "Book 2" -> "2"
    "series_number": lambda text: (
        format_number(m.group(0)) if (m := _NUMBER.search(text)) else None
    ),
}


def _tidy(found: dict[str, list[str]]) -> dict[str, str]:
    # The comment isn't returned, but it may say who the narrator is.
    comments = found.pop("comment", [])
    if "narrator" not in found:
        for comment in comments:
            if match := _NARRATOR_IN_COMMENT.match(comment):
                found["narrator"] = [match.group(1)]
                break

    result = {}
    for name, texts in found.items():
        texts = [t.replace("\x00", "").strip() for t in texts]
        texts = list(dict.fromkeys(t for t in texts if t))  # drop blanks and repeats
        if not texts:
            continue
        text = " & ".join(texts) if name in _PEOPLE else texts[0]
        if name in _CLEANERS:
            text = _CLEANERS[name](text)
        if name == "genre" and text.casefold() in GENERIC_GENRES:
            continue
        if text:
            result[name] = text
    return result
