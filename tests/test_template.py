"""Tests for template.py: turning templates into folder names."""

import re

import pytest

from shelftidy.template import FIELDS, TemplateError, parse, render

DUNE_MESSIAH = {
    "author": "Frank Herbert",
    "title": "Dune Messiah",
    "series": "Dune",
    "series_number": "2",
    "narrator": "Scott Brick",
    "genre": "Science Fiction",
    "year": "1969",
}
HAIL_MARY = {"author": "Andy Weir", "title": "Project Hail Mary"}  # no series, no extras


# --- basic filling in ---


def test_fields_filled_in_and_slash_makes_folders():
    assert render("{author}/{title}", DUNE_MESSIAH) == ("Frank Herbert", "Dune Messiah")


def test_text_around_fields_is_kept():
    assert render("{author}/{series_number}. {title} ({year})", DUNE_MESSIAH) == (
        "Frank Herbert",
        "2. Dune Messiah (1969)",
    )


def test_every_field_can_be_used():
    template = "/".join(f"{{{f}}}" for f in FIELDS)
    assert render(template, DUNE_MESSIAH) == tuple(DUNE_MESSIAH[f] for f in FIELDS)


def test_values_need_not_be_text():
    assert render("{year} - {title}", {"title": "Dune", "year": 1965}) == ("1965 - Dune",)


# --- optional [ ] pieces ---


def test_optional_piece_kept_when_its_fields_have_values():
    template = "{author}/[{series}/][{series_number} - ]{title}"
    assert render(template, DUNE_MESSIAH) == ("Frank Herbert", "Dune", "2 - Dune Messiah")


def test_optional_piece_dropped_when_a_field_is_missing():
    template = "{author}/[{series}/][{series_number} - ]{title}"
    assert render(template, HAIL_MARY) == ("Andy Weir", "Project Hail Mary")


def test_optional_piece_needs_every_field_inside_it():
    template = "{title}[ ({series} #{series_number})]"
    only_series = {"title": "Dune", "series": "Dune"}
    assert render(template, only_series) == ("Dune",)
    both = {"title": "Dune Messiah", "series": "Dune", "series_number": "2"}
    assert render(template, both) == ("Dune Messiah (Dune #2)",)


def test_blank_values_count_as_missing():
    book = {"author": "Andy Weir", "title": "Project Hail Mary", "series": "   ", "year": ""}
    assert render("{author}/[{series}/][{year} - ]{title}", book) == (
        "Andy Weir",
        "Project Hail Mary",
    )


# --- missing values outside [ ] ---


def test_missing_field_becomes_unknown():
    assert render("{genre}/{author}/{title}", {"title": "Dune"}) == (
        "Unknown Genre",
        "Unknown Author",
        "Dune",
    )
    assert render("{series_number} - {title}", {"title": "Dune"}) == (
        "Unknown Series Number - Dune",
    )


# --- safety: names are cleaned and values never create extra folders ---


def test_values_are_made_safe():
    book = {"author": "Frank Herbert", "title": "Dune: Messiah?"}
    assert render("{author}/{title}", book) == ("Frank Herbert", "Dune - Messiah")


def test_slash_in_a_value_does_not_create_a_folder():
    book = {"author": "AC/DC", "title": "Back\\in Black"}
    assert render("{author}/{title}", book) == ("AC-DC", "Back-in Black")


def test_sneaky_values_cannot_climb_out_of_the_library():
    book = {"author": "..", "title": "../../Windows"}
    folders = render("{author}/{title}", book)
    assert ".." not in folders
    assert all("/" not in f and "\\" not in f for f in folders)


def test_empty_folder_levels_are_skipped():
    assert render("/{author}//{title}/", HAIL_MARY) == ("Andy Weir", "Project Hail Mary")
    assert render("[{genre}]/{title}", HAIL_MARY) == ("Project Hail Mary",)


def test_spaces_around_slashes_are_tidied():
    assert render("{author} / {title}", HAIL_MARY) == ("Andy Weir", "Project Hail Mary")


# --- literal brackets ---


def test_doubled_brackets_are_literal():
    assert render("{title} {{{narrator}}}", DUNE_MESSIAH) == ("Dune Messiah {Scott Brick}",)
    assert render("[[{year}]] {title}", DUNE_MESSIAH) == ("[1969] Dune Messiah",)


# --- mistakes in templates get helpful errors ---


@pytest.mark.parametrize(
    ("template", "message"),
    [
        ("{autor}/{title}", "Did you mean {author}?"),
        ("{colour}/{title}", "Unknown field {colour}"),
        ("{}/{title}", "Empty {}"),
        ("{author/{title}", "Unknown field"),  # "author/{title" isn't a field name
        ("{author}/{title", "never closed"),
        ("{author}}/{title}", "no matching '{'"),
        ("[{series}/{title}", "never closed with ']'"),
        ("{series}]/{title}", "no matching '['"),
        ("[[{series}]/{title}]", "no matching '['"),
        ("[{series}/[{year}]]{title}", "can't be put inside each other"),
        ("[ - ]{title}", "at least one {field}"),
        ("{author}", "must include {title}"),
        ("{author}/[{title}]", "must include {title}"),
        ("", "must include {title}"),
    ],
)
def test_template_mistakes(template, message):
    with pytest.raises(TemplateError, match=re.escape(message)):
        parse(template)


def test_field_names_may_have_spaces_inside_braces():
    assert render("{ author }/{ title }", HAIL_MARY) == ("Andy Weir", "Project Hail Mary")
