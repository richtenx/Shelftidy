"""Tests for planner.py: where each book goes, and what's in the way.

The libraries here are empty files (see conftest.py). Tags come from a fake
reader, so each test says exactly what the files "contain".
"""

from pathlib import Path

import pytest

from shelftidy.metadata import describe_books
from shelftidy.planner import find_companions, make_plan
from shelftidy.presets import PRESETS
from shelftidy.scanner import scan

ABS = PRESETS["audiobookshelf"].template


def plan_for(root: Path, destination: Path | None = None, tags=None, template: str = ABS):
    """Scan ``root``, read the (fake) tags and plan, like the real command will."""
    tags = tags or {}

    def read(path: Path) -> dict[str, str]:
        return tags.get(path.name, {})

    result = scan(root, album_of=lambda f: read(f).get("album"))
    books = describe_books(result.books, root, read)
    return make_plan(books, template, destination or root)


def moves(book_plan, base: Path) -> list[tuple[str, str]]:
    """The moves as (source, target) relative to ``base``, with forward slashes."""
    return [
        (m.source.relative_to(base).as_posix(), m.target.relative_to(base).as_posix())
        for m in book_plan.moves
    ]


def snapshot(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


# --- where books go ---


def test_book_folder_moves_as_a_whole(make_library):
    root = make_library("Frank Herbert - Dune/01.mp3", "Frank Herbert - Dune/cover.jpg")
    plan = plan_for(root)
    [book] = plan.books
    assert book.status == "ready"
    assert moves(book, root) == [("Frank Herbert - Dune", "Frank Herbert/Dune")]


def test_destination_can_be_somewhere_else(make_library, tmp_path):
    root = make_library("Frank Herbert - Dune/01.mp3")
    plan = plan_for(root, tmp_path / "sorted")
    assert plan.books[0].target == tmp_path / "sorted" / "Frank Herbert" / "Dune"


def test_book_already_in_the_right_place(make_library):
    root = make_library("Frank Herbert/Dune/01.mp3")
    [book] = plan_for(root).books
    assert book.status == "in place"
    assert book.moves == []


def test_in_place_ignores_upper_and_lower_case(make_library):
    root = make_library("frank herbert/dune/01.mp3")
    tags = {"01.mp3": {"album": "Dune", "author": "Frank Herbert"}}
    [book] = plan_for(root, tags=tags).books
    assert book.status == "in place"


def test_loose_files_move_into_a_new_folder(make_library):
    root = make_library("Andy Weir - The Martian.m4b")
    [book] = plan_for(root).books
    assert moves(book, root) == [
        ("Andy Weir - The Martian.m4b", "Andy Weir/The Martian/Andy Weir - The Martian.m4b")
    ]


def test_new_home_inside_the_books_own_folder(make_library):
    # "Andy Weir/" holds one book: it becomes "Andy Weir/The Martian/".
    root = make_library("Andy Weir/01.mp3", "Andy Weir/02.mp3", "Andy Weir/cover.jpg")
    tags = {"01.mp3": {"album": "The Martian", "author": "Andy Weir"}}
    [book] = plan_for(root, tags=tags).books
    assert book.status == "ready"
    assert moves(book, root) == [
        ("Andy Weir/01.mp3", "Andy Weir/The Martian/01.mp3"),
        ("Andy Weir/02.mp3", "Andy Weir/The Martian/02.mp3"),
        ("Andy Weir/cover.jpg", "Andy Weir/The Martian/cover.jpg"),
    ]


def test_folder_names_that_differ_only_in_case_are_spelled_the_same(make_library, tmp_path):
    root = make_library("Carrie.m4b", "It.m4b")
    tags = {
        "Carrie.m4b": {"album": "Carrie", "author": "Stephen King"},
        "It.m4b": {"album": "It", "author": "stephen king"},
    }
    plan = plan_for(root, tmp_path / "out", tags)
    assert [b.target.parent.name for b in plan.books] == ["Stephen King", "Stephen King"]


# --- companion files (covers, .cue, ...) ---


def test_companions_with_the_same_name_go_along(make_library):
    root = make_library("The Trial.m4b", "The Trial.jpg", "The Trial.cue", "Cover.jpg")
    tags = {"The Trial.m4b": {"album": "The Trial", "author": "Franz Kafka"}}
    [book] = plan_for(root, tags=tags).books
    assert [target for _, target in moves(book, root)] == [
        "Franz Kafka/The Trial/The Trial.m4b",
        "Franz Kafka/The Trial/The Trial.cue",
        "Franz Kafka/The Trial/The Trial.jpg",
    ]  # Cover.jpg belongs to nothing in particular, so it stays


def test_companions_mentioning_the_title_go_along(make_library):
    root = make_library("Garth Nix - Sabriel 01.mp3", "cover - Garth Nix - Sabriel.jpg")
    tags = {"Garth Nix - Sabriel 01.mp3": {"album": "Sabriel", "author": "Garth Nix"}}
    [book] = plan_for(root, tags=tags).books
    assert "cover - Garth Nix - Sabriel.jpg" in [source for source, _ in moves(book, root)]


def test_companion_matching_two_books_stays(make_library):
    root = make_library("Dune.m4b", "Dune Messiah.m4b", "Dune Messiah cover.jpg")
    tags = {"Dune.m4b": {"album": "Dune"}, "Dune Messiah.m4b": {"album": "Dune Messiah"}}
    plan = plan_for(root, tags=tags)
    sources = [source for book in plan.books for source, _ in moves(book, root)]
    assert "Dune Messiah cover.jpg" not in sources


def test_short_titles_dont_claim_files(make_library):
    root = make_library("It.m4b", "Kitten pictures.jpg")
    plan = plan_for(root, tags={"It.m4b": {"album": "It", "author": "Stephen King"}})
    assert find_companions([b.book for b in plan.books]) == {}


# --- conflicts: nothing is ever overwritten ---


def test_target_folder_already_exists(make_library):
    root = make_library("Frank Herbert - Dune/01.mp3", "Frank Herbert/Dune/notes.txt")
    [book] = plan_for(root).books
    assert book.status == "conflict"
    assert "already exists" in book.reason


def test_target_file_already_exists(make_library, tmp_path):
    root = make_library("Andy Weir - The Martian.m4b")
    existing = tmp_path / "out" / "Andy Weir" / "The Martian" / "Andy Weir - The Martian.m4b"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"")
    [book] = plan_for(root, tmp_path / "out").books
    assert book.status == "conflict"


