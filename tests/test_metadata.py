"""Tests for metadata.py: combining tags, names and parent folders."""

import shutil
from pathlib import Path

from mutagen.mp4 import MP4

from shelftidy.metadata import Book, describe_book, describe_books
from shelftidy.presets import PRESETS
from shelftidy.scanner import FoundBook, scan
from shelftidy.tags import read_album
from shelftidy.template import render

ROOT = Path("library")  # nothing is read from disk in most tests, so this needn't exist


def folder_book(relative: str, *files: str) -> FoundBook:
    path = ROOT / relative
    return FoundBook("folder", path, tuple(path / f for f in (files or ["01.mp3"])))


def file_book(relative: str) -> FoundBook:
    file = ROOT / relative
    return FoundBook("files", file.parent, (file,))


def fake_tags(by_file_name: dict[str, dict[str, str]]):
    """A stand-in for tags.read_tags: looks the file's name up in a dictionary."""
    return lambda path: by_file_name.get(path.name, {})


NO_TAGS = fake_tags({})


def details(book: Book) -> dict[str, tuple[str, str]]:
    """{field: (value, source)}, for easy comparing."""
    return {name: (d.value, d.source) for name, d in book.details.items()}


# --- tags come first ---


def test_tags_win_over_the_folder_name():
    tags = {
        "01.mp3": {
            "album": "Dune Messiah",
            "author": "Frank Herbert",
            "narrator": "Scott Brick",
            "series": "Dune",
            "series_number": "2",
            "genre": "Science Fiction",
            "year": "1969",
        }
    }
    book = describe_book(folder_book("Some Other Author - Wrong Title"), ROOT, fake_tags(tags))
    assert details(book) == {
        "title": ("Dune Messiah", "tags"),
        "author": ("Frank Herbert", "tags"),
        "narrator": ("Scott Brick", "tags"),
        "series": ("Dune", "tags"),
        "series_number": ("2", "tags"),
        "genre": ("Science Fiction", "tags"),
        "year": ("1969", "tags"),
    }


def test_missing_tags_are_filled_in_from_the_folder_name():
    tags = {"01.mp3": {"album": "Dune Messiah"}}
    book = describe_book(folder_book("Frank Herbert - Dune #2 - Whatever"), ROOT, fake_tags(tags))
    assert details(book) == {
        "title": ("Dune Messiah", "tags"),
        "author": ("Frank Herbert", "folder name"),
        "series": ("Dune", "folder name"),
        "series_number": ("2", "folder name"),
    }


# --- choosing the book title ---


def test_album_is_the_book_title():
    tags = {"01.mp3": {"album": "Dune", "track_title": "Chapter 01"}}
    book = describe_book(folder_book("x", "01.mp3", "02.mp3"), ROOT, fake_tags(tags))
    assert book.get("title") == "Dune"


def test_chapter_title_never_used_for_a_book_with_several_files():
    tags = {"01.mp3": {"track_title": "Chapter 01"}}
    book = describe_book(
        folder_book("Frank Herbert - Dune", "01.mp3", "02.mp3"), ROOT, fake_tags(tags)
    )
    assert details(book)["title"] == ("Dune", "folder name")


def test_title_tag_used_for_a_single_file_book():
    tags = {"Dune.m4b": {"track_title": "Dune"}}
    book = describe_book(file_book("Dune.m4b"), ROOT, fake_tags(tags))
    assert details(book)["title"] == ("Dune", "tags")


def test_junk_removed_from_tag_titles_and_series():
    tags = {"01.mp3": {"album": "Dune (Unabridged)", "series": "Dune [MP3]"}}
    book = describe_book(folder_book("x"), ROOT, fake_tags(tags))
    assert book.get("title") == "Dune"
    assert book.get("series") == "Dune"


def test_last_first_author_in_tags_is_flipped():
    tags = {"01.mp3": {"author": "Herbert, Frank"}}
    book = describe_book(folder_book("Dune"), ROOT, fake_tags(tags))
    assert book.get("author") == "Frank Herbert"


