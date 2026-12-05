"""Tests for names.py: guessing book details from folder and file names."""

import pytest

from shelftidy.names import (
    NameGuess,
    format_number,
    normalise_author,
    parse_file_name,
    parse_name,
    parse_tag_title,
    remove_contributors,
    remove_junk,
    remove_part_markers,
)

# Each pair is (folder name, what we expect to work out from it).
EXAMPLES = [
    # --- carried over from the old prototype's tests ---
    ("Frank Herbert - Dune", NameGuess(author="Frank Herbert", title="Dune")),
    (
        "Frank_Herbert - Dune (Unabridged) [MP3] (1965)",
        NameGuess(author="Frank Herbert", title="Dune", year="1965"),
    ),
    (
        "Frank Herbert - Dune #02 - Dune Messiah",
        NameGuess(author="Frank Herbert", title="Dune Messiah", series="Dune", series_number="2"),
    ),
    # --- the old version gave up on these; now we keep what we can ---
    ("Dune", NameGuess(title="Dune")),
    ("A - B - C", NameGuess(author="A", title="B - C")),
    # --- years ---
    ("Frank Herbert - 1965 - Dune", NameGuess(author="Frank Herbert", title="Dune", year="1965")),
    ("Frank Herbert - Dune [1965]", NameGuess(author="Frank Herbert", title="Dune", year="1965")),
    ("George Orwell - 1984", NameGuess(author="George Orwell", title="1984")),  # last = title
    ("1984", NameGuess(title="1984")),
    # --- series, written in different ways ---
    (
        "Brandon Sanderson - Mistborn, Book 1 - The Final Empire",
        NameGuess(
            author="Brandon Sanderson",
            title="The Final Empire",
            series="Mistborn",
            series_number="1",
        ),
    ),
    (
        "James S. A. Corey - The Expanse Vol. 3 - Abaddon's Gate",
        NameGuess(
            author="James S. A. Corey",
            title="Abaddon's Gate",
            series="The Expanse",
            series_number="3",
        ),
    ),
    (
        "Dune Messiah (Dune #2)",
        NameGuess(title="Dune Messiah", series="Dune", series_number="2"),
    ),
    (
        "Frank Herbert - Dune Messiah (Dune, Book 2)",
        NameGuess(author="Frank Herbert", title="Dune Messiah", series="Dune", series_number="2"),
    ),
    (
        "Robert Jordan - Wheel of Time #0.5 - New Spring",
        NameGuess(
            author="Robert Jordan",
            title="New Spring",
            series="Wheel of Time",
            series_number="0.5",
        ),
    ),
    ("Book 2 - Dune Messiah", NameGuess(title="Dune Messiah", series_number="2")),
    ("01 - Dune", NameGuess(title="Dune", series_number="1")),  # inside a series folder
    # --- Audiobookshelf-style names ---
    (
        "Vol 1 - 1994 - Wizard's First Rule {Sam Tsoutsouvas}",
        NameGuess(
            title="Wizard's First Rule",
            series_number="1",
            year="1994",
            narrator="Sam Tsoutsouvas",
        ),
    ),
    # --- narrators ---
    (
        "Frank Herbert - Dune (Read by Scott Brick)",
        NameGuess(author="Frank Herbert", title="Dune", narrator="Scott Brick"),
    ),
    (
        "Frank Herbert - Dune [Narrated by Scott Brick]",
        NameGuess(author="Frank Herbert", title="Dune", narrator="Scott Brick"),
    ),
    # --- authors written "Last, First" ---
    ("Herbert, Frank - Dune", NameGuess(author="Frank Herbert", title="Dune")),
    ("Tolkien, J.R.R. - The Hobbit", NameGuess(author="J.R.R. Tolkien", title="The Hobbit")),
    # --- "Title by Author" ---
    ("Dune by Frank Herbert", NameGuess(author="Frank Herbert", title="Dune")),
    ("Stand by Me", NameGuess(title="Stand by Me")),  # "Me" isn't an author
    ("Death by Chocolate", NameGuess(title="Death by Chocolate")),
    ("Killed by the rain in Spain", NameGuess(title="Killed by the rain in Spain")),
    # --- messy separators and junk ---
    ("Frank Herbert – Dune", NameGuess(author="Frank Herbert", title="Dune")),  # en dash
    ("Frank Herbert — Dune", NameGuess(author="Frank Herbert", title="Dune")),  # em dash
    ("Frank.Herbert.-.Dune", NameGuess(author="Frank Herbert", title="Dune")),
    ("Frank Herbert - Dune - Unabridged", NameGuess(author="Frank Herbert", title="Dune")),
    (
        "Frank Herbert - Dune [B00B7NPRY8] (64k) (Audiobook) (Retail)",
        NameGuess(author="Frank Herbert", title="Dune"),
    ),
    ("Spider-Man - Origins", NameGuess(author="Spider-Man", title="Origins")),  # "-" in a word
    # --- brackets that aren't junk are kept ---
    (
        "Frank Herbert - Dune (Dramatised)",
        NameGuess(author="Frank Herbert", title="Dune (Dramatised)"),
    ),
]


@pytest.mark.parametrize(("name", "expected"), EXAMPLES)
def test_parse_name(name, expected):
    assert parse_name(name) == expected


@pytest.mark.parametrize(
    "name", ["", "   ", "-", " - - ", "()", "[]", "{}", "(Unabridged) [MP3]", "((", "))", "#"]
)
def test_strange_names_never_crash(name):
    result = parse_name(name)
    assert isinstance(result, NameGuess)


def test_nothing_usable_means_unknown():
    assert parse_name("") == NameGuess()  # every field is None, i.e. "unknown"
    assert parse_name("(Unabridged) [MP3]") == NameGuess()


