"""Tests for openlibrary.py and looking books up online (the default; --offline skips it).

No test uses the internet (conftest.py makes sure): Open Library's answers are
faked with ``FakeOpenLibrary``, using real (shortened) answers it gave.
"""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from shelftidy.cli import app
from shelftidy.metadata import Book, Detail, add_online_details, unify_series
from shelftidy.openlibrary import (
    CACHE_DAYS,
    Cache,
    OpenLibrary,
    Work,
    genre_of,
    simplify,
    user_agent,
)
from shelftidy.scanner import FoundBook

# --- real answers from Open Library (shortened) ---

DUNE_MESSIAH = {
    "key": "/works/OL893526W",
    "title": "Dune Messiah",
    "author_name": ["Frank Herbert"],
    "edition_count": 101,
    "series_name": ["Dune"],
    "series_position": ["2"],
    "subject": ["American Science fiction", "Fiction", "Science Fiction"],
}
SABRIEL = {
    "key": "/works/OL2628761W",
    "title": "Sabriel",
    "author_name": ["Garth Nix"],
    "edition_count": 42,
    "series_name": ["The Old Kingdom"],
    "series_position": ["1"],
    "genre_name": ["Fantasy", "Sci-Fi"],
}
SABRIEL_ILLUSTRATED = {
    "title": "Sabriel",
    "author_name": ["Garth Nix", "Leo Dillon", "Diane Dillon"],
    "edition_count": 4,
}
SABRIEL_OMNIBUS = {
    "title": "Sabriel / Lirael / Abhorsen",
    "author_name": ["Garth Nix"],
    "edition_count": 90,
}
ELEVENTH_METAL = {
    "key": "/works/OL20001W",
    "title": "The Eleventh Metal",
    "author_name": ["Brandon Sanderson"],
    "edition_count": 1,
}
ASSASSINS_APPRENTICE = {
    "key": "/works/OL5735363W",
    "title": "Assassin's Apprentice",
    "author_name": ["Robin Hobb"],
    "edition_count": 34,
    "subject": ["Fiction, fantasy, epic", "Kings and rulers, fiction"],
}
IT = {"title": "It", "author_name": ["Stephen King"], "edition_count": 96}
CRIME_AND_PUNISHMENT = {
    "title": "Crime and Punishment",
    "author_name": ["Фёдор Михайлович Достоевский"],
    "edition_count": 500,
}


class FakeOpenLibrary:
    """Answers searches from a list of docs, the way Open Library's search would."""

    def __init__(self, *docs, return_all: bool = False):
        self.docs = list(docs)
        self.return_all = return_all  # skip the word matching, to test Shelftidy's own
        self.urls: list[str] = []

    def __call__(self, url: str) -> dict:
        self.urls.append(url)
        params = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        words = simplify(" ".join(params.get(k, "") for k in ("title", "author", "q"))).split()

        def found(doc):
            text = simplify(doc["title"] + " " + " ".join(doc.get("author_name", [])))
            return all(word in text.split() for word in words)

        return {"docs": [doc for doc in self.docs if self.return_all or found(doc)]}


def library(*docs, cache=None):
    fake = FakeOpenLibrary(*docs)
    return OpenLibrary(cache=cache, fetch=fake, sleep=lambda s: None), fake


def answering_everything(*docs):
    """An Open Library that returns every doc for any search, so only Shelftidy's
    own rules decide what matches."""
    return OpenLibrary(fetch=FakeOpenLibrary(*docs, return_all=True), sleep=lambda s: None)


# --- finding the right book ---


def test_finds_a_book_by_title_and_author():
    ol, _ = library(DUNE_MESSIAH)
    assert ol.find_work("Dune Messiah", "Frank Herbert") == Work(
        key="/works/OL893526W",
        title="Dune Messiah",
        author="Frank Herbert",
        series="Dune",
        series_number="2",
        genre="Science Fiction",
    )


@pytest.mark.parametrize(
    "author",
    ["Frank Herbert", "frank herbert", "Herbert, Frank", "Frank Herbert & Kevin J. Anderson"],
)
def test_author_written_differently_still_matches(author):
    ol, _ = library(DUNE_MESSIAH)
    assert ol.find_work("Dune Messiah", author).author == "Frank Herbert"


def test_only_the_first_of_several_authors_is_searched_for():
    ol, fake = library(DUNE_MESSIAH)
    ol.find_work("Dune Messiah", "Frank Herbert & Kevin J. Anderson")
    assert "Kevin" not in fake.urls[0]