def test_only_the_first_file_is_read():
    files_read = []

    def counting_reader(path):
        files_read.append(path.name)
        return {}

    describe_book(folder_book("Dune", "01.mp3", "02.mp3", "03.mp3"), ROOT, counting_reader)
    assert files_read == ["01.mp3"]


# --- names ---


def test_no_tags_at_all_uses_the_folder_name():
    book = describe_book(folder_book("Frank Herbert - 1965 - Dune {Scott Brick}"), ROOT, NO_TAGS)
    assert details(book) == {
        "title": ("Dune", "folder name"),
        "author": ("Frank Herbert", "folder name"),
        "narrator": ("Scott Brick", "folder name"),
        "year": ("1965", "folder name"),
    }


def test_loose_file_uses_the_file_name():
    book = describe_book(file_book("Frank Herbert - Dune.m4b"), ROOT, NO_TAGS)
    assert details(book) == {
        "title": ("Dune", "file name"),
        "author": ("Frank Herbert", "file name"),
    }


def test_title_is_known_even_for_a_plain_name():
    book = describe_book(folder_book("Dune"), ROOT, NO_TAGS)
    assert details(book) == {"title": ("Dune", "folder name")}


# --- parent folders (libraries that are already partly organised) ---


def test_parent_folder_is_the_author():
    book = describe_book(folder_book("Frank Herbert/Dune"), ROOT, NO_TAGS)
    assert details(book) == {
        "title": ("Dune", "folder name"),
        "author": ("Frank Herbert", "parent folder"),
    }


def test_parent_folder_author_for_a_loose_file():
    book = describe_book(file_book("Frank Herbert/Dune.m4b"), ROOT, NO_TAGS)
    assert book.details["author"].source == "parent folder"


def test_author_series_book_layout():
    book = describe_book(folder_book("Frank Herbert/Dune/2 - Dune Messiah"), ROOT, NO_TAGS)
    assert details(book) == {
        "title": ("Dune Messiah", "folder name"),
        "series_number": ("2", "folder name"),
        "series": ("Dune", "parent folder"),
        "author": ("Frank Herbert", "parent folder"),
    }


def test_series_folder_spotted_from_a_number_in_the_tags():
    tags = {"01.mp3": {"series_number": "2"}}
    book = describe_book(folder_book("Frank Herbert/Dune/Dune Messiah"), ROOT, fake_tags(tags))
    assert book.get("series") == "Dune"
    assert book.get("author") == "Frank Herbert"


def test_series_folder_spotted_from_the_series_in_the_tags():
    tags = {"01.mp3": {"series": "dune"}}
    book = describe_book(folder_book("Frank Herbert/Dune/Dune Messiah"), ROOT, fake_tags(tags))
    assert book.get("author") == "Frank Herbert"  # not "Dune"


def test_book_name_beats_parent_folder():
    book = describe_book(folder_book("Stephen King/Frank Herbert - Dune"), ROOT, NO_TAGS)
    assert details(book)["author"] == ("Frank Herbert", "folder name")


def test_generic_container_folders_are_not_authors():
    for container in ["Downloads", "Audiobooks", "unsorted"]:
        book = describe_book(folder_book(f"{container}/Dune"), ROOT, NO_TAGS)
        assert book.get("author") is None, container


def test_books_directly_in_the_library_have_no_parent_folder():
    book = describe_book(file_book("Dune.m4b"), ROOT, NO_TAGS)
    assert book.get("author") is None


def test_parent_folders_above_the_library_are_never_used():
    root = Path("Frank Herbert/library")
    found = FoundBook("folder", root / "Dune", (root / "Dune" / "01.mp3",))
    assert describe_book(found, root, NO_TAGS).get("author") is None


# --- what the rest of Shelftidy uses ---


