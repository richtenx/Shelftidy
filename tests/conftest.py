"""Helpers shared by all tests. pytest finds this file automatically."""

from pathlib import Path

import pytest


@pytest.fixture
def make_library(tmp_path: Path):
    """Build a fake library of empty files inside a throwaway folder.

    Usage in a test::

        def test_something(make_library):
            root = make_library("Frank Herbert/Dune/01.mp3", "Frank Herbert/Dune/02.mp3")

    The files are empty: the scanner only looks at names, so no real audio is needed.
    """

    def make(*relative_paths: str) -> Path:
        root = tmp_path / "library"
        root.mkdir(exist_ok=True)
        for relative in relative_paths:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
        return root

    return make


@pytest.fixture(autouse=True)
def no_internet(tmp_path_factory, monkeypatch):
    """Every test: never contact the real Open Library, never touch the real cache,
    settings or local copy.

    Tests that need Open Library's answers use their own fake (see test_openlibrary.py).
    """

    def refuse(url, *args, **kwargs):
        raise AssertionError(f"a test tried to use the internet: {url}")

    monkeypatch.setattr("shelftidy.openlibrary._fetch_json", refuse)
    monkeypatch.delenv("SHELFTIDY_CONTACT", raising=False)  # the computer's own setting
    cache = tmp_path_factory.mktemp("cache")  # apart from tmp_path, which tests inspect
    monkeypatch.setattr("shelftidy.openlibrary.user_cache_dir", lambda *a, **k: str(cache))
    monkeypatch.setattr("shelftidy.bookcache.user_cache_dir", lambda *a, **k: str(cache))
    monkeypatch.setattr("shelftidy.dumps.urlopen", refuse)

    # The settings file and the local copy's default folder: never the real ones.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr("shelftidy.settings.user_config_dir", lambda *a, **k: str(home / "config"))
    monkeypatch.setattr("shelftidy.settings.user_data_dir", lambda *a, **k: str(home / "data"))

    # The commands look books up online by default: in tests they get an Open
    # Library that knows no books, so they behave as they would offline.
    from shelftidy.openlibrary import OpenLibrary

    def knows_no_books(cache=None):
        return OpenLibrary(cache=cache, fetch=lambda url: {"docs": []}, sleep=lambda s: None)

    monkeypatch.setattr("shelftidy.cli.OpenLibrary", knows_no_books)


@pytest.fixture(autouse=True)
def no_text_editor(monkeypatch):
    """Every test: never really open Notepad. Commands it would have run are recorded."""
    opened: list[list[str]] = []
    monkeypatch.setattr("shelftidy.changelog._launch", opened.append)
    return opened