def test_a_different_author_is_not_a_match():
    ol = answering_everything(DUNE_MESSIAH)
    assert ol.find_work("Dune Messiah", "Brian Herbert") is None


def test_a_different_title_is_not_a_match():
    ol = answering_everything(DUNE_MESSIAH)
    assert ol.find_work("Dune", "Frank Herbert") is None


def test_small_differences_in_the_title_are_fine():
    ol = answering_everything({**DUNE_MESSIAH, "title": "Dune messiah"})
    assert ol.find_work("Dune Mesiah", "Frank Herbert") is not None  # a typo


def test_codes_in_front_of_a_title_are_left_out_of_the_search():
    ol, fake = library(ASSASSINS_APPRENTICE)
    work = ol.find_work("F1- Assassin's Apprentice", "Robin Hobb")
    assert work.title == "Assassin's Apprentice"
    assert "F1" not in fake.urls[0]


def test_the_match_with_most_editions_wins():
    ol = answering_everything(SABRIEL_ILLUSTRATED, SABRIEL, SABRIEL_OMNIBUS)
    work = ol.find_work("Sabriel", "Garth Nix")
    assert work.key == SABRIEL["key"]  # the omnibus has more, but isn't a match


def test_series_and_number():
    ol, _ = library(SABRIEL)
    work = ol.find_work("Sabriel", "Garth Nix")
    assert (work.series, work.series_number) == ("The Old Kingdom", "1")


@pytest.mark.parametrize("position", ["1-4", "Book One", ""])
def test_series_position_that_isnt_a_number_is_ignored(position):
    ol, _ = library({**SABRIEL, "series_position": [position]})
    assert ol.find_work("Sabriel", "Garth Nix").series_number is None


# --- without an author ---


def test_unknown_author_found_from_an_exact_title():
    ol, _ = library(ELEVENTH_METAL)
    assert ol.find_work("The Eleventh Metal", None).author == "Brandon Sanderson"


def test_unknown_author_needs_an_exact_title():
    ol = answering_everything(ELEVENTH_METAL)
    assert ol.find_work("The Eleventh Metals", None) is None


def test_one_word_titles_are_too_risky_without_an_author():
    ol = answering_everything(IT)
    assert ol.find_work("It", None) is None


@pytest.mark.parametrize(
    "file_name",
    ["Dune Messiah Frank Herbert", "Frank Herbert Dune Messiah", "Herbert Frank - Dune Messiah"],
)
def test_title_and_author_recognised_in_a_file_name(file_name):
    ol, _ = library(DUNE_MESSIAH)
    work = ol.find_work(file_name, None)
    assert (work.title, work.author) == ("Dune Messiah", "Frank Herbert")


def test_file_name_must_contain_the_author_too():
    ol = answering_everything(DUNE_MESSIAH)
    assert ol.find_work("Dune Messiah unabridged", None) is None


def test_author_names_in_another_alphabet_are_not_used():
    ol, _ = library(CRIME_AND_PUNISHMENT)
    work = ol.find_work("Crime and Punishment", None)
    assert work.title == "Crime and Punishment"
    assert work.author is None


# --- genres ---


@pytest.mark.parametrize(
    ("doc", "genre"),
    [
        ({"genre_name": ["Fantasy", "Sci-Fi"]}, "Fantasy"),  # Open Library's order
        ({"genre_name": ["Sci-Fi", "Fantasy"]}, "Science Fiction"),
        ({"subject": ["Science Fiction & Fantasy", "Fantasy fiction", "Magic"]}, "Fantasy"),
        ({"subject": ["Juvenile fiction", "Children's fiction", "Fantasy"]}, "Fantasy"),
        ({"subject": ["Juvenile fiction", "Children's fiction"]}, "Children's"),
        ({"subject": ["Detective and mystery stories", "Fiction"]}, "Mystery"),
        ({"subject": ["Fiction", "Kings and rulers"]}, None),
        ({}, None),
    ],
)
def test_genre(doc, genre):
    assert genre_of(doc) == genre


# --- being polite: pacing, remembering, giving up ---


def test_requests_are_spaced_out():
    waits = []
    fake = FakeOpenLibrary(DUNE_MESSIAH)
    now = [100.0]
    ol = OpenLibrary(fetch=fake, sleep=waits.append, clock=lambda: now[0])
    ol.search({"title": "a"})
    ol.search({"title": "b"})  # straight after: must wait a second
    now[0] += 5
    ol.search({"title": "c"})  # long after: no wait
    assert waits == [1.0]