def test_fields_gives_plain_values_for_templates():
    tags = {"01.mp3": {"album": "Dune", "track_title": "Chapter 1", "author": "Frank Herbert"}}
    book = describe_book(folder_book("x", "01.mp3", "02.mp3"), ROOT, fake_tags(tags))
    assert book.fields() == {"title": "Dune", "author": "Frank Herbert"}


def test_describe_books_keeps_the_order():
    books = describe_books([folder_book("B"), folder_book("A")], ROOT, NO_TAGS)
    assert [b.get("title") for b in books] == ["B", "A"]


# --- everything together, with real files ---


def test_real_files_from_scan_to_folder_names(tmp_path):
    """Scanner + tags + metadata + template, with real tagged .m4b files."""
    root = tmp_path / "library"
    folder = root / "Downloads"
    folder.mkdir(parents=True)
    fixture = Path(__file__).parent / "fixtures" / "silent.m4b"
    for name, part in [("messiah 1.m4b", 1), ("messiah 2.m4b", 2)]:
        shutil.copy(fixture, folder / name)
        audio = MP4(folder / name)
        if audio.tags is None:
            audio.add_tags()
        audio["©alb"] = ["Dune Messiah (Unabridged)"]
        audio["©nam"] = [f"Part {part}"]
        audio["aART"] = ["Herbert, Frank"]
        audio["©mvn"] = ["Dune"]
        audio["©mvi"] = [2]
        audio["©day"] = ["1969"]
        audio["©nrt"] = ["Scott Brick"]
        audio.save()

    found = scan(root, album_of=read_album).books
    assert len(found) == 1  # both parts are one book

    book = describe_books(found, root)[0]
    assert render(PRESETS["audiobookshelf"].template, book.fields()) == (
        "Frank Herbert",
        "Dune",
        "Vol 2 - 1969 - Dune Messiah {Scott Brick}",
    )


# --- title tags that hold more than the title (seen in a real library) ---


def test_series_and_parts_read_out_of_the_title_tag():
    album = "A Court of Mist and Fury: Part 1 (A Court of Thorns and Roses #2) (Unabridged)"
    tags = {"p1.m4b": {"album": album, "author": "Sarah J. Maas"}}
    book = describe_book(file_book("p1.m4b"), ROOT, fake_tags(tags))
    assert details(book) == {
        "title": ("A Court of Mist and Fury", "tags"),
        "author": ("Sarah J. Maas", "tags"),
        "series": ("A Court of Thorns and Roses", "tags"),
        "series_number": ("2", "tags"),
    }


def test_author_series_title_inside_the_album_tag():
    album = "Brandon Sanderson - Mistborn 01 - The Final Empire"
    tags = {"p1.m4b": {"album": album, "author": "Brandon Sanderson"}}
    book = describe_book(file_book("p1.m4b"), ROOT, fake_tags(tags))
    assert book.fields() == {
        "title": "The Final Empire",
        "author": "Brandon Sanderson",
        "series": "Mistborn",
        "series_number": "1",
    }


def test_series_tag_beats_series_in_the_title():
    tags = {
        "01.mp3": {"album": "Dune Messiah (Dune Saga #2)", "series": "Dune", "series_number": "2"}
    }
    book = describe_book(folder_book("x"), ROOT, fake_tags(tags))
    assert book.get("series") == "Dune"


def test_translators_are_not_authors():
    tags = {
        "k.m4b": {
            "album": "The Metamorphosis",
            "author": "Franz Kafka, Susan Bernofsky (translator)",
        }
    }
    book = describe_book(file_book("k.m4b"), ROOT, fake_tags(tags))
    assert book.get("author") == "Franz Kafka"


def test_title_tag_without_letters_is_ignored():
    # Real tag from a library: the title tag held only the track number.
    tags = {"The Eleventh Metal.mp3": {"track_title": " - 06/16"}}
    book = describe_book(file_book("The Eleventh Metal.mp3"), ROOT, fake_tags(tags))
    assert details(book)["title"] == ("The Eleventh Metal", "file name")
