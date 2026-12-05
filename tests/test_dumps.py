"""Tests for Open Library's dumps: downloading them and building the local copy (dumps.py),
and the `shelftidy dumps` commands.

Nothing here uses the internet: downloads come from ``FakeServer``, which serves the
tiny made-up dumps in tests/fixtures/dumps (see make_dumps.py there).
"""

import gzip
import io
import json
import re
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shelftidy import dumps, settings
from shelftidy.cli import app
from shelftidy.dumps import Dump, DumpError, build, edition_series, find_dumps, parse_series
from shelftidy.localdb import DB_NAME, LocalCopy
from shelftidy.openlibrary import genre_of, suggests_genre

FIXTURES = Path(__file__).parent / "fixtures" / "dumps"
MONTH = "2026-01-31"
KEPT = {"/works/OL1W", "/works/OL2W", "/works/OL3W", "/works/OL5W", "/works/OL6W", "/works/OL7W"}

runner = CliRunner()


def invoke(*args: str, answer: str | None = None, code: int = 0):
    result = runner.invoke(app, list(args), input=answer, env={"COLUMNS": "200"})
    assert result.exit_code == code, result.output
    return result


def fixture_files() -> dict[str, Path]:
    return find_dumps([FIXTURES])


def works(path: Path) -> dict[str, dict]:
    """The built copy's works, by key, with the JSON lists decoded."""
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    rows = {}
    for row in db.execute("SELECT * FROM works"):
        row = dict(row)
        for name in ("author_name", "series_name", "series_position", "genre_name", "subject"):
            row[name] = json.loads(row[name]) if row[name] else None
        rows[row["key"]] = row
    db.close()
    return rows


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """A local copy built from the fixture dumps with the usual options (built once)."""
    folder = tmp_path_factory.mktemp("copy")
    return build(fixture_files(), folder).path


# --- building ---


def test_build_keeps_works_with_two_editions_or_an_english_one(built):
    assert set(works(built)) == KEPT  # not: one French edition, no editions, no title


def test_build_takes_series_and_genre_names_from_the_other_dump(built):
    sabriel = works(built)["/works/OL1W"]
    assert sabriel["title"] == "Sabriel"
    assert sabriel["author_name"] == ["Garth Nix"]
    assert sabriel["series_name"] == ["Old Kingdom"]
    assert sabriel["series_position"] == ["1"]
    assert sabriel["genre_name"] == ["Fantasy"]  # not the "subject" tag
    assert sabriel["edition_count"] == 2


def test_build_uses_a_series_the_editions_agree_on(built):
    dune = works(built)["/works/OL2W"]
    assert dune["series_name"][0].casefold() == "dune chronicles"
    assert dune["series_position"] == ["2"]
    assert dune["author_name"] == ["Herbert, Frank"]


def test_build_ignores_publisher_series_and_series_from_one_edition(built):
    rows = works(built)
    assert rows["/works/OL5W"]["series_name"] is None  # "Gollancz classics ..."
    assert rows["/works/OL6W"]["series_name"] is None  # only one edition says so


def test_build_skips_authors_it_cannot_name(built):
    assert works(built)["/works/OL7W"]["author_name"] == ["Agatha Christie"]


def test_build_keeps_only_subjects_that_suggest_a_genre(built):
    rows = works(built)
    assert rows["/works/OL1W"]["subject"] == ["Fantasy fiction", "Juvenile fiction"]
    assert rows["/works/OL5W"]["subject"] is None


def test_trimmed_subjects_give_the_same_genre():
    subjects = ["Necromancy", "Juvenile fiction", "Magic", "Fantasy fiction", "Fantasy"]
    trimmed = [s for s in subjects if suggests_genre(s)]
    assert trimmed == ["Juvenile fiction", "Fantasy fiction", "Fantasy"]
    assert genre_of({"subject": subjects}) == genre_of({"subject": trimmed}) == "Fantasy"


def test_build_options_change_which_works_are_kept(tmp_path):
    files = fixture_files()
    everything = build(files, tmp_path / "all", min_editions=0)
    assert set(works(everything.path)) == KEPT | {"/works/OL4W", "/works/OL8W"}
    no_english = build(files, tmp_path / "strict", keep_english=False)
    assert set(works(no_english.path)) == KEPT - {"/works/OL3W"}


