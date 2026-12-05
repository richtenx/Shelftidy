"""Tests for remembering books between runs (bookcache.py)."""

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy import bookcache, cli
from shelftidy.bookcache import FORGET_AFTER_DAYS, BookCache, book_key
from shelftidy.cli import app
from shelftidy.metadata import Detail
from shelftidy.openlibrary import OpenLibrary

DETAILS = {"title": Detail("Sabriel", "tags"), "author": Detail("Garth Nix", "Open Library")}

runner = CliRunner()


def invoke(*args: str, answer: str | None = None):
    result = runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result


@pytest.fixture
def files(tmp_path):
    folder = tmp_path / "library" / "Sabriel"
    folder.mkdir(parents=True)
    paths = [folder / "01.mp3", folder / "02.mp3"]
    for path in paths:
        path.write_bytes(b"audio")
    return paths


def same_date(path, change):
    """Make ``change`` to ``path`` but keep its date, so only its size differs."""
    stat = path.stat()
    change()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


# --- BookCache ---


def test_remembers_a_book(files, tmp_path):
    cache = BookCache(tmp_path / "books.json")
    root = tmp_path / "library"
    cache.put(files, root, "online", DETAILS)
    assert cache.get(files, root, "online") == DETAILS
    assert cache.get(list(reversed(files)), root, "online") == DETAILS  # order doesn't matter


def test_remembered_between_runs(files, tmp_path):
    root = tmp_path / "library"
    first = BookCache(tmp_path / "books.json")
    first.put(files, root, "online", DETAILS)
    first.save()
    assert BookCache(tmp_path / "books.json").get(files, root, "online") == DETAILS


@pytest.mark.parametrize(
    "change",
    [
        lambda f: same_date(f[0], lambda: f[0].write_bytes(b"different audio")),
        lambda f: os.utime(f[0], ns=(0, 1_000_000_000)),  # a different date (tags edited)
        lambda f: f[0].rename(f[0].with_name("renamed.mp3")),
        lambda f: f[1].unlink(),
    ],
    ids=["size", "date", "renamed", "deleted"],
)
def test_a_changed_file_means_reading_the_book_again(files, tmp_path, change):
    root = tmp_path / "library"
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, root, "online", DETAILS)
    change(files)
    assert cache.get(files, root, "online") is None


def test_more_or_fewer_files_is_a_different_book(files, tmp_path):
    root = tmp_path / "library"
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, root, "online", DETAILS)
    assert cache.get(files[:1], root, "online") is None


def test_scanning_a_different_folder_reads_it_again(files, tmp_path):
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, tmp_path / "library", "online", DETAILS)
    assert cache.get(files, tmp_path / "library" / "Sabriel", "online") is None


def test_each_way_of_looking_up_is_remembered_separately(files, tmp_path):
    root = tmp_path / "library"
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, root, "online", DETAILS)
    assert cache.get(files, root, "offline") is None


def test_a_new_version_of_shelftidy_reads_books_again(files, tmp_path, monkeypatch):
    root = tmp_path / "library"
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, root, "online", DETAILS)
    monkeypatch.setattr(bookcache, "__version__", "99.0.0")
    assert cache.get(files, root, "online") is None


def test_no_files_no_key(tmp_path):
    assert book_key([], tmp_path, "online") is None


def test_books_not_seen_for_a_long_time_are_forgotten(files, tmp_path):
    now = [0.0]
    path = tmp_path / "books.json"
    root = tmp_path / "library"
    cache = BookCache(path, clock=lambda: now[0])
    cache.put(files, root, "online", DETAILS)
    now[0] += (FORGET_AFTER_DAYS - 1) * 86400
    cache.save()
    assert len(BookCache(path)) == 1
    later = BookCache(path, clock=lambda: now[0] + 2 * 86400)
    later.put(files[:1], root, "online", DETAILS)  # something changed, so it's saved
    later.save()
    assert len(BookCache(path)) == 1  # the old one is gone, the new one kept
    assert BookCache(path).get(files, root, "online") is None


def test_using_a_book_keeps_it_remembered(files, tmp_path):
    now = [0.0]
    path = tmp_path / "books.json"
    root = tmp_path / "library"
    cache = BookCache(path, clock=lambda: now[0])
    cache.put(files, root, "online", DETAILS)
    cache.save()
    now[0] += (FORGET_AFTER_DAYS - 1) * 86400
    reopened = BookCache(path, clock=lambda: now[0])
    assert reopened.get(files, root, "online") == DETAILS  # used: remembered for longer
    reopened.save()
    now[0] += 2 * 86400  # long after it was first remembered, soon after it was used
    later = BookCache(path, clock=lambda: now[0])
    later.put(files[:1], root, "online", DETAILS)
    later.save()
    assert BookCache(path).get(files, root, "online") == DETAILS


