"""Tests for presets.py: every preset with a series book and a standalone book."""

import pytest

from shelftidy.presets import DEFAULT_PRESET, PRESETS, UnknownPresetError, get_preset
from shelftidy.template import parse, render

SERIES_BOOK = {
    "author": "Terry Goodkind",
    "title": "Wizards First Rule",
    "series": "Sword of Truth",
    "series_number": "1",
    "narrator": "Sam Tsoutsouvas",
    "genre": "Fantasy",
    "year": "1994",
}
STANDALONE_BOOK = {"author": "Andy Weir", "title": "Project Hail Mary", "genre": "Sci-Fi"}

# preset name -> (folders for the series book, folders for the standalone book)
EXPECTED = {
    "audiobookshelf": (
        # This is the exact example from Audiobookshelf's "Book Library Structure" docs.
        ("Terry Goodkind", "Sword of Truth", "Vol 1 - 1994 - Wizards First Rule {Sam Tsoutsouvas}"),
        ("Andy Weir", "Project Hail Mary"),
    ),
    "author": (
        ("Terry Goodkind", "Wizards First Rule"),
        ("Andy Weir", "Project Hail Mary"),
    ),
    "author-series": (
        ("Terry Goodkind", "Sword of Truth", "1 - Wizards First Rule"),
        ("Andy Weir", "Project Hail Mary"),
    ),
    "genre": (
        ("Fantasy", "Terry Goodkind", "Wizards First Rule"),
        ("Sci-Fi", "Andy Weir", "Project Hail Mary"),
    ),
    "narrator": (
        ("Sam Tsoutsouvas", "Terry Goodkind", "Wizards First Rule"),
        ("Unknown Narrator", "Andy Weir", "Project Hail Mary"),
    ),
}


def test_every_preset_has_expected_results():
    assert set(EXPECTED) == set(PRESETS), "add the new preset to EXPECTED above"


@pytest.mark.parametrize("name", sorted(PRESETS))
def test_preset_with_series_book(name):
    assert render(PRESETS[name].template, SERIES_BOOK) == EXPECTED[name][0]


@pytest.mark.parametrize("name", sorted(PRESETS))
def test_preset_with_standalone_book(name):
    assert render(PRESETS[name].template, STANDALONE_BOOK) == EXPECTED[name][1]


@pytest.mark.parametrize("name", sorted(PRESETS))
def test_every_preset_template_is_valid(name):
    parse(PRESETS[name].template)  # raises TemplateError if not


def test_default_preset_exists():
    assert DEFAULT_PRESET in PRESETS


def test_get_preset_ignores_case_and_spaces():
    assert get_preset(" AudioBookShelf ") is PRESETS["audiobookshelf"]


def test_unknown_preset_lists_the_real_ones():
    with pytest.raises(UnknownPresetError, match="Available presets: audiobookshelf"):
        get_preset("alphabetical")
