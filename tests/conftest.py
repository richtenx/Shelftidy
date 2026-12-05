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
def no_internet(tmp_path, monkeypatch):
    """Every test: never contact the real Open Library, never touch the real cache.

    Tests that need Open Library pass in a fake ``fetch`` instead.
    """

    def refuse(url):
        raise AssertionError(f"a test tried to use the internet: {url}")

    monkeypatch.setattr("shelftidy.openlibrary._fetch_json", refuse)
    monkeypatch.setattr(
        "shelftidy.openlibrary.user_cache_dir", lambda *args, **kwargs: str(tmp_path / "cache")
    )
