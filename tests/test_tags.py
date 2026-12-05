"""Tests for tags.py: reading tags from real (tiny, silent) audio files.

Each test copies a file from tests/fixtures into a throwaway folder, writes tags
into the copy with mutagen (as other programs would), then checks what read_tags
finds.
"""

import shutil
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import COMM, ID3, MVIN, MVNM, TALB, TCOM, TCON, TDRC, TIT2, TPE1, TPE2, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggopus import OggOpus

from shelftidy.scanner import scan
from shelftidy.tags import read_album, read_tags

FIXTURES = Path(__file__).parent / "fixtures"


def copy_fixture(tmp_path: Path, extension: str, name: str = "book") -> Path:
    """Copy the silent .mp3/.m4b/.flac/.opus file into tmp_path and return the copy."""
    target = tmp_path / f"{name}{extension}"
    shutil.copy(FIXTURES / f"silent{extension}", target)
    return target


def mp3_with(tmp_path: Path, *frames, name: str = "book") -> Path:
    path = copy_fixture(tmp_path, ".mp3", name)
    tags = ID3()
    for frame in frames:
        tags.add(frame)
    tags.save(path)
    return path


def m4b_with(tmp_path: Path, name: str = "book", **atoms) -> Path:
    path = copy_fixture(tmp_path, ".m4b", name)
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    for key, value in atoms.items():
        audio[key] = value
    audio.save()
    return path


def vorbis_with(tmp_path: Path, extension: str, **comments) -> Path:
    path = copy_fixture(tmp_path, extension)
    audio = FLAC(path) if extension == ".flac" else OggOpus(path)
    for key, value in comments.items():
        audio[key] = value
    audio.save()
    return path


def freeform(text: str) -> list[MP4FreeForm]:
    """MP4 files store custom tags (like SERIES) as raw bytes."""
    return [MP4FreeForm(text.encode("utf-8"))]


FF = "----:com.apple.iTunes:"

EVERYTHING = {
    "album": "Dune Messiah",
    "track_title": "Chapter 01",
    "author": "Frank Herbert",
    "narrator": "Scott Brick",
    "series": "Dune",
    "series_number": "2",
    "genre": "Science Fiction",
    "year": "1969",
}


# --- .mp3 (ID3 tags) ---


def test_mp3_every_field(tmp_path):
    path = mp3_with(
        tmp_path,
        TALB(text=["Dune Messiah"]),
        TIT2(text=["Chapter 01"]),
        TPE2(text=["Frank Herbert"]),
        TXXX(desc="NARRATOR", text=["Scott Brick"]),
        TXXX(desc="SERIES", text=["Dune"]),
        TXXX(desc="SERIES-PART", text=["02"]),
        TCON(text=["Science Fiction"]),
        TDRC(text=["1969-01-01"]),
    )
    assert read_tags(path) == EVERYTHING


def test_mp3_fallbacks(tmp_path):
    path = mp3_with(
        tmp_path,
        TPE1(text=["Frank Herbert"]),  # artist, used when there's no album artist
        TCOM(text=["Scott Brick"]),  # composer, used when there's no NARRATOR tag
        MVNM(text=["Dune"]),  # "movement name", used when there's no SERIES tag
        MVIN(text=["2/7"]),  # "movement 2 of 7"
    )
    assert read_tags(path) == {
        "author": "Frank Herbert",
        "narrator": "Scott Brick",
        "series": "Dune",
        "series_number": "2",
    }


def test_mp3_album_artist_preferred_over_artist(tmp_path):
    path = mp3_with(tmp_path, TPE1(text=["Scott Brick"]), TPE2(text=["Frank Herbert"]))
    assert read_tags(path)["author"] == "Frank Herbert"


def test_mp3_custom_tag_names_ignore_case(tmp_path):
    path = mp3_with(tmp_path, TXXX(desc="Series", text=["Dune"]), TXXX(desc="narrator", text=["X"]))
    assert read_tags(path) == {"series": "Dune", "narrator": "X"}


