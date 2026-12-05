"""Tests for scanner.py: deciding what counts as one book."""

from pathlib import Path

import pytest

from shelftidy.scanner import ScanResult, is_disc_folder, scan


def summary(result: ScanResult, root: Path) -> list[tuple[str, str, list[str]]]:
    """Turn a scan result into short, readable text for comparing in tests:
    (kind, book path, [file paths]), all relative to the library and with "/"."""

    def rel(path: Path) -> str:
        return path.relative_to(root).as_posix() or "."

    return [(b.kind, rel(b.path), [rel(f) for f in b.files]) for b in result.books]


def problems(result: ScanResult, root: Path) -> list[str]:
    return [p.path.relative_to(root).as_posix() or "." for p in result.problems]


# --- ordinary book folders ---


def test_folder_of_mp3s_is_one_book(make_library):
    root = make_library("Dune/01.mp3", "Dune/02.mp3", "Dune/cover.jpg")
    assert summary(scan(root), root) == [("folder", "Dune", ["Dune/01.mp3", "Dune/02.mp3"])]


def test_folder_with_one_m4b_is_one_book(make_library):
    root = make_library("Dune/Dune.m4b", "Dune/cover.jpg")
    assert summary(scan(root), root) == [("folder", "Dune", ["Dune/Dune.m4b"])]


@pytest.mark.parametrize("extension", [".flac", ".ogg", ".opus", ".aac", ".wma", ".m4a"])
def test_other_audio_formats(make_library, extension):
    root = make_library(f"Dune/01{extension}")
    assert summary(scan(root), root) == [("folder", "Dune", [f"Dune/01{extension}"])]


def test_extensions_in_capitals_count(make_library):
    root = make_library("Dune/DUNE.M4B")
    assert len(scan(root).books) == 1


def test_books_inside_author_folders(make_library):
    root = make_library(
        "Frank Herbert/Dune/01.mp3",
        "Frank Herbert/Dune Messiah/01.mp3",
        "Andy Weir/Project Hail Mary/Project Hail Mary.m4b",
    )
    assert [path for _, path, _ in summary(scan(root), root)] == [
        "Andy Weir/Project Hail Mary",
        "Frank Herbert/Dune",
        "Frank Herbert/Dune Messiah",
    ]


# --- discs ---


@pytest.mark.parametrize(
    "discs",
    [("CD1", "CD2"), ("Disc 1", "Disc 2"), ("disk01", "disk02"), ("Dune - CD 1", "Dune - CD 2")],
)
def test_disc_folders_make_one_book(make_library, discs):
    root = make_library(f"Dune/{discs[0]}/01.mp3", f"Dune/{discs[1]}/01.mp3", "Dune/cover.jpg")
    assert summary(scan(root), root) == [
        ("folder", "Dune", [f"Dune/{discs[0]}/01.mp3", f"Dune/{discs[1]}/01.mp3"])
    ]


def test_disc_folders_directly_in_library_are_problems(make_library):
    root = make_library("CD1/01.mp3", "CD2/01.mp3")
    result = scan(root)
    assert result.books == []
    assert problems(result, root) == ["CD1", "CD2"]


def test_disc_folders_mixed_with_other_books_are_not_one_big_book(make_library):
    root = make_library(
        "Frank Herbert/Dune - Disc 1/01.mp3",
        "Frank Herbert/Dune - Disc 2/01.mp3",
        "Frank Herbert/Dune Messiah/01.mp3",
    )
    result = scan(root)
    assert [path for _, path, _ in summary(result, root)] == ["Frank Herbert/Dune Messiah"]
    assert problems(result, root) == ["Frank Herbert/Dune - Disc 1", "Frank Herbert/Dune - Disc 2"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("CD1", True),
        ("cd 2", True),
        ("Disc 10", True),
        ("DISK3", True),
        ("Dune - CD 1", True),
        ("Dune_Disc1", True),
        ("Discworld", False),
        ("Discworld 1", False),
        ("Abcd1", False),
        ("Dune", False),
        ("CD", False),
    ],
)
def test_is_disc_folder(name, expected):
    assert is_disc_folder(Path(name)) is expected


# --- several .m4b files in one folder ---


def test_several_m4bs_without_tags_are_separate_books(make_library):
    root = make_library("Frank Herbert/Dune.m4b", "Frank Herbert/Dune Messiah.m4b")
    assert summary(scan(root), root) == [
        ("files", "Frank Herbert", ["Frank Herbert/Dune Messiah.m4b"]),
        ("files", "Frank Herbert", ["Frank Herbert/Dune.m4b"]),
    ]


