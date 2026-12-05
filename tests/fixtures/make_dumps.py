"""Makes the tiny made-up Open Library dumps in tests/fixtures/dumps.

Run it again after changing the records below:

    uv run python tests/fixtures/make_dumps.py

Each line is in the real dumps' format: type, key, revision, last modified and the
record as JSON, separated by tabs. The records are made up, but shaped like real
ones (see dumps.py).
"""

import gzip
import json
from pathlib import Path

MONTH = "2026-01-31"
FOLDER = Path(__file__).parent / "dumps"
MODIFIED = "2026-01-01T00:00:00.000000"


def author(key: str) -> dict:
    return {"author": {"key": f"/authors/{key}"}, "type": {"key": "/type/author_role"}}


AUTHORS = [
    {"key": "/authors/OL1A", "name": "Garth Nix"},
    {"key": "/authors/OL2A", "name": "Herbert, Frank"},  # surname first
    {"key": "/authors/OL3A", "name": "Stephen King"},
    {"key": "/authors/OL4A", "name": "Ursula K. Le Guin"},
    {"key": "/authors/OL5A", "name": "Jeanne Auteur"},
    {"key": "/authors/OL6A", "name": "Lonely Writer"},
    {"key": "/authors/OL7A", "name": "Agatha Christie"},
]

OTHER = [
    ("/type/series", {"key": "/series/OL1L", "name": "Old Kingdom"}),
    ("/type/tag", {"key": "/tags/OL180T", "name": "Fantasy", "tag_type": "genre"}),
    ("/type/tag", {"key": "/tags/OL177T", "name": "Romance", "tag_type": "genre"}),
    ("/type/tag", {"key": "/tags/OL5T", "name": "Necromancy", "tag_type": "subject"}),
    ("/type/language", {"key": "/languages/eng", "name": "English"}),
]

WORKS = [
    {  # Open Library's own series and genre links
        "key": "/works/OL1W",
        "title": "Sabriel",
        "authors": [author("OL1A")],
        "series": [{"series": {"key": "/series/OL1L"}, "position": "1"}],
        "genres": ["/tags/OL180T", "/tags/OL5T"],
        "subjects": ["Necromancy", "Fantasy fiction", "Magic", "Juvenile fiction"],
    },
    {  # series only from its editions, which agree
        "key": "/works/OL2W",
        "title": "Dune Messiah",
        "authors": [author("OL2A")],
        "subjects": ["Science fiction", "Dune (Imaginary place)"],
    },
    {  # one edition, but English
        "key": "/works/OL3W",
        "title": "11/22/63",
        "authors": [author("OL3A")],
        "subjects": ["Time travel", "Thrillers"],
    },
    {  # one edition, not English: left out
        "key": "/works/OL4W",
        "title": "Un livre seul",
        "authors": [author("OL5A")],
    },
    {  # its editions' "series" is a publisher's series: ignored
        "key": "/works/OL5W",
        "title": "The Left Hand of Darkness",
        "authors": [author("OL4A")],
    },
    {  # only one edition gives a series: not enough
        "key": "/works/OL6W",
        "title": "Lonely Tale",
        "authors": [author("OL6A")],
    },
    {  # one author entry without a key, one author not in the authors dump
        "key": "/works/OL7W",
        "title": "Mystery of the Missing Author",
        "authors": [
            {"type": {"key": "/type/author_role"}},
            author("OL99A"),
            author("OL7A"),
        ],
        "subjects": ["Detective and mystery stories"],
    },
    {"key": "/works/OL8W", "title": "No Editions At All", "authors": [author("OL6A")]},
    {"key": "/works/OL9W", "title": "  ", "authors": [author("OL6A")]},  # no title
]

ENGLISH = [{"key": "/languages/eng"}]
FRENCH = [{"key": "/languages/fre"}]


def edition(number: int, work: str | None, **fields) -> dict:
    record = {"key": f"/books/OL{number}M", "title": "an edition", **fields}
    if work:
        record["works"] = [{"key": f"/works/{work}"}]
    return record


EDITIONS = [
    edition(1, "OL1W", languages=ENGLISH),
    edition(2, "OL1W"),
    edition(3, "OL2W", languages=ENGLISH, series=["Dune chronicles ;", "2"]),
    edition(4, "OL2W", series=["Dune Chronicles, #2"]),
    edition(5, "OL2W", languages=ENGLISH),
    edition(6, "OL3W", languages=ENGLISH),
    edition(7, "OL4W", languages=FRENCH),
    edition(8, "OL5W", series=["Gollancz classics of science fiction"]),
    edition(9, "OL5W", series=["Gollancz classics of science fiction"]),
    edition(10, "OL6W", series=["Lonely saga, #1"]),
    edition(11, "OL6W"),
    edition(12, "OL7W", languages=FRENCH),
    edition(13, "OL7W", languages=FRENCH),
    edition(14, None, languages=ENGLISH),  # belongs to no work
]


def line(kind: str, record: dict) -> str:
    return f"{kind}\t{record['key']}\t1\t{MODIFIED}\t{json.dumps(record)}\n"


def write(name: str, lines: list[str]) -> None:
    path = FOLDER / f"ol_dump_{name}_{MONTH}.txt.gz"
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as file:
        file.write("".join(lines).encode("utf-8"))


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    redirect = {"key": "/works/OL10W", "location": "/works/OL1W"}
    write("authors", [line("/type/author", record) for record in AUTHORS])
    write("other", [line(kind, record) for kind, record in OTHER])
    write(
        "works",
        [line("/type/work", record) for record in WORKS] + [line("/type/redirect", redirect)],
    )
    write("editions", [line("/type/edition", record) for record in EDITIONS])


if __name__ == "__main__":
    main()
