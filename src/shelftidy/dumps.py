"""Open Library's data dumps: downloading them, and building the local copy from them.

Open Library publishes everything it knows as monthly "dumps"
(https://openlibrary.org/developers/dumps), and asks programs that need a lot of
it to use them instead of its search. Shelftidy uses four:

    works      ~4 GB    titles, author keys, subjects, and Open Library's own
                        series and genre links
    editions   ~13 GB   which work each edition belongs to, its languages, and
                        free-text series from library catalogues
    authors    ~1 GB    author names
    other      ~6 MB    the names of series and genre tags (and other small things)

Each is a gzipped text file with one record per line: type, key, revision,
last modified, and the record as JSON, separated by tabs.

``build`` reads them with DuckDB (imported only there, so normal scans don't load
it) and writes ``openlibrary.sqlite`` (see localdb.py) into a temporary file that
replaces the old copy only when it's complete. ``download`` fetches a dump into a
``.part`` file that a later run continues with an HTTP Range request.
"""

import gzip
import json
import os
import re
import shutil
import ssl
import sys
import urllib.request
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shelftidy.localdb import DB_NAME, index_text
from shelftidy.openlibrary import simplify, suggests_genre, user_agent

KINDS = ("works", "editions", "authors", "other")
REQUIRED = ("works", "editions", "authors")
LATEST_URL = "https://openlibrary.org/data/ol_dump_{kind}_latest.txt.gz"
# Rough sizes from the dumps page, used only if the server doesn't say.
APPROXIMATE_SIZES = {
    "works": 4_200_000_000,
    "editions": 12_800_000_000,
    "authors": 800_000_000,
    "other": 6_000_000,
}
DUMP_NAME = re.compile(
    r"^ol_dump_(?P<kind>works|editions|authors|other)_(?P<month>\d{4}-\d{2}-\d{2})"
    r"(?P<sample>\.sample)?\.txt\.gz$"
)
OUTPUT_ROOM = 8_000_000_000  # bytes to allow for the finished local copy
TIMEOUT_SECONDS = 60
CHUNK = 1024 * 1024
BUILDING_SUFFIX = ".building"
TEMP_FOLDER = ".duckdb-tmp"
SAMPLE_BYTES_PER_LINE = 400  # plenty: real lines average 50-200 bytes compressed


class DumpError(Exception):
    """Something the user needs to know about, in plain words."""


@dataclass(frozen=True)
class Dump:
    """One dump file on the server."""

    kind: str
    url: str  # after redirects (archive.org)
    name: str  # e.g. "ol_dump_works_2026-11-30.txt.gz"
    month: str  # e.g. "2026-11-30"
    size: int
    size_known: bool  # False if it's only the approximate size


#: Opens a request like urllib.request.urlopen; tests pass a fake (default: urlopen).
Opener = Callable[..., Any]


# --- talking to the server ---


def _context() -> ssl.SSLContext:
    """Certificates are checked as usual, minus Python 3.13's extra-strict rule.

    archive.org's genuine GoDaddy chain includes an old root that Python's strict
    mode rejects ("Basic Constraints of CA cert not marked critical"), although
    browsers and curl accept it. The chain and the site name are still checked.
    """
    context = ssl.create_default_context()
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def urlopen(request: urllib.request.Request, timeout: float = TIMEOUT_SECONDS) -> Any:
    return urllib.request.urlopen(request, timeout=timeout, context=_context())


def _request(url: str, method: str = "GET", headers: dict[str, str] | None = None):
    return urllib.request.Request(
        url, method=method, headers={"User-Agent": user_agent(), **(headers or {})}
    )


def latest_dumps(opener: Opener | None = None, kinds: Iterable[str] = KINDS) -> list[Dump]:
    """The newest dumps: where they are, their month and size (one HEAD request each)."""
    opener = opener or urlopen
    dumps = []
    for kind in kinds:
        try:
            with opener(_request(LATEST_URL.format(kind=kind), "HEAD")) as response:
                url = response.geturl()
                length = response.headers.get("Content-Length")
        except OSError as error:
            raise DumpError(f"Couldn't find the latest {kind} dump: {error}") from None
        name = url.rsplit("/", 1)[-1]
        match = DUMP_NAME.match(name)
        if not match:
            raise DumpError(f"Unexpected download address for the {kind} dump: {url}")
        known = bool(length and length.isdigit())
        size = int(length) if known else APPROXIMATE_SIZES[kind]
        dumps.append(Dump(kind, url, name, match["month"], size, known))
    return dumps