def test_nothing_new_means_nothing_written(tmp_path):
    path = tmp_path / "books.json"
    BookCache(path).save()
    assert not path.exists()


def test_a_damaged_file_is_ignored(files, tmp_path):
    path = tmp_path / "books.json"
    path.write_text("{not json", encoding="utf-8")
    cache = BookCache(path)
    assert cache.get(files, tmp_path / "library", "online") is None
    cache.put(files, tmp_path / "library", "online", DETAILS)
    cache.save()
    assert BookCache(path).get(files, tmp_path / "library", "online") == DETAILS


def test_a_damaged_entry_is_ignored(files, tmp_path):
    root = tmp_path / "library"
    path = tmp_path / "books.json"
    cache = BookCache(path)
    cache.put(files, root, "online", DETAILS)
    [key] = cache._books
    cache._books[key]["details"] = {"title": "not a pair"}
    assert cache.get(files, root, "online") is None


def test_saving_replaces_the_file_whole(files, tmp_path):
    cache = BookCache(tmp_path / "books.json")
    cache.put(files, tmp_path / "library", "online", DETAILS)
    cache.save()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["books.json", "library"]


def test_default_location_is_the_cache_folder():
    folder = Path(bookcache.user_cache_dir("shelftidy", appauthor=False))  # a test folder
    assert BookCache().path == folder / "books.json"


# --- in the commands ---


@pytest.fixture
def reads(monkeypatch):
    """Counts the books whose tags are read (i.e. not remembered)."""
    read = []
    real = cli.describe_book

    def counting(found, root):
        read.append(found.path.name)
        return real(found, root)

    monkeypatch.setattr(cli, "describe_book", counting)
    return read


def test_scanning_again_uses_remembered_books(make_library, reads):
    root = make_library("Garth Nix - Sabriel.m4b", "Frank Herbert - Dune.m4b")
    first = invoke("scan", str(root), "--offline")
    assert len(reads) == 2
    assert "remembered" not in first.output
    second = invoke("scan", str(root), "--offline")
    assert len(reads) == 2  # nothing read the second time
    assert "2 books remembered from before (unchanged), so not read again." in second.output
    assert "Garth Nix  (from file name)" in second.output  # the same details as before


def test_only_changed_books_are_read_again(make_library, reads):
    root = make_library("Garth Nix - Sabriel.m4b", "Frank Herbert - Dune.m4b")
    invoke("scan", str(root), "--offline")
    (root / "Garth Nix - Sabriel.m4b").write_bytes(b"new tags")
    second = invoke("scan", str(root), "--offline")
    assert len(reads) == 3
    assert "1 book remembered" in second.output


def test_remembered_books_skip_open_library(make_library, monkeypatch):
    asked = []

    def fake(cache=None):
        def fetch(url):
            asked.append(url)
            return {"docs": []}

        return OpenLibrary(cache=None, fetch=fetch, sleep=lambda s: None)

    monkeypatch.setattr("shelftidy.cli.OpenLibrary", fake)
    root = make_library("Garth Nix - Sabriel.m4b")
    invoke("scan", str(root))
    assert asked
    asked.clear()
    invoke("scan", str(root))
    assert asked == []


def test_books_not_looked_up_are_not_remembered(make_library, monkeypatch, reads):
    def offline(cache=None):
        def fetch(url):
            raise OSError("no internet")

        return OpenLibrary(cache=cache, fetch=fetch, sleep=lambda s: None)

    monkeypatch.setattr("shelftidy.cli.OpenLibrary", offline)
    root = make_library("a b.m4b", "c d.m4b", "e f.m4b")
    invoke("scan", str(root))
    invoke("scan", str(root))
    assert len(reads) == 6  # read again: next time Open Library may be back


def test_organised_books_are_remembered_in_their_new_place(make_library, tmp_path, reads):
    root = make_library(
        "Garth Nix - Sabriel.m4b",
        "Frank Herbert - Dune 02 - Dune Messiah/01.mp3",
        "Frank Herbert - Dune 02 - Dune Messiah/02.mp3",
    )
    out = tmp_path / "out"
    invoke("organise", str(root), str(out), "--offline", "--no-open-log", answer="y\n")
    assert len(reads) == 2
    result = invoke("scan", str(out), "--offline")
    assert len(reads) == 2  # the tidy library didn't need reading
    assert "2 books remembered" in result.output
    assert "Dune Messiah  (from folder name)" in result.output  # as first worked out


def test_moved_books_are_remembered_in_their_new_place(make_library, tmp_path, reads):
    root = make_library("Garth Nix - Sabriel.m4b")
    out = tmp_path / "out"
    invoke("organise", str(root), str(out), "--offline", "--move", "--no-open-log", answer="y\n")
    invoke("scan", str(out), "--offline")
    assert len(reads) == 1