def test_m4b_parts_with_same_album_are_one_book(make_library):
    root = make_library("Dune/Dune Part 1.m4b", "Dune/Dune Part 2.m4b")
    result = scan(root, album_of=lambda _: "Dune")
    assert summary(result, root) == [
        ("folder", "Dune", ["Dune/Dune Part 1.m4b", "Dune/Dune Part 2.m4b"])
    ]


def test_album_comparison_ignores_case_and_spaces(make_library):
    root = make_library("Dune/Part 1.m4b", "Dune/Part 2.m4b")
    albums = {"Part 1.m4b": "Dune", "Part 2.m4b": " DUNE "}
    result = scan(root, album_of=lambda f: albums[f.name])
    assert [kind for kind, _, _ in summary(result, root)] == ["folder"]


def test_m4bs_with_different_albums_are_separate_books(make_library):
    root = make_library("Herbert/Dune 1.m4b", "Herbert/Dune 2.m4b", "Herbert/Messiah.m4b")
    albums = {"Dune 1.m4b": "Dune", "Dune 2.m4b": "Dune", "Messiah.m4b": "Dune Messiah"}
    result = scan(root, album_of=lambda f: albums[f.name])
    assert summary(result, root) == [
        ("files", "Herbert", ["Herbert/Dune 1.m4b", "Herbert/Dune 2.m4b"]),
        ("files", "Herbert", ["Herbert/Messiah.m4b"]),
    ]


def test_mixed_m4b_and_mp3_in_one_folder_is_a_problem(make_library):
    root = make_library("Dune/Dune.m4b", "Dune/01.mp3")
    result = scan(root)
    assert result.books == []
    assert problems(result, root) == ["Dune"]
    assert ".m4b/.m4a files and .mp3-style files" in result.problems[0].reason


# --- loose files ---


def test_loose_m4bs_in_library_are_each_a_book(make_library):
    root = make_library("Dune.m4b", "Project Hail Mary.m4b")
    assert summary(scan(root), root) == [
        ("files", ".", ["Dune.m4b"]),
        ("files", ".", ["Project Hail Mary.m4b"]),
    ]


def test_loose_mp3s_without_tags_are_a_problem(make_library):
    root = make_library("01.mp3", "02.mp3", "03.mp3")
    result = scan(root)
    assert result.books == []
    assert problems(result, root) == ["."]
    assert "3 loose audio files" in result.problems[0].reason


def test_loose_mp3s_grouped_by_album(make_library):
    root = make_library("dune-01.mp3", "dune-02.mp3", "weir-01.mp3", "mystery 07.mp3")
    albums = {"dune-01.mp3": "Dune", "dune-02.mp3": "Dune", "weir-01.mp3": "Hail Mary"}
    result = scan(root, album_of=lambda f: albums.get(f.name))
    assert summary(result, root) == [
        ("files", ".", ["dune-01.mp3", "dune-02.mp3"]),
        ("files", ".", ["weir-01.mp3"]),
    ]
    assert (
        "1 loose audio file here can't be matched to a book (no album tag): mystery 07.mp3."
        in result.problems[0].reason
    )


def test_loose_mp3s_next_to_book_folders_are_a_problem(make_library):
    # Audiobookshelf warns about this too: loose files beside books get mixed up.
    root = make_library("Frank Herbert/stray 01.mp3", "Frank Herbert/Dune/01.mp3")
    result = scan(root)
    assert summary(result, root) == [
        ("folder", "Frank Herbert/Dune", ["Frank Herbert/Dune/01.mp3"])
    ]
    assert problems(result, root) == ["Frank Herbert"]


# --- things that are ignored ---


def test_hidden_and_system_folders_are_ignored(make_library):
    root = make_library(
        ".shelftidy/runs/01.mp3",
        "@eaDir/Dune/01.mp3",
        "$RECYCLE.BIN/01.mp3",
        "__MACOSX/Dune/01.mp3",
        "Dune/01.mp3",
    )
    assert [path for _, path, _ in summary(scan(root), root)] == ["Dune"]


def test_macos_helper_files_are_ignored(make_library):
    root = make_library("Dune/Dune.m4b", "Dune/._Dune.m4b", "._Other.m4b")
    assert summary(scan(root), root) == [("folder", "Dune", ["Dune/Dune.m4b"])]


def test_folders_without_audio_are_ignored(make_library):
    root = make_library("Covers/dune.jpg", "Notes/readme.txt")
    result = scan(root)
    assert result.books == [] and result.problems == []


def test_empty_library(make_library):
    root = make_library()
    assert scan(root) == ScanResult()


# --- safety and errors ---