def download(
    dump: Dump,
    folder: Path,
    opener: Opener | None = None,
    on_bytes: Callable[[int], None] | None = None,
) -> Path:
    """Download ``dump`` into ``folder``, continuing a ``.part`` file if there is one.

    The file is called ``<name>.part`` until it's complete. If this is stopped
    (Ctrl+C, a dropped connection), running it again continues where it stopped.
    ``on_bytes`` is told about every chunk, including what was already there.
    """
    opener = opener or urlopen
    target = folder / dump.name
    if target.exists() and (not dump.size_known or target.stat().st_size == dump.size):
        if on_bytes:
            on_bytes(target.stat().st_size)
        return target
    part = folder / (dump.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if dump.size_known and have > dump.size:
        part.unlink()  # can't be right: start again
        have = 0
    if not (dump.size_known and have == dump.size):
        headers = {"Range": f"bytes={have}-"} if have else {}
        with opener(_request(dump.url, headers=headers)) as response:
            status = getattr(response, "status", 200)
            if have and status != 206:  # the server sent the whole file instead
                have = 0
            if on_bytes and have:
                on_bytes(have)
            with open(part, "ab" if have else "wb") as file:
                while chunk := response.read(CHUNK):
                    file.write(chunk)
                    if on_bytes:
                        on_bytes(len(chunk))
    if dump.size_known and part.stat().st_size != dump.size:
        raise DumpError(
            f"The download of {dump.name} stopped early. Run the same command again to continue it."
        )
    os.replace(part, target)
    return target


def download_sample(dump: Dump, folder: Path, lines: int, opener: Opener | None = None) -> Path:
    """The first ``lines`` records of a dump, as a small complete file (for trying out).

    Only the start of the real file is downloaded (an HTTP Range request).
    """
    opener = opener or urlopen
    wanted = min(dump.size, lines * SAMPLE_BYTES_PER_LINE + 64 * 1024)
    request = _request(dump.url, headers={"Range": f"bytes=0-{wanted - 1}"})
    with opener(request) as response:
        compressed = response.read(wanted)
    text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(compressed)
    records = text.split(b"\n")[:-1][:lines]  # the last piece may be cut short
    target = folder / dump.name.replace(".txt.gz", ".sample.txt.gz")
    with gzip.open(target, "wb") as file:
        file.write(b"".join(record + b"\n" for record in records))
    return target


# --- finding dump files on disk ---


def find_dumps(paths: Iterable[Path]) -> dict[str, Path]:
    """The newest dump of each kind among ``paths`` (files, or folders to look in).

    A whole dump beats a sample (``--sample``) of the same month.
    """
    found: dict[str, tuple[tuple[str, bool], Path]] = {}
    for path in paths:
        candidates = sorted(path.iterdir()) if path.is_dir() else [path]
        for file in candidates:
            match = DUMP_NAME.match(file.name)
            if match and file.is_file():
                kind, rank = match["kind"], (match["month"], not match["sample"])
                if kind not in found or rank > found[kind][0]:
                    found[kind] = (rank, file)
    missing = [kind for kind in REQUIRED if kind not in found]
    if missing:
        raise DumpError(
            f"Couldn't find the {_and(missing)} dump{'s' if len(missing) > 1 else ''}. "
            "They're called like ol_dump_works_2026-11-30.txt.gz."
        )
    months = {found[kind][0][0] for kind in REQUIRED}
    if len(months) > 1:
        raise DumpError(
            "The dumps are from different months ("
            + ", ".join(f"{kind} {found[kind][0][0]}" for kind in REQUIRED)
            + "). Use files from one month."
        )
    return {kind: file for kind, (_, file) in found.items()}


def _and(words: list[str]) -> str:
    """["a", "b", "c"] -> "a, b and c"."""
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def dump_files_in(folder: Path) -> list[Path]:
    """Dump files (and unfinished downloads) Shelftidy may have put in ``folder``."""
    if not folder.is_dir():
        return []
    return sorted(
        file
        for file in folder.iterdir()
        if file.is_file() and DUMP_NAME.match(file.name.removesuffix(".part"))
    )


# --- disk space and memory ---


def space_needed(dumps: list[Dump], folder: Path) -> tuple[int, int]:
    """(bytes still to download, bytes needed on top of that while building)."""
    to_download = 0
    for dump in dumps:
        done = folder / dump.name
        part = folder / (dump.name + ".part")
        if done.exists():
            continue
        to_download += dump.size - (part.stat().st_size if part.exists() else 0)
    total = sum(dump.size for dump in dumps)
    return to_download, total + OUTPUT_ROOM  # DuckDB's working files + the result


def total_memory() -> int | None:
    """This computer's memory in bytes, if it can be found out."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong),
                    ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong),
                    ("available", ctypes.c_ulonglong),
                    ("total_page", ctypes.c_ulonglong),
                    ("available_page", ctypes.c_ulonglong),
                    ("total_virtual", ctypes.c_ulonglong),
                    ("available_virtual", ctypes.c_ulonglong),
                    ("available_extended", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.length = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.total)
            return None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None


def default_memory_limit() -> str:
    """About half this computer's memory, as DuckDB writes it (e.g. "8GB")."""
    memory = total_memory()
    if not memory:
        return "4GB"
    return f"{max(1, memory // 2 // 1_000_000_000)}GB"


def threads_for(memory_limit: str) -> int:
    """How many threads building uses: about one per 2 GB of ``memory_limit``.

    Each thread needs its own memory for grouping and joining, so with many cores
    and little memory, fewer threads finish where many run out of memory.
    """
    size = _gigabytes(memory_limit)
    if size is None:
        return 2
    return max(1, min(os.cpu_count() or 1, int(size // 2)))


def export_memory_limit(memory_limit: str) -> str:
    """The memory DuckDB may keep while the local copy is written: a quarter of the
    limit, at least 1 GB."""
    size = _gigabytes(memory_limit)
    return f"{max(1, int((size or 4) // 4))}GB"


def _gigabytes(memory_limit: str) -> float | None:
    """ "8GB" -> 8.0, "500MB" -> 0.5; None if it isn't written like that."""
    match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]i?B)\s*$", memory_limit, re.I)
    if not match:
        return None
    return float(match[1]) * {"K": 1e-6, "M": 1e-3, "G": 1, "T": 1000}[match[2][0].upper()]


# --- building ---


@dataclass
class BuildResult:
    path: Path
    rows: int
    size: int
    month: str


def build(
    files: dict[str, Path],
    folder: Path,
    min_editions: int = 2,
    keep_english: bool = True,
    memory_limit: str | None = None,
    sample: int | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_rows: Callable[[int, int], None] | None = None,
) -> BuildResult:
    """Build ``folder/openlibrary.sqlite`` from dump ``files`` ({"works": path, ...}).

    Works are kept if they have at least ``min_editions`` editions, or (with
    ``keep_english``) any English edition. It's built as a temporary file that
    replaces the old copy only once it's complete: if anything goes wrong, or the
    build is stopped, the old copy is left as it was.
    """
    import duckdb  # only needed here: it's big

    stage = on_stage or (lambda text: None)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / DB_NAME
    building = folder / (DB_NAME + BUILDING_SUFFIX)
    temp = folder / TEMP_FOLDER
    month = DUMP_NAME.match(files["works"].name)["month"]
    temp.mkdir(exist_ok=True)
    limit = memory_limit or default_memory_limit()
    # On disk, not in memory: DuckDB moves what doesn't fit in ``limit`` to disk.
    con = _open_build_database(
        duckdb,
        temp / "build.duckdb",
        {
            "memory_limit": limit,
            "threads": threads_for(limit),
            "temp_directory": str(temp / "spill"),
            "preserve_insertion_order": "false",
        },
    )
    # Only now, with this build's database open, is it safe to clear up.
    building.unlink(missing_ok=True)
    try:
        _transform(con, files, min_editions, keep_english, sample, stage)
        stage("Writing the local copy")
        # Writing streams one batch at a time: DuckDB needs less memory now, and
        # what it frees is left for SQLite and the rest of the computer.
        con.execute(f"SET memory_limit = '{export_memory_limit(limit)}'")
        rows = _export(con, building, month, min_editions, keep_english, sample, on_rows)
        con.close()
        os.replace(building, target)  # all or nothing
    except BaseException:
        con.close()
        building.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return BuildResult(target, rows, target.stat().st_size, month)


def _open_build_database(duckdb, path: Path, config: dict[str, str]):
    """Open the build's working database, starting afresh.

    Only one build can use it at a time: if another build (in another window,
    say) is using this folder, this stops with a message instead of touching
    that build's files. What a stopped or killed build left behind is deleted.
    """
    try:
        con = duckdb.connect(str(path), config=config)
    except duckdb.IOException as error:
        text = str(error).casefold()
        if any(sign in text for sign in ("another process", "lock", "already open")):
            raise DumpError(
                f"Another build of the local copy is already running in {path.parent.parent}. "
                "Wait for it to finish, or stop it, then try again."
            ) from None
        raise
    if con.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0]:
        con.close()  # left over from a build that was stopped: start again
        for leftover in (path, path.with_name(path.name + ".wal")):
            leftover.unlink(missing_ok=True)
        con = duckdb.connect(str(path), config=config)
    return con


def _source(path: Path | None, sample: int | None) -> str:
    """SQL reading a dump: five tab-separated columns per line, the last one JSON."""
    if path is None:
        nothing = "NULL::VARCHAR"
        return f"(SELECT {nothing} AS type, {nothing} AS key, {nothing} AS json WHERE false)"
    location = str(path).replace("'", "''")
    reader = (
        f"read_csv('{location}', delim='\t', quote='', escape='', header=false, "
        "auto_detect=false, compression='gzip', max_line_size=100000000, "
        "columns={'type': 'VARCHAR', 'key': 'VARCHAR', 'revision': 'VARCHAR', "
        "'modified': 'VARCHAR', 'json': 'VARCHAR'})"
    )
    return f"(SELECT * FROM {reader} LIMIT {int(sample)})" if sample else reader


def _transform(con, files, min_editions, keep_english, sample, stage) -> None:
    """Turn the dumps into DuckDB tables, one stage at a time.

    The tables are kept on disk (in the temporary folder), and each step only
    needs a little memory per row: the biggest steps are a plain scan of the
    editions and a count of them per work, which DuckDB can do partly on disk.
    Details (subjects, series texts, author names) are gathered only for the
    works that are kept.
    """
    src = {kind: _source(files.get(kind), sample) for kind in KINDS}
    stage("Reading authors")
    con.execute(f"""
        CREATE TABLE authors AS
        SELECT key, json_extract_string(json, '$.name') AS name
        FROM {src["authors"]} WHERE type = '/type/author'
    """)
    stage("Reading series and genre names")
    con.execute(f"""
        CREATE TABLE named AS
        SELECT type, key, json_extract_string(json, '$.name') AS name,
               json_extract_string(json, '$.tag_type') AS tag_type
        FROM {src["other"]} WHERE type IN ('/type/series', '/type/tag')
    """)
    stage("Reading editions (the biggest file: this takes the longest)")
    con.execute(f"""
        CREATE TABLE editions AS
        SELECT * FROM (
            SELECT json_extract_string(json, '$.works[0].key') AS work,
                   coalesce(list_contains(list_transform(
                       TRY_CAST(json_extract(json, '$.languages') AS JSON[]),
                       lambda x: json_extract_string(x, '$.key')), '/languages/eng'), false)
                       AS english,
                   TRY_CAST(json_extract(json, '$.series') AS VARCHAR[]) AS series
            FROM {src["editions"]} WHERE type = '/type/edition'
        ) WHERE work IS NOT NULL
    """)
    stage("Counting editions")
    con.execute("""
        CREATE TABLE edition_stats AS
        SELECT work, count(*) AS editions, bool_or(english) AS english
        FROM editions GROUP BY work
    """)
    stage("Reading works")
    if min_editions > 0:
        english = "true" if keep_english else "false"
        wanted = f"""AND key IN (
            SELECT work FROM edition_stats
            WHERE editions >= {int(min_editions)} OR ({english} AND english))"""
    else:
        wanted = ""  # every work
    con.execute(f"""
        CREATE TABLE kept AS
        SELECT w.*, coalesce(e.editions, 0) AS edition_count
        FROM (
            SELECT key,
                   json_extract_string(json, '$.title') AS title,
                   list_filter(list_transform(
                       TRY_CAST(json_extract(json, '$.authors') AS JSON[]),
                       lambda x: json_extract_string(x, '$.author.key')),
                       lambda k: k IS NOT NULL) AS author_keys,
                   (TRY_CAST(json_extract(json, '$.subjects') AS VARCHAR[]))[1:30] AS subjects,
                   json_extract_string(json, '$.series[0].series.key') AS series_key,
                   json_extract_string(json, '$.series[0].position') AS series_position,
                   TRY_CAST(json_extract(json, '$.genres') AS VARCHAR[]) AS genre_keys
            FROM {src["works"]} WHERE type = '/type/work' {wanted}
        ) AS w
        LEFT JOIN edition_stats AS e ON e.work = w.key
        WHERE w.title IS NOT NULL AND trim(w.title) <> ''
    """)
    stage("Adding author, series and genre names")
    con.execute("""
        CREATE TABLE kept_series_texts AS
        SELECT work AS key, list(series) AS texts
        FROM editions
        WHERE len(series) > 0
          AND work IN (SELECT key FROM kept WHERE series_key IS NULL)
        GROUP BY work
    """)
    con.execute("DROP TABLE editions")  # the biggest table: not needed any more
    con.execute("""
        CREATE TABLE kept_authors AS
        SELECT u.key, list(a.name ORDER BY u.i) AS names
        FROM (SELECT key, unnest(author_keys) AS author_key,
                     generate_subscripts(author_keys, 1) AS i FROM kept) AS u
        JOIN authors AS a ON a.key = u.author_key
        WHERE a.name IS NOT NULL
        GROUP BY u.key
    """)
    con.execute("""
        CREATE TABLE kept_genres AS
        SELECT u.key, list(DISTINCT n.name) AS names
        FROM (SELECT key, unnest(genre_keys) AS tag FROM kept) AS u
        JOIN named AS n ON n.key = u.tag AND n.type = '/type/tag' AND n.tag_type = 'genre'
        GROUP BY u.key
    """)


def _export(con, building, month, min_editions, keep_english, sample, on_rows) -> int:
    import sqlite3

    total = con.execute("SELECT count(*) FROM kept").fetchone()[0]
    cursor = con.execute("""
        SELECT k.key, k.title, a.names, k.edition_count, s.name, k.series_position,
               g.names, k.subjects, t.texts
        FROM kept AS k
        LEFT JOIN kept_authors AS a ON a.key = k.key
        LEFT JOIN kept_genres AS g ON g.key = k.key
        LEFT JOIN kept_series_texts AS t ON t.key = k.key
        LEFT JOIN named AS s ON s.key = k.series_key AND s.type = '/type/series'
    """)
    db = sqlite3.connect(building)
    try:
        db.executescript(f"""
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE works (
                rowid INTEGER PRIMARY KEY, key TEXT, title TEXT, author_name TEXT,
                edition_count INTEGER, series_name TEXT, series_position TEXT,
                genre_name TEXT, subject TEXT
            );
            CREATE VIRTUAL TABLE works_fts USING fts5(
                title, authors, content='', tokenize='unicode61 remove_diacritics 2'
            );
            CREATE TABLE info (name TEXT PRIMARY KEY, value TEXT);
            -- {total} works to write
        """)
        done = 0
        while batch := cursor.fetchmany(20_000):
            works, index = [], []
            for row in batch:
                done += 1
                work = _row(row)
                works.append((done, *work))
                index.append((done, index_text(work[1]), index_text(" ".join(row[2] or []))))
            db.executemany("INSERT INTO works VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", works)
            db.executemany("INSERT INTO works_fts (rowid, title, authors) VALUES (?, ?, ?)", index)
            db.commit()  # so SQLite doesn't hold the whole index in memory until the end
            if on_rows:
                on_rows(done, total)
        info = {
            "dump_month": month,
            "built": datetime.now(UTC).isoformat(timespec="seconds"),
            "rows": str(done),
            "min_editions": str(min_editions),
            "keep_english": "yes" if keep_english else "no",
            "sample": str(sample or ""),
        }
        db.executemany("INSERT INTO info VALUES (?, ?)", info.items())
        db.commit()
        # No ANALYZE: searches go straight to the full-text index, so SQLite's
        # statistics wouldn't help, and gathering them reads the whole file in
        # small random pieces, which takes hours on a USB hard disk.
    finally:
        db.close()
    return done


def _row(row: tuple) -> tuple:
    """One work, as the columns of the works table (after rowid)."""
    key, title, authors, editions, series, position, genres, subjects, series_texts = row
    if not series:
        series, position = edition_series(series_texts or [])
    kept_subjects = [s for s in (subjects or [])[:30] if isinstance(s, str) and suggests_genre(s)]
    return (
        key,
        title,
        _json(authors),
        editions,
        _json([series] if series else None),
        _json([position] if series and position else None),
        _json(genres),
        _json(kept_subjects),
    )


def _json(values: list | None) -> str | None:
    return json.dumps(values, ensure_ascii=False) if values else None


# --- series from editions (a careful fallback) ---

# Words that mark a publisher's or library's series rather than a story's.
_NOT_A_STORY_SERIES = (
    "large print",
    "classics",
    "library",
    "collection",
    "edition",
    "penguin",
    "paperback",
    "book club",
)
_NUMBER = re.compile(r"^(?:v|vol|volume|no|nr|bk|book|#)?\.?\s*(\d+(?:\.\d+)?)\.?$", re.I)
_IN_NAME = re.compile(
    r"^(?P<name>.+?)\s*(?:[;,]\s*|\s)(?:#|no\.?\s*|vol\.?\s*|volume\s+|book\s+|bk\.?\s*)"
    r"(?P<number>\d+(?:\.\d+)?)\)?\.?$",
    re.I,
)
_IN_BRACKETS = re.compile(r"^(?P<name>.+?)\s*\((?:book\s*|#|no\.?\s*)?(?P<number>\d+)\)$", re.I)


def parse_series(texts: list[str]) -> tuple[str, str | None] | None:
    """An edition's free-text series as (name, number), e.g.
    ["Old Kingdom ;", "1"] -> ("Old Kingdom", "1"); ["Dune Chronicles, #2"] ->
    ("Dune Chronicles", "2"); ["Star wars"] -> ("Star wars", None).
    """
    if not texts or not isinstance(texts[0], str) or not texts[0].strip():
        return None
    first = texts[0].strip()
    if first.endswith(";") and len(texts) > 1 and isinstance(texts[1], str):
        number = _NUMBER.match(texts[1].strip())
        return first.rstrip(" ;,."), number[1] if number else None
    for pattern in (_IN_NAME, _IN_BRACKETS):
        match = pattern.match(first.rstrip(" ;,"))
        if match:
            return match["name"].rstrip(" ;,.-"), match["number"]
    if ";" in first:
        name, _, rest = first.partition(";")
        number = _NUMBER.match(rest.strip())
        return name.strip().rstrip(",."), number[1] if number else None
    return first.rstrip(" ;,."), None


def edition_series(series_texts: list[list[str]]) -> tuple[str | None, str | None]:
    """The series most of a work's editions agree on, if it looks like a story series.

    At least two editions must give it, and its number is used only if every
    edition that gives a number gives the same one (and at least two do).
    """
    counts: Counter[str] = Counter()
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    numbers: dict[str, Counter[str]] = defaultdict(Counter)
    for texts in series_texts:
        parsed = parse_series(list(texts or []))
        if not parsed:
            continue
        name, number = parsed
        key = simplify(name)
        if not key or any(word in name.casefold() for word in _NOT_A_STORY_SERIES):
            continue
        counts[key] += 1
        spellings[key][name] += 1
        if number:
            numbers[key][number] += 1
    if not counts:
        return None, None
    key, count = max(counts.items(), key=lambda item: (item[1], item[0]))  # ties: same each time
    if count < 2:
        return None, None
    name = max(spellings[key].items(), key=lambda item: (item[1], item[0]))[0]
    agreed = numbers[key]
    number = next(iter(agreed)) if len(agreed) == 1 and sum(agreed.values()) >= 2 else None
    return name, number