def test_mp3_several_authors_joined_with_ampersand(tmp_path):
    path = mp3_with(tmp_path, TPE1(text=["Douglas Preston", "Lincoln Child"]))
    assert read_tags(path)["author"] == "Douglas Preston & Lincoln Child"


def test_mp3_old_style_numeric_genre(tmp_path):
    path = mp3_with(tmp_path, TCON(text=["(17)"]))  # genre number 17 means "Rock"
    assert read_tags(path)["genre"] == "Rock"


@pytest.mark.parametrize("genre", ["Audiobook", "audiobooks", "Speech", "(101)", "Other"])
def test_genres_that_say_nothing_are_dropped(tmp_path, genre):
    # (101) is the old numeric code for "Speech"
    path = mp3_with(tmp_path, TCON(text=[genre]), TALB(text=["Dune"]))
    assert read_tags(path) == {"album": "Dune"}


@pytest.mark.parametrize(
    ("comment", "narrator"),
    [
        ("Read by Allan Corduner (u)", "Allan Corduner"),
        ("Narrated by Michael Kramer. The number-one bestselling author...", "Michael Kramer"),
        ("narrated by: Scott Brick", "Scott Brick"),
    ],
)
def test_narrator_from_a_read_by_comment(tmp_path, comment, narrator):
    path = mp3_with(tmp_path, COMM(lang="eng", desc="", text=[comment]))
    assert read_tags(path) == {"narrator": narrator}


def test_narrator_tag_beats_the_comment(tmp_path):
    path = mp3_with(
        tmp_path, TCOM(text=["Scott Brick"]), COMM(lang="eng", desc="", text=["Read by Someone"])
    )
    assert read_tags(path)["narrator"] == "Scott Brick"


def test_comments_that_dont_name_a_narrator_are_ignored(tmp_path):
    path = mp3_with(tmp_path, COMM(lang="eng", desc="", text=["Ripped by Dallis24, great book"]))
    assert read_tags(path) == {}


def test_m4b_narrator_from_comment(tmp_path):
    path = m4b_with(tmp_path, **{"©cmt": ["Narrated by Jeff Hays."]})
    assert read_tags(path) == {"narrator": "Jeff Hays"}


# --- .m4b / .m4a (MP4 tags) ---


def test_m4b_every_field(tmp_path):
    path = m4b_with(
        tmp_path,
        **{
            "©alb": ["Dune Messiah"],
            "©nam": ["Chapter 01"],
            "aART": ["Frank Herbert"],
            FF + "NARRATOR": freeform("Scott Brick"),
            FF + "SERIES": freeform("Dune"),
            FF + "SERIES-PART": freeform("2"),
            "©gen": ["Science Fiction"],
            "©day": ["1969-01-01T08:00:00Z"],
        },
    )
    assert read_tags(path) == EVERYTHING


def test_m4b_fallbacks(tmp_path):
    path = m4b_with(
        tmp_path,
        **{
            "©ART": ["Frank Herbert"],
            "©wrt": ["Scott Brick"],
            "©mvn": ["Dune"],
            "©mvi": [2],  # stored as a number, not text
        },
    )
    assert read_tags(path) == {
        "author": "Frank Herbert",
        "narrator": "Scott Brick",
        "series": "Dune",
        "series_number": "2",
    }


def test_m4b_narrator_tag_used_by_audible_tools(tmp_path):
    path = m4b_with(tmp_path, **{"©nrt": ["Scott Brick"], "©wrt": ["Someone Else"]})
    assert read_tags(path)["narrator"] == "Scott Brick"


def test_m4b_custom_tag_names_ignore_case(tmp_path):
    path = m4b_with(tmp_path, **{FF + "series": freeform("Dune")})
    assert read_tags(path) == {"series": "Dune"}


# --- .flac and .opus (Vorbis comments) ---