def test_build_records_what_it_was_built_from(built):
    copy = LocalCopy(built)
    assert copy.dump_month == MONTH
    assert copy.built
    assert copy.info["rows"] == str(len(KEPT))
    assert copy.info["min_editions"] == "2"
    assert copy.info["keep_english"] == "yes"
    assert copy.info["sample"] == ""
    copy.close()


def test_build_result_says_how_many_and_how_big(tmp_path):
    result = build(fixture_files(), tmp_path)
    assert result.rows == len(KEPT)
    assert result.size == result.path.stat().st_size > 0
    assert result.month == MONTH
    assert sorted(p.name for p in tmp_path.iterdir()) == [DB_NAME]  # nothing left over


def test_build_with_a_sample_reads_only_the_first_records(tmp_path):
    result = build(fixture_files(), tmp_path, min_editions=0, sample=3)
    assert result.rows <= 3
    copy = LocalCopy(result.path)
    assert copy.info["sample"] == "3"
    copy.close()


def test_a_failed_build_leaves_the_old_copy_alone(tmp_path, monkeypatch):
    build(fixture_files(), tmp_path)
    before = (tmp_path / DB_NAME).read_bytes()

    def broken(row):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(dumps, "_row", broken)
    with pytest.raises(RuntimeError):
        build(fixture_files(), tmp_path)
    assert (tmp_path / DB_NAME).read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [DB_NAME]


def test_build_without_the_other_dump_has_no_series_or_genre_names(tmp_path):
    files = {kind: path for kind, path in fixture_files().items() if kind != "other"}
    rows = works(build(files, tmp_path).path)
    assert rows["/works/OL1W"]["series_name"] is None
    assert rows["/works/OL1W"]["genre_name"] is None
    assert rows["/works/OL2W"]["series_name"] is not None  # from the editions


# --- series written in editions ---


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["Old Kingdom ;", "1"], ("Old Kingdom", "1")),
        (["Old Kingdom ;", "v. 3"], ("Old Kingdom", "3")),
        (["Dune Chronicles, #2"], ("Dune Chronicles", "2")),
        (["Discworld ; no. 12"], ("Discworld", "12")),
        (["Wheel of Time (Book 4)"], ("Wheel of Time", "4")),
        (["Star wars"], ("Star wars", None)),
        ([], None),
        ([""], None),
    ],
)
def test_parse_series(texts, expected):
    assert parse_series(texts) == expected


def test_edition_series_needs_two_editions_that_agree():
    assert edition_series([["Saga ;", "1"], ["Saga, #1"]]) == ("Saga", "1")
    assert edition_series([["Saga ;", "1"]]) == (None, None)
    assert edition_series([["Saga ;", "1"], ["Other ;", "1"]]) == (None, None)
    assert edition_series([]) == (None, None)


def test_edition_series_drops_the_number_if_editions_disagree():
    assert edition_series([["Saga ;", "1"], ["Saga ;", "2"]]) == ("Saga", None)
    assert edition_series([["Saga ;", "1"], ["Saga"]]) == ("Saga", None)  # one number only


def test_edition_series_ignores_publisher_series():
    for name in ("Penguin classics", "Large print books", "Library of America"):
        assert edition_series([[name], [name]]) == (None, None)


# --- finding dump files ---


def test_find_dumps_in_a_folder():
    files = find_dumps([FIXTURES])
    assert sorted(files) == ["authors", "editions", "other", "works"]
    assert files["works"].name == f"ol_dump_works_{MONTH}.txt.gz"


def test_find_dumps_takes_the_newest_month(tmp_path):
    for month in ("2025-12-31", MONTH):
        for kind in ("works", "editions", "authors"):
            (tmp_path / f"ol_dump_{kind}_{month}.txt.gz").write_bytes(b"")
    assert find_dumps([tmp_path])["works"].name == f"ol_dump_works_{MONTH}.txt.gz"


def test_find_dumps_says_what_is_missing(tmp_path):
    (tmp_path / f"ol_dump_works_{MONTH}.txt.gz").write_bytes(b"")
    with pytest.raises(DumpError, match="editions and authors dumps"):
        find_dumps([tmp_path])


def test_find_dumps_refuses_a_mix_of_months(tmp_path):
    for kind, month in (("works", MONTH), ("editions", MONTH), ("authors", "2025-12-31")):
        (tmp_path / f"ol_dump_{kind}_{month}.txt.gz").write_bytes(b"")
    with pytest.raises(DumpError, match="different months"):
        find_dumps([tmp_path])