def test_file_name_extension_removed():
    assert parse_file_name("Frank Herbert - Dune.m4b") == NameGuess(
        author="Frank Herbert", title="Dune"
    )
    assert parse_file_name("Frank Herbert - Dune.MP3").title == "Dune"  # any case


def test_file_name_with_folder_path():
    guess = parse_file_name("D:/Audiobooks/Frank Herbert - Dune.m4b")
    assert guess == NameGuess(author="Frank Herbert", title="Dune")


def test_file_name_dots_that_are_not_extensions_are_kept():
    assert parse_file_name("Dr. Who - The Book").title == "The Book"
    assert parse_file_name("Dr. Who - The Book").author == "Dr. Who"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Herbert, Frank", "Frank Herbert"),
        ("Le Guin, Ursula K.", "Ursula K. Le Guin"),
        ("Frank Herbert", "Frank Herbert"),  # already the right way round
        ("  Frank   Herbert ", "Frank Herbert"),  # extra spaces tidied
        ("Douglas Preston, Lincoln Child", "Douglas Preston, Lincoln Child"),  # two authors
        ("Smith, Jones, Brown", "Smith, Jones, Brown"),  # three authors
        ("Smith, John & Jane", "Smith, John & Jane"),
        ("Studio, 2001", "Studio, 2001"),
    ],
)
def test_normalise_author(raw, expected):
    assert normalise_author(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"), [("02", "2"), ("2", "2"), ("10", "10"), ("0", "0"), ("01.5", "1.5")]
)
def test_format_number(raw, expected):
    assert format_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Dune (Unabridged)", "Dune"),
        ("Dune [MP3] (64k)", "Dune"),
        ("Dune: Book One", "Dune: Book One"),  # not split up like a folder name
        ("Dune - Part 1", "Dune - Part 1"),
        ("Dune (Dramatised)", "Dune (Dramatised)"),  # not junk, so kept
        ("Dune ()", "Dune"),
        ("(Unabridged)", ""),
    ],
)
def test_remove_junk(raw, expected):
    assert remove_junk(raw) == expected


# --- rules added after scanning a real messy library ---


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (  # "Series NN" between author and title
            "Brandon Sanderson - Mistborn 01 - The Final Empire, Part 1",
            NameGuess(
                author="Brandon Sanderson",
                title="The Final Empire",
                series="Mistborn",
                series_number="1",
            ),
        ),
        (
            "Garth Nix - Old Kingdom 1 - Sabriel  Pt.1 Part 1 of 5",
            NameGuess(author="Garth Nix", title="Sabriel", series="Old Kingdom", series_number="1"),
        ),
        (  # ": Series, Book N" at the end of a title
            "The Dungeon Anarchist's Cookbook: Dungeon Crawler Carl, Book 3",
            NameGuess(
                title="The Dungeon Anarchist's Cookbook",
                series="Dungeon Crawler Carl",
                series_number="3",
            ),
        ),
        ("The Trial [Tantor Audio] (Unabridged)", NameGuess(title="The Trial")),  # publisher
        ("Frank Herbert - Catch 22", NameGuess(author="Frank Herbert", title="Catch 22")),
    ],
)
def test_real_library_names(name, expected):
    assert parse_name(name) == expected


@pytest.mark.parametrize(
    ("title", "author", "expected"),
    [
        (
            "A Court of Mist and Fury: Part 1 (A Court of Thorns and Roses #2) (Unabridged)",
            "Sarah J. Maas",
            NameGuess(
                title="A Court of Mist and Fury",
                series="A Court of Thorns and Roses",
                series_number="2",
            ),
        ),
        (  # starts with the known author, so it's split up
            "Brandon Sanderson - Mistborn 01 - The Final Empire",
            "Brandon Sanderson",
            NameGuess(
                author="Brandon Sanderson",
                title="The Final Empire",
                series="Mistborn",
                series_number="1",
            ),
        ),
        (  # doesn't start with the author, so " - " is part of the title
            "Wizards First Rule - A Really Good Subtitle",
            "Terry Goodkind",
            NameGuess(title="Wizards First Rule - A Really Good Subtitle"),
        ),
        (  # no author known: never split
            "Dune - Part One Of The Saga",
            None,
            NameGuess(title="Dune - Part One Of The Saga"),
        ),
        (  # "by" in a title tag isn't treated as the author
            "The Metamorphosis: A New Translation by Susan Bernofsky",
            "Franz Kafka",
            NameGuess(title="The Metamorphosis: A New Translation by Susan Bernofsky"),
        ),
    ],
)
def test_parse_tag_title(title, author, expected):
    assert parse_tag_title(title, author) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Franz Kafka, Susan Bernofsky (translator)", "Franz Kafka"),
        ("Homer; Emily Wilson [Translator]", "Homer"),
        # everyone is a contributor: keep the names, just drop the notes
        ("Jane Doe (editor) & John Roe (Foreword)", "Jane Doe & John Roe"),
        ("Herbert, Frank", "Herbert, Frank"),  # no role notes: unchanged
        ("Douglas Preston & Lincoln Child", "Douglas Preston & Lincoln Child"),
    ],
)
def test_remove_contributors(raw, expected):
    assert remove_contributors(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("The Final Empire, Part 1", "The Final Empire"),
        ("A Court of Mist and Fury: Part 2", "A Court of Mist and Fury"),
        ("Sabriel  Pt.1 Part 1 of 5", "Sabriel"),
        ("Part 3", "Part 3"),  # nothing would be left, so unchanged
        ("Partners in Crime", "Partners in Crime"),  # "Part" inside a word
    ],
)
def test_remove_part_markers(raw, expected):
    assert remove_part_markers(raw) == expected