@pytest.mark.parametrize("extension", [".flac", ".opus"])
def test_vorbis_every_field(tmp_path, extension):
    path = vorbis_with(
        tmp_path,
        extension,
        album="Dune Messiah",
        title="Chapter 01",
        albumartist="Frank Herbert",
        narrator="Scott Brick",
        series="Dune",
        **{"series-part": "2"},
        genre="Science Fiction",
        date="1969",
    )
    assert read_tags(path) == EVERYTHING


def test_vorbis_fallbacks(tmp_path):
    path = vorbis_with(
        tmp_path,
        ".flac",
        artist="Frank Herbert",
        composer="Scott Brick",
        movementname="Dune",
        movement="2",
    )
    assert read_tags(path) == {
        "author": "Frank Herbert",
        "narrator": "Scott Brick",
        "series": "Dune",
        "series_number": "2",
    }


# --- cleaning up values ---


@pytest.mark.parametrize(
    ("date", "year"),
    [
        ("1969", "1969"),
        ("1969-05-01", "1969"),
        ("2021-03-04T00:00:00Z", "2021"),
        ("c. 1965", "1965"),
    ],
)
def test_year_is_just_the_year(tmp_path, date, year):
    path = vorbis_with(tmp_path, ".flac", date=date)
    assert read_tags(path)["year"] == year


def test_values_without_a_year_or_number_are_dropped(tmp_path):
    path = vorbis_with(tmp_path, ".flac", date="unknown", movement="none", album="Dune")
    assert read_tags(path) == {"album": "Dune"}


def test_blank_values_are_ignored(tmp_path):
    path = vorbis_with(tmp_path, ".flac", albumartist="   ", artist="Frank Herbert")
    assert read_tags(path) == {"author": "Frank Herbert"}


def test_repeated_values_are_not_doubled(tmp_path):
    path = vorbis_with(tmp_path, ".flac", artist=["Frank Herbert", "Frank Herbert"])
    assert read_tags(path)["author"] == "Frank Herbert"


# --- files without usable tags never cause errors ---


@pytest.mark.parametrize("extension", [".mp3", ".m4b", ".flac", ".opus"])
def test_untagged_files_give_nothing(tmp_path, extension):
    assert read_tags(copy_fixture(tmp_path, extension)) == {}


def test_empty_file_gives_nothing(tmp_path):
    path = tmp_path / "empty.m4b"
    path.write_bytes(b"")
    assert read_tags(path) == {}


def test_corrupt_file_gives_nothing(tmp_path):
    path = tmp_path / "corrupt.mp3"
    path.write_bytes(b"ID3\x04\x00\x00garbage" * 50)
    assert read_tags(path) == {}


def test_missing_file_gives_nothing(tmp_path):
    assert read_tags(tmp_path / "not-here.mp3") == {}


def test_non_audio_file_gives_nothing(tmp_path):
    path = tmp_path / "cover.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0 not really a picture")
    assert read_tags(path) == {}


# --- safety ---


def test_reading_does_not_change_the_file(tmp_path):
    path = mp3_with(tmp_path, TALB(text=["Dune"]), TPE1(text=["Frank Herbert"]))
    before = path.read_bytes()
    read_tags(path)
    assert path.read_bytes() == before


# --- read_album and the scanner ---


def test_read_album(tmp_path):
    assert read_album(mp3_with(tmp_path, TALB(text=["Dune"]))) == "Dune"
    assert read_album(copy_fixture(tmp_path, ".flac")) is None


def test_scanner_groups_m4b_parts_by_real_album_tags(tmp_path):
    folder = tmp_path / "library" / "Frank Herbert"
    folder.mkdir(parents=True)
    m4b_with(folder, name="Dune part 1", **{"©alb": ["Dune"]})
    m4b_with(folder, name="Dune part 2", **{"©alb": ["Dune"]})
    m4b_with(folder, name="Messiah", **{"©alb": ["Dune Messiah"]})

    result = scan(tmp_path / "library", album_of=read_album)

    assert [[f.name for f in book.files] for book in result.books] == [
        ["Dune part 1.m4b", "Dune part 2.m4b"],
        ["Messiah.m4b"],
    ]