def test_find_dumps_accepts_files_one_by_one():
    files = [
        FIXTURES / f"ol_dump_{kind}_{MONTH}.txt.gz" for kind in ("works", "editions", "authors")
    ]
    assert sorted(find_dumps(files)) == ["authors", "editions", "works"]


# --- downloading (from a fake server) ---


class Response:
    def __init__(self, body: bytes, status: int, url: str, headers: dict, chunk_hook=None):
        self._body = io.BytesIO(body)
        self.status = status
        self._url = url
        self.headers = headers
        self._chunk_hook = chunk_hook

    def geturl(self) -> str:
        return self._url

    def read(self, size: int = -1) -> bytes:
        data = self._body.read(size)
        if data and self._chunk_hook:
            self._chunk_hook()
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeServer:
    """Open Library's dump links and archive.org's downloads, from the fixture files."""

    def __init__(self, month: str = MONTH, kinds=("works", "editions", "authors", "other")):
        self.month = month
        self.files = {
            kind: (FIXTURES / f"ol_dump_{kind}_{MONTH}.txt.gz").read_bytes() for kind in kinds
        }
        self.requests: list[tuple[str, str, str | None]] = []
        self.ignore_range = False
        self.cut_short = False
        self.stop_after_chunks: int | None = None
        self.send_length = True
        self.fail: Exception | None = None

    def url(self, kind: str) -> str:
        return (
            f"https://archive.org/download/ol_dump_{self.month}/ol_dump_{kind}_{self.month}.txt.gz"
        )

    def __call__(self, request, timeout=None, context=None):
        wanted = request.get_header("Range")
        self.requests.append((request.get_method(), request.full_url, wanted))
        if self.fail:
            raise self.fail
        assert request.get_header("User-agent", "").startswith("Shelftidy/")
        match = re.search(r"ol_dump_(\w+?)_(latest|\d{4}-\d{2}-\d{2})\.txt\.gz$", request.full_url)
        kind = match[1]
        body = self.files[kind]
        if request.get_method() == "HEAD":
            headers = {"Content-Length": str(len(body))} if self.send_length else {}
            return Response(b"", 200, self.url(kind), headers)
        status = 200
        if wanted and not self.ignore_range:
            start, _, end = wanted.removeprefix("bytes=").partition("-")
            body = body[int(start) : int(end) + 1 if end else None]
            status = 206
        if self.cut_short:
            body = body[: len(body) // 2]
        hook = None
        if self.stop_after_chunks is not None:
            chunks = iter(range(self.stop_after_chunks + 1))

            def hook():
                if next(chunks) == self.stop_after_chunks:
                    raise KeyboardInterrupt

        return Response(body, status, self.url(kind), {}, hook)


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setattr(dumps, "urlopen", fake)
    return fake


def a_dump(server: FakeServer, kind: str = "works") -> Dump:
    return dumps.latest_dumps(server, kinds=[kind])[0]


def test_latest_dumps_follows_the_link_to_the_month(server):
    found = dumps.latest_dumps(server)
    assert [d.kind for d in found] == ["works", "editions", "authors", "other"]
    works_dump = found[0]
    assert works_dump.month == MONTH
    assert works_dump.name == f"ol_dump_works_{MONTH}.txt.gz"
    assert works_dump.url == server.url("works")
    assert works_dump.size == len(server.files["works"])
    assert works_dump.size_known
    assert server.requests[0] == ("HEAD", dumps.LATEST_URL.format(kind="works"), None)


def test_latest_dumps_guesses_the_size_if_the_server_does_not_say(server):
    server.send_length = False
    found = dumps.latest_dumps(server, kinds=["editions"])[0]
    assert found.size == dumps.APPROXIMATE_SIZES["editions"]
    assert not found.size_known


def test_latest_dumps_explains_a_failure(server):
    server.fail = OSError("no connection")
    with pytest.raises(DumpError, match="latest works dump: no connection"):
        dumps.latest_dumps(server)


def test_latest_dumps_refuses_an_unexpected_link(server, monkeypatch):
    monkeypatch.setattr(server, "url", lambda kind: "https://example.org/something.zip")
    with pytest.raises(DumpError, match="Unexpected"):
        dumps.latest_dumps(server)


def test_download_writes_the_whole_file(server, tmp_path):
    dump = a_dump(server)
    seen = []
    path = dumps.download(dump, tmp_path, server, on_bytes=seen.append)
    assert path == tmp_path / dump.name
    assert path.read_bytes() == server.files["works"]
    assert sum(seen) == dump.size
    assert not (tmp_path / (dump.name + ".part")).exists()


def test_download_continues_a_part_file(server, tmp_path):
    dump = a_dump(server)
    whole = server.files["works"]
    (tmp_path / (dump.name + ".part")).write_bytes(whole[:100])
    seen = []
    path = dumps.download(dump, tmp_path, server, on_bytes=seen.append)
    assert server.requests[-1][2] == "bytes=100-"
    assert path.read_bytes() == whole
    assert sum(seen) == len(whole)  # the progress bar counts what was already there


def test_download_starts_again_if_the_server_sends_everything(server, tmp_path):
    dump = a_dump(server)
    server.ignore_range = True
    (tmp_path / (dump.name + ".part")).write_bytes(b"x" * 100)
    path = dumps.download(dump, tmp_path, server)
    assert path.read_bytes() == server.files["works"]


def test_download_starts_again_if_the_part_file_is_too_big(server, tmp_path):
    dump = a_dump(server)
    (tmp_path / (dump.name + ".part")).write_bytes(b"x" * (dump.size + 10))
    path = dumps.download(dump, tmp_path, server)
    assert server.requests[-1][2] is None
    assert path.read_bytes() == server.files["works"]


def test_download_skips_a_file_it_already_has(server, tmp_path):
    dump = a_dump(server)
    (tmp_path / dump.name).write_bytes(server.files["works"])
    before = len(server.requests)
    dumps.download(dump, tmp_path, server)
    assert len(server.requests) == before


def test_a_download_that_stops_early_keeps_the_part_file(server, tmp_path):
    dump = a_dump(server)
    server.cut_short = True
    with pytest.raises(DumpError, match="stopped early"):
        dumps.download(dump, tmp_path, server)
    assert (tmp_path / (dump.name + ".part")).exists()
    assert not (tmp_path / dump.name).exists()
    server.cut_short = False
    assert dumps.download(dump, tmp_path, server).read_bytes() == server.files["works"]


def test_download_sample_keeps_complete_records(tmp_path):
    lines = [f"/type/work\t/works/OL{i}W\t1\tdate\t{{}}\n".encode() for i in range(500)]
    body = gzip.compress(b"".join(lines))

    def opener(request, timeout=None, context=None):
        start, end = request.get_header("Range").removeprefix("bytes=").split("-")
        assert start == "0"
        return Response(body[: int(end) // 3], 206, "", {})  # only part of the file

    dump = Dump(
        "works",
        "https://x/ol_dump_works_2026-01-31.txt.gz",
        "ol_dump_works_2026-01-31.txt.gz",
        "2026-01-31",
        10**9,
        True,
    )
    path = dumps.download_sample(dump, tmp_path, lines=40, opener=opener)
    assert path.name == "ol_dump_works_2026-01-31.sample.txt.gz"
    assert gzip.decompress(path.read_bytes()) == b"".join(lines[:40])


def test_download_sample_drops_a_record_cut_off_at_the_end(tmp_path):
    lines = [f"/type/work\t/works/OL{i}W\t1\tdate\t{{}}\n".encode() for i in range(5000)]
    body = gzip.compress(b"".join(lines), compresslevel=0)  # so a cut lands mid-record

    def opener(request, timeout=None, context=None):
        return Response(body[: len(body) // 2], 206, "", {})

    dump = Dump(
        "works", "https://x/w.gz", "ol_dump_works_2026-01-31.txt.gz", MONTH, len(body), True
    )
    path = dumps.download_sample(dump, tmp_path, lines=10_000, opener=opener)
    kept = gzip.decompress(path.read_bytes())
    assert 0 < kept.count(b"\n") < 5000
    assert kept == b"".join(lines[: kept.count(b"\n")])  # only whole records


def test_space_needed_counts_what_is_left_to_download(tmp_path):
    first = Dump("works", "u", "ol_dump_works_2026-01-31.txt.gz", MONTH, 1000, True)
    second = Dump("authors", "u", "ol_dump_authors_2026-01-31.txt.gz", MONTH, 500, True)
    (tmp_path / first.name).write_bytes(b"")  # done
    (tmp_path / (second.name + ".part")).write_bytes(b"x" * 200)
    to_download, building = dumps.space_needed([first, second], tmp_path)
    assert to_download == 300
    assert building == 1500 + dumps.OUTPUT_ROOM


def test_default_memory_limit_is_half_the_memory(monkeypatch):
    monkeypatch.setattr(dumps, "total_memory", lambda: 16_000_000_000)
    assert dumps.default_memory_limit() == "8GB"
    monkeypatch.setattr(dumps, "total_memory", lambda: None)
    assert dumps.default_memory_limit() == "4GB"


# --- the commands ---


@pytest.fixture
def plenty_of_space(monkeypatch):
    monkeypatch.setattr("shelftidy.cli.free_space", lambda folder: 10**13)


@pytest.fixture
def place(tmp_path, plenty_of_space) -> Path:
    return tmp_path / "OpenLibrary"


def test_download_asks_first_then_builds(server, place):
    result = invoke("dumps", "download", "--folder", str(place), answer="y\nn\n")
    assert "Open Library's dumps of 2026-01-31" in result.output
    assert "Still to download" in result.output
    assert "Built the local copy: 6 works" in result.output
    assert settings.local_copy_folder() == place
    copy = LocalCopy.open(place)
    assert copy is not None and copy.dump_month == MONTH
    copy.close()
    assert len(dumps.dump_files_in(place)) == 4  # answered "n" to deleting them


def test_download_can_be_declined(server, place):
    result = invoke("dumps", "download", "--folder", str(place), answer="n\n")
    assert "Nothing was downloaded" in result.output
    assert not any(method == "GET" for method, _, _ in server.requests)
    assert LocalCopy.open(place) is None


def test_download_with_yes_keeps_the_dumps(server, place):
    result = invoke("dumps", "download", "--folder", str(place), "--yes")
    assert "Kept the dumps" in result.output
    assert len(dumps.dump_files_in(place)) == 4


def test_download_can_delete_the_dumps_after_building(server, place):
    result = invoke("dumps", "download", "--folder", str(place), "--yes", "--delete-dumps")
    assert "Deleted the dumps" in result.output
    assert dumps.dump_files_in(place) == []
    assert (place / DB_NAME).exists()


def test_download_refuses_without_enough_space(server, tmp_path, monkeypatch):
    monkeypatch.setattr("shelftidy.cli.free_space", lambda folder: 1000)
    result = invoke("dumps", "download", "--folder", str(tmp_path), "--yes", code=1)
    assert "Not enough space" in result.output
    assert "--folder" in result.output
    assert not any(method == "GET" for method, _, _ in server.requests)


def test_a_stopped_download_continues_next_time(server, place, monkeypatch):
    monkeypatch.setattr(dumps, "CHUNK", 64)
    server.stop_after_chunks = 2  # Ctrl+C during the first file
    result = invoke("dumps", "download", "--folder", str(place), "--yes", code=130)
    assert "Run the same command again" in result.output
    part = place / f"ol_dump_works_{MONTH}.txt.gz.part"
    assert part.stat().st_size == 128
    server.stop_after_chunks = None
    invoke("dumps", "download", "--yes")  # the folder is remembered
    assert ("GET", server.url("works"), "bytes=128-") in server.requests
    assert (place / f"ol_dump_works_{MONTH}.txt.gz").read_bytes() == server.files["works"]
    assert (place / DB_NAME).exists()


def test_a_failed_download_says_how_to_continue(server, place, monkeypatch):
    server.cut_short = True
    result = invoke("dumps", "download", "--folder", str(place), "--yes", code=1)
    assert "stopped" in result.output and "Run the same command again" in result.output


def test_download_sample_tries_everything_quickly(server, place):
    result = invoke("dumps", "download", "--folder", str(place), "--sample", "5", "--yes")
    assert "Built the local copy" in result.output
    names = sorted(p.name for p in dumps.dump_files_in(place))
    assert names == [f"ol_dump_{k}_{MONTH}.sample.txt.gz" for k in sorted(server.files)]
    assert all(
        wanted and wanted.startswith("bytes=0-") for m, _, wanted in server.requests if m == "GET"
    )
    assert "Built the local copy: 5 works" in result.output  # a sample keeps every work
    copy = LocalCopy.open(place)
    assert copy.info["sample"] == "5"
    assert copy.info["min_editions"] == "0"
    copy.close()
    status = invoke("dumps", "status").output
    assert "small sample" in status
    assert "Kept: every work" in status


def test_update_after_a_sample_uses_the_usual_options(server, place):
    invoke("dumps", "download", "--folder", str(place), "--sample", "5", "--yes")
    server.month = "2026-02-28"
    result = invoke("dumps", "update", "--yes")
    assert "Built the local copy: 6 works" in result.output
    copy = LocalCopy.open(place)
    assert copy.info["min_editions"] == "2" and copy.info["sample"] == ""
    copy.close()


def test_build_times_are_shown_in_local_time():
    from datetime import datetime

    from shelftidy.cli import _local_time

    moment = datetime(2026, 12, 5, 10, 29, 6).astimezone()
    assert _local_time(moment.isoformat()) == "2026-12-05 at 10:29"
    assert _local_time("not a time") == "not a time"


def test_build_from_files_you_already_have(place):
    result = invoke("dumps", "build", str(FIXTURES), "--folder", str(place))
    assert "Built the local copy: 6 works" in result.output
    assert settings.local_copy_folder() == place


def test_build_options(place):
    result = invoke("dumps", "build", str(FIXTURES), "--folder", str(place), "--min-editions", "0")
    assert "8 works" in result.output
    copy = LocalCopy.open(place)
    assert copy.info["min_editions"] == "0"
    copy.close()


def test_build_warns_without_the_other_dump(place):
    files = [
        FIXTURES / f"ol_dump_{kind}_{MONTH}.txt.gz" for kind in ("works", "editions", "authors")
    ]
    result = invoke("dumps", "build", *map(str, files), "--folder", str(place))
    assert 'no "other" dump' in result.output
    assert "Built the local copy" in result.output


def test_build_explains_missing_dumps(tmp_path, place):
    result = invoke("dumps", "build", str(tmp_path), "--folder", str(place), code=1)
    assert "Couldn't find the works, editions and authors dumps" in result.output


def test_build_explains_a_failure(place, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(dumps, "build", broken)
    result = invoke("dumps", "build", str(FIXTURES), "--folder", str(place), code=1)
    assert "Building the local copy failed" in result.output and "out of memory" in result.output


def test_status_without_a_copy(server):
    result = invoke("dumps", "status")
    assert "There's no local copy yet" in result.output
    assert "The latest dumps are from 2026-01-31" in result.output


def test_status_with_a_copy(server, place):
    invoke("dumps", "build", str(FIXTURES), "--folder", str(place))
    result = invoke("dumps", "status")
    assert str(place) in result.output
    assert "6 works" in result.output
    assert "from the dumps of 2026-01-31" in result.output
    assert "2+ editions, or any English edition" in result.output
    assert "It's up to date" in result.output
    server.month = "2026-02-28"
    assert "Newer dumps are out (2026-02-28)" in invoke("dumps", "status").output


def test_status_when_offline(server, place):
    server.fail = OSError("no connection")
    result = invoke("dumps", "status")
    assert "Couldn't check Open Library for newer dumps" in result.output


def test_update_when_up_to_date(server, place):
    invoke("dumps", "build", str(FIXTURES), "--folder", str(place))
    result = invoke("dumps", "update")
    assert "up to date" in result.output
    assert not any(method == "GET" for method, _, _ in server.requests)


def test_update_gets_newer_dumps_with_the_same_options(server, place):
    invoke("dumps", "build", str(FIXTURES), "--folder", str(place), "--min-editions", "0")
    server.month = "2026-02-28"
    result = invoke("dumps", "update", "--yes", "--delete-dumps")
    assert "Built the local copy: 8 works" in result.output
    copy = LocalCopy.open(place)
    assert copy.dump_month == "2026-02-28"
    assert copy.info["min_editions"] == "0"
    copy.close()
    assert dumps.dump_files_in(place) == []


def test_remove_deletes_only_what_shelftidy_made(server, place):
    invoke("dumps", "download", "--folder", str(place), "--yes")
    (place / "my notes.txt").write_text("keep me")
    result = invoke("dumps", "remove", answer="y\n")
    assert DB_NAME in result.output
    assert sorted(p.name for p in place.iterdir()) == ["my notes.txt"]
    assert settings.local_copy_folder() == settings.default_local_copy_folder()


def test_remove_asks_first(place):
    invoke("dumps", "build", str(FIXTURES), "--folder", str(place))
    result = invoke("dumps", "remove", answer="n\n")
    assert "Nothing was deleted" in result.output
    assert (place / DB_NAME).exists()


def test_remove_with_yes_also_removes_the_empty_folder(place):
    invoke("dumps", "build", str(FIXTURES), "--folder", str(place))
    invoke("dumps", "remove", "--yes")
    assert not place.exists()


def test_remove_with_nothing_there():
    assert "nothing to remove" in invoke("dumps", "remove").output


def test_find_dumps_prefers_whole_dumps_to_samples(tmp_path):
    for kind in ("works", "editions", "authors"):
        for name in (f"ol_dump_{kind}_{MONTH}.sample.txt.gz", f"ol_dump_{kind}_{MONTH}.txt.gz"):
            (tmp_path / name).write_bytes(b"")
    assert find_dumps([tmp_path])["works"].name == f"ol_dump_works_{MONTH}.txt.gz"


@pytest.mark.parametrize(
    ("limit", "threads"),
    [("7GB", 3), ("16GB", 8), ("1GB", 1), ("500MB", 1), ("8 GiB", 4), ("lots", 2)],
)
def test_threads_follow_the_memory_limit(limit, threads, monkeypatch):
    monkeypatch.setattr(dumps.os, "cpu_count", lambda: 12)
    assert dumps.threads_for(limit) == threads


def test_threads_never_exceed_the_cores(monkeypatch):
    monkeypatch.setattr(dumps.os, "cpu_count", lambda: 2)
    assert dumps.threads_for("64GB") == 2


def test_build_shows_each_stage_and_how_long_it_took(place):
    result = invoke(
        "dumps", "build", str(FIXTURES), "--folder", str(place), "--memory-limit", "4GB"
    )
    assert "Building with up to 4GB of memory and 2 threads" in result.output
    assert "Reading authors: " in result.output
    assert "Writing the local copy: " in result.output


def test_a_failed_build_says_which_stage_and_what_to_try(place, monkeypatch):
    def runs_out(con, files, min_editions, keep_english, sample, stage):
        stage("Counting editions")
        raise MemoryError("Out of Memory Error: failed to allocate data")

    monkeypatch.setattr(dumps, "_transform", runs_out)
    result = invoke("dumps", "build", str(FIXTURES), "--folder", str(place), code=1)
    assert "failed while counting editions" in result.output
    assert "--memory-limit 4GB" in result.output
    assert not (place / DB_NAME).exists()


@pytest.mark.parametrize(("limit", "expected"), [("8GB", "2GB"), ("2GB", "1GB"), ("lots", "1GB")])
def test_writing_uses_less_memory(limit, expected):
    assert dumps.export_memory_limit(limit) == expected


def test_a_second_build_in_the_same_folder_leaves_the_first_alone(tmp_path):
    import subprocess
    import sys

    temp = tmp_path / dumps.TEMP_FOLDER
    temp.mkdir()
    in_progress = tmp_path / (DB_NAME + dumps.BUILDING_SUFFIX)
    in_progress.write_bytes(b"the other build's work")
    holder = subprocess.Popen(  # another build, in another window
        [
            sys.executable,
            "-c",
            "import duckdb, sys; con = duckdb.connect(sys.argv[1]); print('ready', flush=True); "
            "sys.stdin.read()",
            str(temp / "build.duckdb"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        with pytest.raises(DumpError, match="Another build of the local copy is already running"):
            build(fixture_files(), tmp_path)
        assert in_progress.read_bytes() == b"the other build's work"
        assert (temp / "build.duckdb").exists()
    finally:
        holder.communicate("")


def test_a_build_starts_afresh_after_one_was_killed(tmp_path):
    import duckdb

    temp = tmp_path / dumps.TEMP_FOLDER
    temp.mkdir()
    con = duckdb.connect(str(temp / "build.duckdb"))
    con.execute("CREATE TABLE authors AS SELECT 1 AS half_done")  # left by a killed build
    con.close()
    (tmp_path / (DB_NAME + dumps.BUILDING_SUFFIX)).write_bytes(b"half written")
    assert build(fixture_files(), tmp_path).rows == len(KEPT)
    assert sorted(p.name for p in tmp_path.iterdir()) == [DB_NAME]


def test_the_command_explains_another_build_is_running(place, monkeypatch):
    def busy(*args, **kwargs):
        raise DumpError("Another build of the local copy is already running in a folder.")

    monkeypatch.setattr(dumps, "build", busy)
    result = invoke("dumps", "build", str(FIXTURES), "--folder", str(place), code=1)
    assert "Another build of the local copy is already running" in result.output