def test_two_books_aiming_for_the_same_folder(make_library):
    root = make_library("a/01.mp3", "b/01.mp3")
    tags = {"01.mp3": {"album": "Dune", "author": "Frank Herbert"}}
    plan = plan_for(root, tags=tags)
    assert [b.status for b in plan.books] == ["conflict", "conflict"]
    assert plan.books[0].reason == "2 books would go to the same folder."


def test_one_book_inside_another(make_library):
    # A book "Sabriel" and a series "Sabriel": "Garth Nix/Sabriel/" and
    # "Garth Nix/Sabriel/Lirael/" would nest.
    root = make_library("a.m4b", "b.m4b")
    tags = {
        "a.m4b": {"album": "Sabriel", "author": "Garth Nix"},
        "b.m4b": {"album": "Lirael", "author": "Garth Nix", "series": "Sabriel"},
    }
    plan = plan_for(root, tags=tags)
    statuses = {b.book.get("title"): (b.status, b.reason) for b in plan.books}
    assert statuses["Sabriel"][0] == "conflict"
    assert statuses["Lirael"][1] == "One book's folder would end up inside another book's folder."


def test_destination_inside_the_books_own_folder(make_library):
    root = make_library("Frank Herbert - Dune/01.mp3")
    [book] = plan_for(root, root / "Frank Herbert - Dune" / "sorted").books
    assert book.status == "conflict"
    assert "inside this book's own folder" in book.reason


def test_landing_inside_a_folder_with_files_that_stay(make_library):
    # "Frank Herbert/stray 01.mp3" can't be placed (it sits next to a book
    # folder and has no album tag), so it stays where it is.
    root = make_library("Dune/01.mp3", "Frank Herbert/stray 01.mp3", "Frank Herbert/Messiah/m.mp3")
    tags = {"01.mp3": {"album": "Dune", "author": "Frank Herbert"}}
    book = next(b for b in plan_for(root, tags=tags).books if b.book.get("title") == "Dune")
    assert book.status == "conflict"
    assert "'Frank Herbert', which holds another book's files" in book.reason


def test_landing_inside_a_folder_whose_files_are_leaving_is_fine(make_library):
    # "Frank Herbert/" is itself a book that moves into "Frank Herbert/Children of Dune/".
    root = make_library("Dune/01.mp3", "Frank Herbert/c1.mp3")
    tags = {
        "01.mp3": {"album": "Dune", "author": "Frank Herbert"},
        "c1.mp3": {"album": "Children of Dune", "author": "Frank Herbert"},
    }
    plan = plan_for(root, tags=tags)
    assert [b.status for b in plan.books] == ["ready", "ready"]


def test_path_too_long_for_windows(make_library, tmp_path):
    root = make_library("Andy Weir - The Martian.m4b")
    [book] = plan_for(root, tmp_path / ("x" * 240)).books
    assert book.status == "conflict"
    assert "too long for Windows" in book.reason


def test_first_reason_is_kept(make_library):
    root = make_library("a/01.mp3", "b/01.mp3", "Frank Herbert/Dune/x.txt")
    tags = {"01.mp3": {"album": "Dune", "author": "Frank Herbert"}}
    plan = plan_for(root, tags=tags)
    assert all("already exists" in b.reason for b in plan.books)


# --- the plan as a whole ---


def test_with_status(make_library):
    root = make_library("Frank Herbert/Dune/01.mp3", "Andy Weir - The Martian.m4b")
    plan = plan_for(root)
    assert [b.book.get("title") for b in plan.with_status("ready")] == ["The Martian"]
    assert [b.book.get("title") for b in plan.with_status("in place")] == ["Dune"]
    assert plan.with_status("conflict") == []


@pytest.mark.parametrize("template", [ABS, PRESETS["genre"].template, "{title}"])
def test_planning_changes_nothing_on_disk(make_library, template):
    root = make_library(
        "Frank Herbert - Dune/01.mp3",
        "Andy Weir/01.mp3",
        "The Trial.m4b",
        "The Trial.jpg",
        "loose 01.mp3",
    )
    before = snapshot(root)
    plan_for(root, template=template)
    assert snapshot(root) == before
