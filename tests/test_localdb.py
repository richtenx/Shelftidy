"""Tests for looking books up in the local copy of Open Library (localdb.py).

The copy is built from the tiny made-up dumps in tests/fixtures/dumps.
"""

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from shelftidy.dumps import build, find_dumps
from shelftidy.localdb import DB_NAME, LocalCopy, fts_query

FIXTURES = Path(__file__).parent / "fixtures" / "dumps"


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("copy")
    build(find_dumps([FIXTURES]), folder)
    return folder


@pytest.fixture
def copy(folder):
    opened = LocalCopy.open(folder)
    yield opened
    opened.close()


def test_finds_a_book_by_title_and_author(copy):
    work = copy.find_work("Sabriel", "Garth Nix")
    assert work.key == "/works/OL1W"
    assert work.title == "Sabriel"
    assert work.author == "Garth Nix"
    assert work.series == "Old Kingdom"
    assert work.series_number == "1"
    assert work.genre == "Fantasy"


def test_author_names_match_in_any_order(copy):
    work = copy.find_work("Dune Messiah", "Frank Herbert")  # stored as "Herbert, Frank"
    assert work.key == "/works/OL2W"
    assert work.series_number == "2"
    assert work.genre == "Science Fiction"  # from its subjects


def test_punctuation_in_titles_is_safe(copy):
    assert copy.find_work("11/22/63", "Stephen King").key == "/works/OL3W"
    copy.find_work('Sabriel "AND" (OR) * NEAR', None)  # FTS5 words: no error
    assert copy.search({"title": 'a"b', "author": "NEAR(x y)"}) == []
    assert not copy.damaged


def test_accents_and_case_do_not_matter(copy):
    assert copy.find_work("SÁBRIEL", "garth níx").key == "/works/OL1W"


def test_a_book_that_is_not_there(copy):
    assert copy.find_work("A Book Nobody Wrote", "Nobody") is None


def test_title_only(copy):
    assert copy.find_work("The Left Hand of Darkness", None).key == "/works/OL5W"


def test_any_word_search_puts_the_best_match_first(copy):
    docs = copy.search({"q": "mystery missing author nonsense"})
    assert docs[0]["key"] == "/works/OL7W"
    assert docs[0]["author_name"] == ["Agatha Christie"]


def test_searches_are_counted(copy):
    copy.find_work("Sabriel", "Garth Nix")
    assert copy.searches >= 1


def test_fts_query():
    assert fts_query({"title": "Dune Messiah", "author": "Herbert, Frank"}) == (
        'title : ("dune" AND "messiah") AND authors : ("herbert" AND "frank")'
    )
    assert fts_query({"title": "Dune"}) == 'title : ("dune")'
    assert fts_query({"q": "dune herbert"}) == '"dune" OR "herbert"'
    assert fts_query({"title": "!!!"}) == ""


def test_it_is_opened_read_only(copy):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        copy._db.execute("INSERT INTO info VALUES ('a', 'b')")


def test_there_is_no_copy(tmp_path):
    assert LocalCopy.open(tmp_path) is None


def test_a_damaged_copy_finds_nothing_but_does_not_crash(tmp_path):
    (tmp_path / DB_NAME).write_bytes(b"this is not a database" * 100)
    copy = LocalCopy.open(tmp_path)
    assert copy.damaged and copy.unreachable
    assert copy.find_work("Sabriel", "Garth Nix") is None
    copy.close()


def test_a_copy_damaged_later_stops_searching(folder, tmp_path):
    copy = LocalCopy.open(folder)
    copy._db.close()  # as if the file went away
    assert copy.search({"title": "Sabriel"}) == []
    assert copy.damaged
    assert copy.search({"title": "Sabriel"}) == []


def test_how_old_it_is(copy):
    assert copy.dump_month == "2026-01-31"
    assert copy.built
    assert not copy.is_old(date(2026, 4, 30))
    assert copy.is_old(date(2026, 5, 1))
    copy.info["dump_month"] = "not a date"
    assert not copy.is_old(date(2030, 1, 1))