def test_answers_are_remembered(tmp_path):
    cache = Cache(tmp_path / "cache.json")
    ol, fake = library(DUNE_MESSIAH, cache=cache)
    ol.find_work("Dune Messiah", "Frank Herbert")
    ol.find_work("Dune Messiah", "Frank Herbert")
    assert len(fake.urls) == 1
    assert ol.requests == 1


def test_remembered_answers_are_saved_for_next_time(tmp_path):
    path = tmp_path / "cache.json"
    first, _ = library(DUNE_MESSIAH, cache=Cache(path))
    first.find_work("Dune Messiah", "Frank Herbert")
    first.cache.save()
    second, fake = library(cache=Cache(path))  # this one knows no books at all
    assert second.find_work("Dune Messiah", "Frank Herbert").title == "Dune Messiah"
    assert fake.urls == []


def test_old_answers_are_asked_again(tmp_path):
    now = [0.0]
    cache = Cache(tmp_path / "cache.json", clock=lambda: now[0])
    cache.put("url", [{"title": "x"}])
    now[0] += (CACHE_DAYS + 1) * 86400
    assert cache.get("url") is None


def test_a_damaged_cache_file_is_ignored(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text("{not json")
    assert Cache(path).get("anything") is None


def test_the_cache_file_is_replaced_whole(tmp_path):
    path = tmp_path / "cache.json"
    cache = Cache(path)
    cache.put("url", [])
    cache.save()
    assert json.loads(path.read_text())["url"]["docs"] == []
    assert [p.name for p in tmp_path.iterdir()] == ["cache.json"]  # no temporary file left


def test_default_cache_location():
    # conftest.py points user_cache_dir at a test folder
    from shelftidy import openlibrary

    folder = Path(openlibrary.user_cache_dir("shelftidy", appauthor=False))
    assert Cache().path == folder / "openlibrary.json"


def test_gives_up_after_several_failures():
    calls = []

    def offline(url):
        calls.append(url)
        raise OSError("no internet")

    ol = OpenLibrary(fetch=offline, sleep=lambda s: None)
    for title in ("a b", "c d", "e f", "g h"):
        assert ol.find_work(title, "Someone") is None
    assert ol.unreachable
    assert len(calls) == 3  # then stopped asking


def test_a_bad_answer_counts_as_a_failure():
    def garbled(url):
        raise ValueError("not JSON")

    ol = OpenLibrary(fetch=garbled, sleep=lambda s: None)
    assert ol.search({"title": "x"}) == []


def test_one_failure_isnt_giving_up():
    answers = iter([OSError("blip"), {"docs": [DUNE_MESSIAH]}])

    def flaky(url):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ol = OpenLibrary(fetch=flaky, sleep=lambda s: None)
    assert ol.find_work("Dune Messiah", "Frank Herbert") is not None  # the second search
    assert not ol.unreachable


def test_search_asks_only_for_what_it_needs():
    ol, fake = library(DUNE_MESSIAH)
    ol.search({"title": "Dune"})
    params = parse_qs(urlparse(fake.urls[0]).query)
    assert params["limit"] == ["5"]
    assert "series_name" in params["fields"][0]


def test_user_agent(monkeypatch):
    monkeypatch.delenv("SHELFTIDY_CONTACT", raising=False)
    assert user_agent().startswith("Shelftidy/")
    monkeypatch.setenv("SHELFTIDY_CONTACT", "me@example.com")
    assert user_agent().endswith("(me@example.com)")


# --- using what Open Library says ---


def book(**details: tuple[str, str]) -> Book:
    """book(title=("Dune", "tags")) -> a Book with those details and sources."""
    found = FoundBook("files", Path("library"), (Path("library/x.m4b"),))
    return Book(found, {name: Detail(*value) for name, value in details.items()})


def improved(the_book: Book, work: Work | None) -> dict[str, tuple[str, str]]:
    [result] = add_online_details([the_book], lambda title, author: work)
    return {name: (d.value, d.source) for name, d in result.details.items()}


WORK = Work(
    key="/works/1",
    title="Dune Messiah",
    author="Frank Herbert",
    series="Dune",
    series_number="2",
    genre="Science Fiction",
)


def test_missing_details_are_filled_in():
    assert improved(book(title=("Dune Messiah", "tags")), WORK) == {
        "title": ("Dune Messiah", "tags"),
        "author": ("Frank Herbert", "Open Library"),
        "series": ("Dune", "Open Library"),
        "series_number": ("2", "Open Library"),
        "genre": ("Science Fiction", "Open Library"),
    }


def test_tags_are_never_overruled():
    tagged = book(
        title=("Dune Messiah", "tags"),
        author=("Herbert, Frank", "tags"),
        series=("Dune Chronicles", "tags"),
        series_number=("02", "tags"),
        genre=("Sci-Fi", "tags"),
    )
    assert improved(tagged, WORK) == {
        name: (d.value, d.source) for name, d in tagged.details.items()
    }


def test_tag_title_with_extra_bits_is_trimmed():
    result = improved(book(title=("F1- Dune Messiah", "tags")), WORK)
    assert result["title"] == ("Dune Messiah", "Open Library")


def test_guessed_title_and_author_take_open_librarys_spelling():
    result = improved(
        book(title=("dune messiah", "file name"), author=("frank herbert", "folder name")), WORK
    )
    assert result["title"] == ("Dune Messiah", "Open Library")
    assert result["author"] == ("Frank Herbert", "Open Library")


def test_guessed_title_with_good_capitals_is_kept():
    # Only the apostrophe differs: not worth changing
    work = Work("/w", "The Dungeon Anarchist’s Cookbook", None, None, None, None)
    result = improved(book(title=("The Dungeon Anarchist's Cookbook", "file name")), work)
    assert result["title"] == ("The Dungeon Anarchist's Cookbook", "file name")


def test_series_number_added_when_the_series_agrees():
    result = improved(book(title=("Dune Messiah", "tags"), series=("dune", "tags")), WORK)
    assert result["series_number"] == ("2", "Open Library")


def test_series_number_not_added_for_a_different_series():
    result = improved(book(title=("Dune Messiah", "tags"), series=("Saga", "tags")), WORK)
    assert "series_number" not in result


def test_existing_number_kept_when_series_added():
    result = improved(book(title=("Dune Messiah", "tags"), series_number=("7", "file name")), WORK)
    assert result["series"] == ("Dune", "Open Library")
    assert result["series_number"] == ("7", "file name")


def test_nothing_found_leaves_the_book_alone():
    the_book = book(title=("Dune Messiah", "tags"))
    assert improved(the_book, None) == {"title": ("Dune Messiah", "tags")}


def test_progress_is_reported_for_every_book():
    ticks = []
    add_online_details(
        [book(title=("A", "tags")), book()], lambda t, a: None, lambda: ticks.append(1)
    )
    assert len(ticks) == 2


# --- one spelling per series ---


def series_of(books):
    return [b.get("series") for b in books]


def test_series_spelling_from_tags_wins():
    books = [
        book(
            title=("Sabriel", "tags"), author=("Garth Nix", "tags"), series=("Old Kingdom", "tags")
        ),
        book(
            title=("Lirael", "tags"),
            author=("Garth Nix", "tags"),
            series=("The Old Kingdom", "Open Library"),
        ),
    ]
    assert series_of(unify_series(books)) == ["Old Kingdom", "Old Kingdom"]


def test_series_of_different_authors_are_not_merged():
    books = [
        book(author=("A Writer", "tags"), series=("The Saga", "tags")),
        book(author=("Someone Else", "tags"), series=("Saga", "Open Library")),
    ]
    assert series_of(unify_series(books)) == ["The Saga", "Saga"]


def test_most_common_spelling_wins_without_tags():
    books = [
        book(author=("A", "tags"), series=("The Saga", "Open Library")),
        book(author=("A", "tags"), series=("Saga", "folder name")),
        book(author=("A", "tags"), series=("The Saga", "Open Library")),
    ]
    assert series_of(unify_series(books)) == ["The Saga"] * 3


# --- online by default, --offline to skip ---

runner = CliRunner()


@pytest.fixture
def fake_open_library(monkeypatch):
    """Make the commands use FakeOpenLibrary instead of the internet."""
    fake = FakeOpenLibrary(ELEVENTH_METAL, SABRIEL)

    def make(cache=None):
        return OpenLibrary(cache=cache, fetch=fake, sleep=lambda s: None)

    monkeypatch.setattr("shelftidy.cli.OpenLibrary", make)
    return fake


def test_scan_looks_books_up_online_by_default(make_library, fake_open_library):
    root = make_library("The Eleventh Metal.mp3", "Garth Nix - Sabriel.m4b")
    result = runner.invoke(app, ["scan", str(root)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "Brandon Sanderson  (from Open Library)" in result.output
    assert "The Old Kingdom  (from Open Library)" in result.output
    assert "Open Library 4" in result.output  # author; Sabriel's series, number, genre


@pytest.mark.parametrize("command", ["scan", "preview", "organise"])
def test_offline_never_asks(make_library, fake_open_library, tmp_path, command):
    root = make_library("The Eleventh Metal.mp3")
    args = [command, str(root)] + ([str(tmp_path / "out")] if command != "scan" else [])
    result = runner.invoke(app, [*args, "--offline"], input="n\n")
    assert fake_open_library.urls == []
    assert "Open Library" not in result.output


def test_preview_online(make_library, fake_open_library, tmp_path):
    root = make_library("The Eleventh Metal.mp3")
    args = ["preview", str(root), str(tmp_path / "out")]
    result = runner.invoke(app, args, env={"COLUMNS": "200"})
    assert "Brandon Sanderson/The Eleventh Metal" in result.output


def test_organise_online(make_library, fake_open_library, tmp_path):
    root = make_library("The Eleventh Metal.mp3")
    args = ["organise", str(root), str(tmp_path / "out")]
    result = runner.invoke(app, args, input="y\n")
    assert result.exit_code == 0, result.output
    assert (tmp_path / "out/Brandon Sanderson/The Eleventh Metal/The Eleventh Metal.mp3").exists()


def test_online_answers_are_saved_between_commands(make_library, fake_open_library, tmp_path):
    root = make_library("The Eleventh Metal.mp3")
    runner.invoke(app, ["scan", str(root)])
    asked = len(fake_open_library.urls)
    assert asked > 0
    runner.invoke(app, ["preview", str(root), str(tmp_path / "out")])
    assert len(fake_open_library.urls) == asked  # preview used the saved answers


def test_online_when_open_library_cant_be_reached(make_library, monkeypatch):
    def offline(url):
        raise OSError("no internet")

    monkeypatch.setattr(
        "shelftidy.cli.OpenLibrary",
        lambda cache=None: OpenLibrary(cache=cache, fetch=offline, sleep=lambda s: None),
    )
    root = make_library("a b.m4b", "c d.m4b", "e f.m4b")
    result = runner.invoke(app, ["scan", str(root)], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "Couldn't reach Open Library" in result.output
    assert "use --offline" in result.output
    assert "Found 3 books" in result.output  # carried on without it


# --- extra checks, added after breaking the code on purpose ---


def test_failures_only_count_in_a_row():
    answers = iter(["fail", "fail", "ok", "fail", "fail"])

    def flaky(url):
        if next(answers) == "fail":
            raise OSError("blip")
        return {"docs": []}

    ol = OpenLibrary(fetch=flaky, sleep=lambda s: None)
    for title in "abcde":
        ol.search({"title": title})
    assert not ol.unreachable  # never 3 failures in a row


def test_series_number_written_simply():
    ol, _ = library({**SABRIEL, "series_position": ["01"]})
    assert ol.find_work("Sabriel", "Garth Nix").series_number == "1"


@pytest.mark.parametrize("tag_title", ["DUNE MESSIAH", "dune messiah", "Dune Mesiah"])
def test_tag_title_is_kept_even_when_it_looks_wrong(tag_title):
    assert improved(book(title=(tag_title, "tags")), WORK)["title"] == (tag_title, "tags")


def test_series_spelling_from_tags_wins_even_when_outnumbered():
    books = [
        book(author=("Garth Nix", "tags"), series=("The Old Kingdom", "Open Library")),
        book(author=("Garth Nix", "tags"), series=("The Old Kingdom", "Open Library")),
        book(author=("Garth Nix", "tags"), series=("Old Kingdom", "tags")),
    ]
    assert series_of(unify_series(books)) == ["Old Kingdom"] * 3


def test_looking_up_makes_series_consistent():
    sabriel = book(title=("Sabriel", "tags"), author=("Garth Nix", "tags"))
    lirael = book(
        title=("Lirael", "tags"), author=("Garth Nix", "tags"), series=("Old Kingdom", "tags")
    )
    work = Work("/w", "Sabriel", "Garth Nix", "The Old Kingdom", "1", None)
    books = add_online_details([sabriel, lirael], lambda t, a: work if t == "Sabriel" else None)
    assert series_of(books) == ["Old Kingdom", "Old Kingdom"]


def test_a_long_subtitle_is_left_out_if_needed():
    metamorphosis = {"title": "The Metamorphosis", "author_name": ["Franz Kafka"]}
    ol, fake = library(metamorphosis)
    work = ol.find_work("The Metamorphosis: A New Translation by Susan Bernofsky", "Franz Kafka")
    assert work.title == "The Metamorphosis"
    assert len(fake.urls) == 3  # title + author, general search, then without the subtitle
    tagged = book(title=("The Metamorphosis: A New Translation by Susan Bernofsky", "tags"))
    assert improved(tagged, work)["title"] == ("The Metamorphosis", "Open Library")
