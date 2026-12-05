"""Build a messy, fake audiobook library for trying Shelftidy out safely.

    uv run python scripts/make_demo_library.py

Creates sandbox/demo-library (deleting any previous demo library first). The
"audiobooks" are copies of the tiny silent files in tests/fixtures, some with tags
and some without, laid out in the many ways real libraries get messy.
"""

import shutil
from pathlib import Path

from mutagen.id3 import ID3, TALB, TCON, TPE1
from mutagen.mp4 import MP4

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "tests" / "fixtures"
TARGET = REPO / "sandbox" / "demo-library"


def add(relative: str, **mp4_tags) -> Path:
    """Copy a silent file to TARGET/relative (format from the extension) and tag it."""
    path = TARGET / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / f"silent{path.suffix.lower()}", path)
    if mp4_tags:
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        for key, value in mp4_tags.items():
            audio[key] = value if isinstance(value, list) else [value]
        audio.save()
    return path


def main() -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)  # only ever the demo folder this script made

    # Untagged mp3 book, junk in the folder name
    for n in (1, 2, 3):
        add(f"Frank_Herbert - Dune (Unabridged) [MP3]/{n:02}.mp3")

    # Tagged m4b, "Last, First" author and a series in the folder name
    add(
        "Herbert, Frank - Dune #02 - Dune Messiah/Dune Messiah.m4b",
        **{"©alb": "Dune Messiah", "©nrt": "Scott Brick", "©day": "1969"},
    )

    # Fully tagged m4b sitting in a generic Downloads folder
    add(
        "Downloads/phm_final_v2.m4b",
        **{
            "©alb": "Project Hail Mary",
            "aART": "Andy Weir",
            "©nrt": "Ray Porter",
            "©gen": "Science Fiction",
            "©day": "2021",
        },
    )

    # A book in two .m4b parts, grouped by their album tag
    for part in (1, 2):
        add(
            f"Andy Weir/The Martian part {part}.m4b",
            **{"©alb": "The Martian", "©nam": f"Part {part}", "aART": "Andy Weir"},
        )

    # Already organised the Audiobookshelf way, with disc folders
    for disc in (1, 2):
        add(
            "Terry Goodkind/Sword of Truth/Vol 1 - 1994 - Wizards First Rule {Sam Tsoutsouvas}"
            f"/CD{disc}/01.mp3"
        )

    # A loose single-file book with an accented author name
    add("Brontë, Charlotte - Jane Eyre.m4b")

    # Loose mp3s that share an album tag (one book) ...
    for n in (1, 2):
        path = add(f"track{n:02}.mp3")
        tags = ID3()
        tags.add(TALB(text=["The Hobbit"]))
        tags.add(TPE1(text=["J.R.R. Tolkien"]))
        tags.add(TCON(text=["(101)"]))
        tags.save(path)
    # ... and one that can't be matched to any book
    add("mystery-track.mp3")

    # A folder mixing .m4b and .mp3: Shelftidy should refuse to guess
    add("Mixed Up/book.m4b")
    add("Mixed Up/bonus.mp3")

    # Things that should be ignored
    (TARGET / "Covers").mkdir()
    (TARGET / "Covers" / "dune.jpg").write_bytes(b"not really a picture")
    add("Frank_Herbert - Dune (Unabridged) [MP3]/._01.mp3")  # macOS helper file

    count = sum(1 for p in TARGET.rglob("*") if p.is_file())
    print(f"Made {count} files in {TARGET}")
    print(f'Try:  uv run shelftidy scan "{TARGET}"')


if __name__ == "__main__":
    main()
