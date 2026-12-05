"""Tests for sanitize.py: safe file and folder names on Windows and macOS."""

import pytest
from pathvalidate import is_valid_filename

from shelftidy.sanitize import (
    MAX_NAME_BYTES,
    WINDOWS_MAX_PATH,
    comparison_key,
    is_too_long_for_windows,
    safe_name,
)

# Each pair is (what goes in, what should come out).
FRIENDLY_REPLACEMENTS = [
    ("Dune: Messiah", "Dune - Messiah"),
    ("Part 1 : The Beginning", "Part 1 - The Beginning"),
    ("10:30 Saturday", "10-30 Saturday"),
    ('The "Best" Book', "The 'Best' Book"),
    ("AC/DC", "AC-DC"),
    ("AC / DC", "AC - DC"),
    ("Author One/Author Two", "Author One-Author Two"),
    ("Back\\Slash", "Back-Slash"),
    ("This | That", "This - That"),
]

ILLEGAL_CHARACTERS_REMOVED = [
    ("What?", "What"),
    ("Who Dares Wins*", "Who Dares Wins"),
    ("<The Title>", "The Title"),
    ("Line one\nLine two", "Line one Line two"),
    ("Tab\tseparated", "Tab separated"),
    ("Null\x00byte", "Nullbyte"),
    ("Too    many     spaces", "Too many spaces"),
    ("Why? Because", "Why Because"),  # no double space left behind
]

ENDS_TIDIED = [
    ("Title.", "Title"),
    ("Title. . ", "Title"),
    ("   Padded   ", "Padded"),
    (".hidden", "hidden"),  # a leading dot would hide the folder on macOS
    ("...And Justice for All", "And Justice for All"),
    ("Vol. 2", "Vol. 2"),  # dots in the middle are fine
]

WINDOWS_RESERVED_NAMES = [
    ("CON", "CON_"),
    ("con", "con_"),
    ("Nul", "Nul_"),
    ("NUL ", "NUL_"),  # trailing space would otherwise hide the reserved name
    ("aux.", "aux_"),  # ...and so would a trailing dot
    ("COM1", "COM1_"),
    ("LPT9", "LPT9_"),
    ("CONIN$", "CONIN$_"),
    ("CON.mp3", "CON_.mp3"),  # Windows ignores everything after the first dot
    ("Console", "Console"),  # only the exact names are reserved
    ("Conan", "Conan"),
]

ALL_EXAMPLES = (
    FRIENDLY_REPLACEMENTS + ILLEGAL_CHARACTERS_REMOVED + ENDS_TIDIED + WINDOWS_RESERVED_NAMES
)


@pytest.mark.parametrize(("raw", "expected"), FRIENDLY_REPLACEMENTS)
def test_friendly_replacements(raw, expected):
    assert safe_name(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), ILLEGAL_CHARACTERS_REMOVED)
def test_illegal_characters_removed(raw, expected):
    assert safe_name(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), ENDS_TIDIED)
def test_ends_tidied(raw, expected):
    assert safe_name(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), WINDOWS_RESERVED_NAMES)
def test_windows_reserved_names(raw, expected):
    assert safe_name(raw) == expected


def test_ordinary_names_unchanged():
    for name in ["Frank Herbert", "Project Hail Mary", "Brontë", "東野圭吾", "Ça va 🎧"]:
        assert safe_name(name) == name


def test_both_ways_of_writing_e_acute_give_the_same_name():
    one_character = "Caf\u00e9"  # é as a single character (how Windows usually stores it)
    two_characters = "Cafe\u0301"  # e + combining accent (how macOS may store it)
    assert one_character != two_characters
    assert safe_name(one_character) == safe_name(two_characters) == "Caf\u00e9"


def test_slash_in_a_tag_never_creates_a_subfolder():
    assert "/" not in safe_name("Author/Narrator/Other")
    assert "\\" not in safe_name("Author\\Narrator")


def test_nothing_left_gives_fallback():
    assert safe_name("") == "Unknown"
    assert safe_name("???") == "Unknown"
    assert safe_name(" . . ") == "Unknown"
    assert safe_name("***", fallback="Unknown Author") == "Unknown Author"


def test_long_names_are_shortened():
    result = safe_name("word " * 100)
    assert len(result.encode("utf-8")) <= MAX_NAME_BYTES
    assert result == result.strip()  # cut cleanly, with no trailing space


def test_long_names_with_accents_are_not_cut_mid_character():
    result = safe_name("é" * 200)  # each é is 2 bytes in UTF-8
    assert len(result.encode("utf-8")) <= MAX_NAME_BYTES
    assert set(result) == {"é"}


def test_custom_length_limit():
    assert len(safe_name("abcdefghij", max_bytes=5)) == 5


@pytest.mark.parametrize("raw", [raw for raw, _ in ALL_EXAMPLES] + ["x" * 400, "é" * 400])
def test_every_result_is_valid_on_windows_and_macos(raw):
    # pathvalidate's own checker double-checks our work.
    assert is_valid_filename(safe_name(raw), platform="universal")


@pytest.mark.parametrize("raw", [raw for raw, _ in ALL_EXAMPLES])
def test_cleaning_twice_changes_nothing(raw):
    once = safe_name(raw)
    assert safe_name(once) == once


def test_comparison_key_ignores_case():
    assert comparison_key("Stephen King") == comparison_key("stephen king")
    assert comparison_key("Stephen King") != comparison_key("Stephen Kings")


def test_comparison_key_ignores_how_accents_are_stored():
    assert comparison_key("Bront\u00eb") == comparison_key("Bronte\u0308")


def test_windows_path_length():
    assert not is_too_long_for_windows("C:\\" + "a" * (WINDOWS_MAX_PATH - 3))
    assert is_too_long_for_windows("C:\\" + "a" * (WINDOWS_MAX_PATH - 2))


def test_windows_path_length_counts_emoji_as_two():
    path = "C:\\" + "a" * (WINDOWS_MAX_PATH - 4) + "🎧"  # one emoji = 2 Windows units
    assert is_too_long_for_windows(path)