def test_scanning_changes_nothing(make_library):
    root = make_library("Dune/01.mp3", "CD1/01.mp3", "loose.mp3", "Book.m4b")
    before = sorted(p.as_posix() for p in root.rglob("*"))
    scan(root)
    assert sorted(p.as_posix() for p in root.rglob("*")) == before


def test_scanning_something_that_is_not_a_folder(tmp_path):
    with pytest.raises(NotADirectoryError):
        scan(tmp_path / "does-not-exist")
    file = tmp_path / "Dune.m4b"
    file.write_bytes(b"")
    with pytest.raises(NotADirectoryError):
        scan(file)


def test_results_come_back_in_the_same_order_every_time(make_library):
    root = make_library("b/01.mp3", "A/01.mp3", "c/01.mp3")
    assert [path for _, path, _ in summary(scan(root), root)] == ["A", "b", "c"]


# --- generic container folders (Downloads, Audiobooks...) ---


def test_generic_folder_with_one_m4b_is_not_a_book_itself(make_library):
    # Otherwise the whole Downloads folder (and everything in it) would be moved.
    root = make_library("Downloads/phm_final_v2.m4b", "Downloads/receipt.pdf")
    assert summary(scan(root), root) == [("files", "Downloads", ["Downloads/phm_final_v2.m4b"])]


def test_generic_folder_names_ignore_case(make_library):
    root = make_library("AUDIOBOOKS/Dune.m4b")
    assert [kind for kind, _, _ in summary(scan(root), root)] == ["files"]


def test_mp3s_in_a_generic_folder_are_loose(make_library):
    root = make_library("Downloads/01.mp3", "Downloads/02.mp3")
    result = scan(root)
    assert result.books == []
    assert problems(result, root) == ["Downloads"]


def test_disc_folders_in_a_generic_folder_are_problems(make_library):
    root = make_library("Downloads/CD1/01.mp3", "Downloads/CD2/01.mp3")
    result = scan(root)
    assert result.books == []
    assert problems(result, root) == ["Downloads/CD1", "Downloads/CD2"]


# --- lone untagged files and book parts ---


def test_lone_file_without_a_track_number_is_a_book(make_library):
    root = make_library("The Eleventh Metal.mp3", "Chapter 01.mp3", "Chapter 02.mp3")
    result = scan(root)
    assert summary(result, root) == [("files", ".", ["The Eleventh Metal.mp3"])]
    assert "2 loose audio files" in result.problems[0].reason


@pytest.mark.parametrize(
    "name", ["01.mp3", "Chapter 1.mp3", "Superior Saturday CD01 (01 of 18).mp3", "Book - 001.mp3"]
)
def test_numbered_loose_files_are_problems(make_library, name):
    result = scan(make_library(name))
    assert result.books == []
    assert len(result.problems) == 1


def test_problem_names_the_files_it_cannot_place(make_library):
    root = make_library("a 01.mp3", "b 02.mp3", "c 03.mp3", "d 04.mp3", "e 05.mp3")
    reason = scan(root).problems[0].reason
    assert "a 01.mp3, b 02.mp3, c 03.mp3 and 2 more." in reason


def test_parts_with_slightly_different_albums_are_one_book(make_library):
    # Real tags from a library: the album differs only by the part.
    root = make_library("Mist 1.m4b", "Mist 2.m4b", "Wings 1.m4b", "Wings 2.m4b", "Wings 3.m4b")
    mist, wings, series = "A Court of Mist and Fury", "A Court of Wings and Ruin", "A Court of"
    albums = {
        "Mist 1.m4b": f"{mist}: Part 1 ({series} Thorns and Roses #2) (Unabridged)",
        "Mist 2.m4b": f"{mist}: Part 2 ({series} Thorns and Roses #2) (Unabridged)",
        "Wings 1.m4b": f"{wings}: Part 1 ({series} Thorns and Roses #3) (Unabridged)",
        "Wings 2.m4b": f"{wings}: Part 2 ({series} Thorns and Roses #3) (Unabridged)",
        "Wings 3.m4b": f"{wings}: Part 3 ({series} Thorns and Roses #3)",  # no "(Unabridged)"
    }
    result = scan(root, album_of=lambda f: albums[f.name])
    assert [len(book.files) for book in result.books] == [2, 3]


def test_different_books_in_a_series_stay_separate(make_library):
    root = make_library("one.m4b", "two.m4b")
    albums = {"one.m4b": "Dune (Dune #1)", "two.m4b": "Dune Messiah (Dune #2)"}
    result = scan(root, album_of=lambda f: albums[f.name])
    assert len(result.books) == 2
