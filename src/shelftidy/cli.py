"""The command-line interface: what happens when you type `shelftidy ...`.

Typer turns ordinary Python functions into commands. Each later milestone adds a
command here (scan, preview, organise, undo, ...), but the real work always lives in
other modules, so this file stays thin.
"""

import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.progress import DownloadColumn, Progress, TransferSpeedColumn

from shelftidy import __version__, scanner
from shelftidy import dumps as ol_dumps
from shelftidy.bookcache import BookCache
from shelftidy.changelog import open_in_text_editor, write_change_log
from shelftidy.display import (
    count,
    free_space,
    human_size,
    moved_files,
    print_history,
    print_plan,
    print_run_result,
    print_scan_report,
    print_undo_plan,
    print_undo_result,
)
from shelftidy.executor import execute, same_drive
from shelftidy.export import write_plan_csv
from shelftidy.localdb import DB_NAME, LocalCopy
from shelftidy.metadata import Book, add_online_details, describe_book, unify_series
from shelftidy.openlibrary import Cache, Mode, OpenLibrary, Searcher
from shelftidy.planner import BookPlan, Move, Plan, make_plan
from shelftidy.presets import (
    DEFAULT_PRESET,
    EXAMPLE_BOOKS,
    PRESETS,
    UnknownPresetError,
    get_preset,
)
from shelftidy.runlog import RunInfo, list_runs
from shelftidy.sanitize import comparison_key
from shelftidy.settings import local_copy_folder, set_local_copy_folder
from shelftidy.tags import read_album
from shelftidy.template import TemplateError, parse, render
from shelftidy.undo import UndoError, execute_undo, plan_undo

app = typer.Typer(
    help="Organise audiobook files into tidy folders. Always previews before changing anything.",
    no_args_is_help=True,  # plain `shelftidy` shows the help text
)


def _show_version(value: bool) -> None:
    """Called by Typer when --version is given: print the version and stop."""
    if value:
        typer.echo(f"shelftidy {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the version and exit.",
            callback=_show_version,
            is_eager=True,  # handle --version before anything else
        ),
    ] = False,
) -> None:
    """Options that apply to every command go here."""
    _use_utf8_output()


def _use_utf8_output() -> None:
    """Write output as UTF-8, so any book name can be shown.

    When output is saved to a file (``shelftidy scan D:\\Audiobooks > list.txt``),
    Windows Python would otherwise use an old character set that can't hold
    names like "東野圭吾", and crash.
    """
    for stream in (sys.stdout, sys.stderr):
        # Only the real outputs: tests swap in their own, which must be left alone.
        if stream in (sys.__stdout__, sys.__stderr__) and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


@app.command()
def presets(
    template: Annotated[
        str | None,
        typer.Option(help='Try out your own template instead, e.g. "{genre}/{author}/{title}".'),
    ] = None,
) -> None:
    """List the built-in folder layouts, with examples of where books would go."""
    console = Console()
    if template is not None:
        try:
            examples = [_example_path(template, book) for book in EXAMPLE_BOOKS]
        except TemplateError as error:
            console.print(f"[red]Problem with the template:[/red] {escape(str(error))}")
            raise typer.Exit(code=1) from None
        console.print(f"Template: {escape(template)}", highlight=False)
        for example in examples:
            console.print(f"  {escape(example)}", highlight=False)
        return

    # escape() stops Rich reading the template's [ ] as colour codes;
    # soft_wrap=True stops Rich cutting long lines short in narrow windows.
    for preset in PRESETS.values():
        default = " (default)" if preset.name == DEFAULT_PRESET else ""
        console.print(
            f"[bold cyan]{preset.name}[/bold cyan]{default}: {escape(preset.description)}"
        )
        console.print(f"  template: {escape(preset.template)}", highlight=False, soft_wrap=True)
        for i, book in enumerate(EXAMPLE_BOOKS):
            label = "  e.g.    " if i == 0 else "          "
            example = escape(_example_path(preset.template, book))
            console.print(f"{label}{example}", highlight=False, soft_wrap=True)
        console.print()
    console.print('Use one with --preset NAME, or try your own with --template "..."')


def _example_path(template: str, book: dict[str, str]) -> str:
    return "/".join(render(template, book))


ModeOption = Annotated[
    Mode | None,
    typer.Option(
        "--mode",
        help="Where to look books up, to fill in missing authors, series and genres: "
        "online (openlibrary.org; only each book's title and author are sent) [default], "
        "offline (nothing leaves this computer; only what's in your files), or dump (your "
        "local copy of Open Library, see `shelftidy dumps`).",
        case_sensitive=False,
        show_default=False,
    ),
]
# The options from before --mode existed, kept so old commands still work.
OnlineFlag = Annotated[bool, typer.Option("--online", hidden=True, help="Same as --mode online.")]
OfflineFlag = Annotated[
    bool, typer.Option("--offline", hidden=True, help="Same as --mode offline.")
]


@app.command()
def scan(
    folder: Annotated[
        Path,
        typer.Argument(help="The folder that contains your audiobooks.", show_default=False),
    ],
    mode: ModeOption = None,
    online: OnlineFlag = False,
    offline: OfflineFlag = False,
) -> None:
    """Show which books Shelftidy finds and what it works out about each one.

    This only reads your files; it never changes anything.
    """
    console = Console()
    root = _existing_folder(console, folder)
    lookup = _start_lookup(console, _choose_mode(console, mode, online, offline))
    books, problems = _read_library(console, root, lookup)
    print_scan_report(console, root, books, problems)


SourceArg = Annotated[
    Path,
    typer.Argument(help="The folder that contains your audiobooks.", show_default=False),
]
DestinationArg = Annotated[
    Path,
    typer.Argument(
        help="Where the tidy library should be. Can be the same folder as SOURCE.",
        show_default=False,
    ),
]
PresetOption = Annotated[
    str | None,
    typer.Option(help=f"A built-in layout (see `shelftidy presets`). [default: {DEFAULT_PRESET}]"),
]
TemplateOption = Annotated[
    str | None,
    typer.Option(help='Your own layout instead, e.g. "{author}/{title}".'),
]


@app.command()
def preview(
    source: SourceArg,
    destination: DestinationArg,
    preset: PresetOption = None,
    template: TemplateOption = None,
    mode: ModeOption = None,
    online: OnlineFlag = False,
    offline: OfflineFlag = False,
    csv: Annotated[
        Path | None,
        typer.Option(help="Also save the plan to this CSV file (it must not exist yet)."),
    ] = None,
) -> None:
    """Show where every book would go, without changing anything.

    Conflicts (a folder that already exists, two books aiming for the same
    place...) are listed with the reason; those books would be skipped.
    """
    console = Console()
    if csv is not None and csv.exists():
        console.print(f"[red]Won't overwrite an existing file:[/red] {escape(str(csv))}")
        raise typer.Exit(code=2)
    lookup = _start_lookup(console, _choose_mode(console, mode, online, offline))
    root, plan, problems = _make_plan(console, source, destination, preset, template, lookup)
    print_plan(console, plan, root, problems)

    if csv is not None:
        rows = write_plan_csv(plan, csv)
        console.print(f"Saved the plan to {escape(str(csv))} ({rows} rows).", highlight=False)


OpenLogOption = Annotated[
    bool,
    typer.Option(
        "--open-log/--no-open-log",
        help="When done, open the change log (a text file saying what was changed) in "
        "Notepad, or TextEdit on a Mac.",
    ),
]


@app.command()
def organise(
    source: SourceArg,
    destination: DestinationArg,
    preset: PresetOption = None,
    template: TemplateOption = None,
    mode: ModeOption = None,
    online: OnlineFlag = False,
    offline: OfflineFlag = False,
    move: Annotated[
        bool,
        typer.Option(
            "--move",
            help="Move the files instead of copying them (undo puts them back).",
        ),
    ] = False,
    open_log: OpenLogOption = True,
) -> None:
    """Copy (or with --move, move) your audiobooks into tidy folders.

    Shows the preview first and only starts after you type "y". Every file is
    logged as it's done, so the run can be undone with `shelftidy undo`.
    """
    console = Console()
    verb = "Move" if move else "Copy"
    lookup = _start_lookup(console, _choose_mode(console, mode, online, offline))
    root, plan, problems = _make_plan(console, source, destination, preset, template, lookup)
    print_plan(console, plan, root, problems)

    ready = plan.with_status("ready")
    if not ready:
        console.print(f"Nothing to {verb.lower()}.")
        return
    files = [f for book_plan in ready for f in moved_files(book_plan)]
    size = sum(f.stat().st_size for f in files)
    # Moving within one drive needs no extra room; copying (or moving across drives) does.
    needed = sum(
        f.stat().st_size for f in files if not (move and _same_drive_as(f, plan.destination))
    )
    free = free_space(plan.destination)
    if free is not None and free < needed:
        console.print(f"[red]Not enough free space to {verb.lower()}. Nothing was changed.[/red]")
        raise typer.Exit(code=1)
    if not move and _is_same_folder(root, plan.destination):
        console.print(
            "[yellow]Note:[/yellow] copying within the same folder keeps the originals "
            "where they are too, so you'll have two of everything until you remove one."
        )

    console.print()
    question = (
        f"{verb} {count(len(ready), 'book')} ({count(len(files), 'file')}, {human_size(size)}) "
        f"to {plan.destination}?"
    )
    if not typer.confirm(question, default=False):
        console.print("Nothing was changed.")
        return

    with Progress(
        *Progress.get_default_columns(), DownloadColumn(), console=console, transient=True
    ) as progress:
        task = progress.add_task(f"{verb[:-1]}ing...", total=size)
        result = execute(plan, root, on_file=lambda _, n: progress.advance(task, n), move=move)
    print_run_result(console, result, moved=move)
    _remember_organised(result.books_done, plan.destination, lookup.label)
    _show_change_log(console, result.log_path, open_log)
    if result.errors:
        raise typer.Exit(code=1)


# "organize" works too, for American spelling.
app.command("organize", hidden=True)(organise)


LibraryArg = Annotated[
    Path,
    typer.Argument(
        help="The organised library (the DESTINATION you organised into).", show_default=False
    ),
]


@app.command()
def history(library: LibraryArg) -> None:
    """List the organise runs logged in a library, newest last."""
    console = Console()
    root = _existing_folder(console, library)
    runs = list_runs(root)
    if not runs:
        console.print(f"No runs have been logged in {escape(str(root))}.", highlight=False)
        return
    print_history(console, runs)


@app.command()
def undo(
    library: LibraryArg,
    run_id: Annotated[
        str | None,
        typer.Argument(
            help="Which run to undo (see `shelftidy history`). [default: the latest]",
            show_default=False,
        ),
    ] = None,
    open_log: OpenLogOption = True,
) -> None:
    """Undo an organise run: shows what would happen, then asks first.

    Copies are moved into LIBRARY/.shelftidy/trash/RUN_ID instead of being
    deleted, and any copy that has changed since is kept where it is.
    """
    console = Console()
    root = _existing_folder(console, library)
    runs = list_runs(root)
    run = _choose_run(console, root, runs, run_id)
    try:
        plan = plan_undo(run)
    except UndoError as error:
        console.print(f"[red]{escape(str(error))}[/red]")
        raise typer.Exit(code=1) from None

    print_undo_plan(console, plan)
    if not plan.to_trash and not plan.to_return and not plan.folders:
        console.print("Nothing to undo.")
        return
    steps = []
    if plan.to_return:
        steps.append(f"putting {count(len(plan.to_return), 'file')} back where they were")
    if plan.to_trash:
        steps.append(f"moving {count(len(plan.to_trash), 'copy', 'copies')} to the trash folder")
    question = f"Undo run {run.run_id}, {' and '.join(steps) or 'removing empty folders'}?"
    if not typer.confirm(question, default=False):
        console.print("Nothing was changed.")
        return
    result = execute_undo(plan)
    print_undo_result(console, plan, result)
    _show_change_log(console, run.log_path, open_log)


@app.command("log")
def change_log(
    library: LibraryArg,
    run_id: Annotated[
        str | None,
        typer.Argument(
            help="Which run (see `shelftidy history`). [default: the latest]",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Open a run's change log in Notepad (TextEdit on a Mac).

    The change log is a text file saying what the run copied or moved, and where
    to, any problems, and whether it has been undone. It's kept next to the run's
    log, in LIBRARY/.shelftidy/runs/RUN_ID.txt.
    """
    console = Console()
    root = _existing_folder(console, library)
    runs = list_runs(root)
    if runs and run_id is None:
        run = runs[-1]
    else:
        run = _choose_run(console, root, runs, run_id)
    _show_change_log(console, run.log_path, open_it=True)


def _show_change_log(console: Console, log_path: Path, open_it: bool) -> None:
    """Write (or rewrite) a run's change log, say where it is, and maybe open it."""
    try:
        path = write_change_log(log_path)
    except OSError as error:
        console.print(f"[yellow]Couldn't write the change log:[/yellow] {escape(str(error))}")
        return
    console.print(f"The change log is in {escape(str(path))}", highlight=False, soft_wrap=True)
    if open_it and not open_in_text_editor(path):
        console.print("Couldn't open it automatically: open that file in any text editor.")


def _choose_run(console: Console, root: Path, runs: list[RunInfo], run_id: str | None) -> RunInfo:
    if not runs:
        console.print(f"[red]No runs have been logged in[/red] {escape(str(root))}")
        raise typer.Exit(code=1)
    if run_id is None:
        not_undone = [run for run in runs if run.undo != "done"]
        if not not_undone:
            console.print("Every run in this library has already been undone.")
            raise typer.Exit(code=1)
        return not_undone[-1]
    for run in runs:
        if run.run_id == run_id.strip():
            return run
    console.print(
        f"[red]No run called {escape(run_id)}.[/red] See them with: shelftidy history "
        f'"{escape(str(root))}"',
        highlight=False,
    )
    raise typer.Exit(code=1)


def _make_plan(
    console: Console,
    source: Path,
    destination: Path,
    preset: str | None,
    template: str | None,
    lookup: "Lookup",
) -> tuple[Path, Plan, list[scanner.Problem]]:
    """Check the options, read the library and plan: shared by preview and organise."""
    layout = _choose_template(console, preset, template)
    root = _existing_folder(console, source)
    target = destination.expanduser().resolve()
    if target.exists() and not target.is_dir():
        console.print(f"[red]Not a folder:[/red] {escape(str(target))}")
        raise typer.Exit(code=2)
    books, problems = _read_library(console, root, lookup)
    with console.status("Planning..."):
        plan = make_plan(books, layout, target)
    return root, plan, problems


def _same_drive_as(file: Path, destination: Path) -> bool:
    existing = next((p for p in [destination, *destination.parents] if p.exists()), destination)
    return same_drive(file, existing)


def _is_same_folder(a: Path, b: Path) -> bool:
    return comparison_key(a) == comparison_key(b)


def _choose_template(console: Console, preset: str | None, template: str | None) -> str:
    """The layout to use: --template, --preset, or the default preset."""
    if preset is not None and template is not None:
        console.print("[red]Use either --preset or --template, not both.[/red]")
        raise typer.Exit(code=2)
    if template is not None:
        try:
            parse(template)  # check it before spending time scanning
        except TemplateError as error:
            console.print(f"[red]Problem with the template:[/red] {escape(str(error))}")
            raise typer.Exit(code=2) from None
        return template
    try:
        return get_preset(preset or DEFAULT_PRESET).template
    except UnknownPresetError as error:
        console.print(f"[red]{escape(str(error))}[/red]")
        raise typer.Exit(code=2) from None


def _existing_folder(console: Console, folder: Path) -> Path:
    root = folder.expanduser().resolve()
    if not root.is_dir():
        console.print(f"[red]Not a folder:[/red] {escape(str(root))}")
        raise typer.Exit(code=2)
    return root


@dataclass
class Lookup:
    """How this run looks books up (see _start_lookup)."""

    mode: Mode
    local_copy: LocalCopy | None = None

    @property
    def label(self) -> str:
        """Which lookup gave a remembered book's details (see bookcache.book_key)."""
        if self.local_copy is not None:
            return f"dump {self.local_copy.built}"
        return self.mode.value


def _choose_mode(console: Console, mode: Mode | None, online: bool, offline: bool) -> Mode:
    """--mode, or the old --online / --offline (online if none is given)."""
    chosen = {m for m, given in ((Mode.ONLINE, online), (Mode.OFFLINE, offline)) if given}
    if mode is not None:
        chosen.add(mode)
    if len(chosen) > 1:
        console.print("[red]Choose one way to look books up:[/red] use just --mode.")
        raise typer.Exit(code=2)
    return chosen.pop() if chosen else Mode.ONLINE


def _start_lookup(console: Console, mode: Mode) -> Lookup:
    """Get ready to look books up; for dump mode, open the local copy (or stop)."""
    if mode is not Mode.DUMP:
        return Lookup(mode)
    copy = LocalCopy.open(local_copy_folder())
    if copy is None:
        console.print(
            "[red]There's no local copy of Open Library yet.[/red] Download it with "
            "`shelftidy dumps download` (see `shelftidy dumps --help`), or use "
            "--mode online or --mode offline.",
            soft_wrap=True,
        )
        raise typer.Exit(code=1)
    if copy.damaged:
        _say_local_copy_damaged(console, copy)
    elif copy.is_old():
        console.print(
            f"[dim]Your local copy of Open Library is from {copy.dump_month}: "
            "`shelftidy dumps update` gets the latest.[/dim]",
            soft_wrap=True,
        )
    return Lookup(mode, copy)


def _say_local_copy_damaged(console: Console, copy: LocalCopy) -> None:
    console.print(
        "[yellow]The local copy of Open Library can't be read[/yellow] "
        f"({escape(str(copy.path))}), so books weren't looked up in it. Rebuild it with "
        "`shelftidy dumps build`, or use --mode online or --mode offline.",
        soft_wrap=True,
    )


def _read_library(
    console: Console, root: Path, lookup: Lookup | None = None
) -> tuple[list[Book], list[scanner.Problem]]:
    """Find the books in ``root`` and work out their details, with progress shown.

    Books seen before, unchanged, are remembered (see bookcache.py) instead of being
    worked out again. The others are looked up on Open Library or in its local copy,
    depending on the mode (see metadata.add_online_details).
    """
    lookup = lookup or Lookup(Mode.ONLINE)
    with console.status("Looking for audiobooks..."):
        result = scanner.scan(root, album_of=read_album)
    remembered = BookCache()
    books: list[Book] = []
    fresh: list[int] = []  # which books had to be worked out this time
    searcher: Searcher | None = None
    already_damaged = lookup.local_copy is not None and lookup.local_copy.damaged
    with Progress(transient=True, console=console) as progress:
        for found in progress.track(result.books, description="Reading tags..."):
            details = remembered.get(found.files, root, lookup.label)
            if details is None:
                fresh.append(len(books))
                books.append(describe_book(found, root))
            else:
                books.append(Book(found, details))
        if lookup.mode is not Mode.OFFLINE and fresh:
            cache = None
            if lookup.local_copy is not None:
                searcher, source = lookup.local_copy, "Open Library (local copy)"
                doing = "Looking books up in the local copy of Open Library..."
            else:
                cache = Cache()
                searcher, source = OpenLibrary(cache), "Open Library"
                doing = "Looking books up on Open Library..."
            task = progress.add_task(doing, total=len(fresh))
            looked_up = add_online_details(
                [books[i] for i in fresh],
                searcher.find_work,
                lambda: progress.advance(task),
                source=source,
            )
            for i, book in zip(fresh, looked_up, strict=True):
                books[i] = book
            books = unify_series(books)
            if cache is not None:
                cache.save()
    # Remember the new ones, unless they couldn't be looked up.
    if not (searcher and searcher.unreachable):
        for i in fresh:
            remembered.put(books[i].found.files, root, lookup.label, books[i].details)
    remembered.save()

    if len(fresh) < len(books):
        known = len(books) - len(fresh)
        console.print(
            f"[dim]{count(known, 'book')} remembered from before (unchanged), "
            "so not read again.[/dim]"
        )
    if isinstance(searcher, LocalCopy):
        if searcher.damaged and not already_damaged:
            _say_local_copy_damaged(console, searcher)
    elif searcher and searcher.busy:
        console.print(
            "[yellow]Open Library is busy and asked Shelftidy to wait, so some books "
            "weren't looked up.[/yellow] Try again later, or use --mode offline."
        )
    elif searcher and searcher.unreachable:
        console.print(
            "[yellow]Couldn't reach Open Library, so some books weren't looked up.[/yellow] "
            "Check your internet connection, or use --mode offline."
        )
    return books, result.problems


def _remember_organised(books_done: list[BookPlan], destination: Path, lookup: str) -> None:
    """Remember each organised book in its new place, so the tidy library scans quickly."""
    remembered = BookCache()
    for book_plan in books_done:
        new_files = [_new_place(file, book_plan.moves) for file in book_plan.book.found.files]
        if all(new_files):
            remembered.put(new_files, destination, lookup, book_plan.book.details)
    remembered.save()


def _new_place(file: Path, moves: list[Move]) -> Path | None:
    """Where ``file`` went: moved itself, or inside a folder that was moved."""
    for move in moves:
        if move.source == file:
            return move.target
        if move.source in file.parents:
            return move.target / file.relative_to(move.source)
    return None


# --- the local copy of Open Library (--mode dump) ---

dumps_app = typer.Typer(
    help=(
        "Keep a local copy of Open Library on this computer, for --mode dump: "
        "download it, build it, check it, update it or remove it."
    ),
    no_args_is_help=True,
)
app.add_typer(dumps_app, name="dumps")

FolderOption = Annotated[
    Path | None,
    typer.Option(
        "--folder",
        help="Where to keep the local copy and the downloads (remembered for next time). "
        "Pick a drive with plenty of space. [default: the folder used last time]",
        show_default=False,
        file_okay=False,
    ),
]
YesOption = Annotated[
    bool, typer.Option("--yes", "-y", help="Don't ask before downloading or deleting.")
]
KeepDumpsOption = Annotated[
    bool | None,
    typer.Option(
        "--keep-dumps/--delete-dumps",
        help="Keep the downloaded dumps after building, or delete them to free the space. "
        "[default: ask]",
        show_default=False,
    ),
]
MinEditionsOption = Annotated[
    int | None,
    typer.Option(
        "--min-editions",
        min=0,
        help="Keep works with at least this many editions. [default: 2]",
        show_default=False,
    ),
]
KeepEnglishOption = Annotated[
    bool | None,
    typer.Option(
        "--keep-english/--no-keep-english",
        help="Also keep works with any English edition, however few editions. [default: keep]",
        show_default=False,
    ),
]
MemoryLimitOption = Annotated[
    str | None,
    typer.Option(
        "--memory-limit",
        help="Most memory building may use, e.g. 8GB. [default: about half this computer's]",
        show_default=False,
    ),
]
SampleOption = Annotated[
    int | None,
    typer.Option(
        "--sample",
        min=1,
        hidden=True,
        help="Use only the first N records of each dump (to try the whole thing quickly).",
    ),
]


@dataclass
class BuildOptions:
    min_editions: int | None = None
    keep_english: bool | None = None
    memory_limit: str | None = None
    sample: int | None = None

    def filled_from(self, copy: LocalCopy | None) -> "BuildOptions":
        """Options not given are taken from the existing copy, else the defaults.

        A sample keeps every work in it: its first records of works and editions
        rarely belong together, so "2 or more editions" would leave almost nothing.
        """
        info = copy.info if copy is not None and not copy.info.get("sample") else {}
        min_editions = self.min_editions
        if min_editions is None:
            stored = info.get("min_editions", "")
            if stored.isdigit():
                min_editions = int(stored)
            else:
                min_editions = 0 if self.sample else 2
        keep_english = self.keep_english
        if keep_english is None:
            keep_english = info.get("keep_english", "yes") != "no"
        return BuildOptions(min_editions, keep_english, self.memory_limit, self.sample)


@dumps_app.command("download")
def dumps_download(
    folder: FolderOption = None,
    yes: YesOption = False,
    keep_dumps: KeepDumpsOption = None,
    min_editions: MinEditionsOption = None,
    keep_english: KeepEnglishOption = None,
    memory_limit: MemoryLimitOption = None,
    sample: SampleOption = None,
) -> None:
    """Download Open Library's latest data dumps (about 18 GB) and build the local copy.

    It says how much it will download and how much space it needs, and asks
    first. If the download stops (Ctrl+C, or the connection drops), run the same
    command again to continue where it stopped.
    """
    console = Console()
    place = _local_copy_place(console, folder)
    dumps = _latest_dumps(console)
    options = BuildOptions(min_editions, keep_english, memory_limit, sample)
    _download_and_build(console, place, dumps, options, yes, keep_dumps)


@dumps_app.command("build")
def dumps_build(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Dump files, or folders with them in, named like "
            "ol_dump_works_2026-11-30.txt.gz. [default: the local copy's folder]",
            show_default=False,
            exists=True,
        ),
    ] = None,
    folder: FolderOption = None,
    min_editions: MinEditionsOption = None,
    keep_english: KeepEnglishOption = None,
    memory_limit: MemoryLimitOption = None,
    sample: SampleOption = None,
) -> None:
    """Build the local copy from dumps you already have (for example from a torrent).

    It needs the works, editions and authors dumps of one month; the small
    "other" dump adds series and genre names.
    """
    console = Console()
    place = _local_copy_place(console, folder)
    try:
        files = ol_dumps.find_dumps(paths or [place])
    except ol_dumps.DumpError as error:
        console.print(f"[red]{escape(str(error))}[/red]")
        raise typer.Exit(code=1) from None
    options = BuildOptions(min_editions, keep_english, memory_limit, sample)
    needed = sum(file.stat().st_size for file in files.values()) + ol_dumps.OUTPUT_ROOM
    _check_space(console, place, needed if not sample else 0)
    _build_local_copy(console, place, files, options)


@dumps_app.command("status")
def dumps_status() -> None:
    """Show the local copy: where it is, how big, which month, and if a newer one is out."""
    console = Console()
    place = local_copy_folder()
    console.print(f"Folder: {escape(str(place))}", highlight=False, soft_wrap=True)
    copy = LocalCopy.open(place)
    if copy is None:
        console.print("There's no local copy yet. Make one with `shelftidy dumps download`.")
    elif copy.damaged:
        _say_local_copy_damaged(console, copy)
    else:
        rows = copy.info.get("rows", "")
        console.print(
            f"Local copy: {human_size(copy.path.stat().st_size)}, "
            f"{f'{int(rows):,} works, ' if rows.isdigit() else ''}"
            f"from the dumps of {copy.dump_month}, built {_local_time(copy.built)}",
            highlight=False,
        )
        least = copy.info.get("min_editions", "?")
        if least == "0":
            kept = "every work"
        else:
            kept = f"works with {least}+ editions"
            if copy.info.get("keep_english") != "no":
                kept += ", or any English edition"
        console.print(f"Kept: {kept}", highlight=False)
        if copy.info.get("sample"):
            console.print(
                f"[yellow]This is a small sample[/yellow] (the first "
                f"{int(copy.info['sample']):,} records of each dump), for trying things out.",
                highlight=False,
            )
    leftovers = ol_dumps.dump_files_in(place)
    if leftovers:
        size = sum(file.stat().st_size for file in leftovers)
        console.print(
            f"Downloaded dumps: {count(len(leftovers), 'file')}, {human_size(size)} "
            "(`shelftidy dumps remove` deletes everything)",
            highlight=False,
        )
    try:
        latest = ol_dumps.latest_dumps(kinds=["works"])[0].month
    except ol_dumps.DumpError:
        console.print("[dim]Couldn't check Open Library for newer dumps.[/dim]")
        return
    if copy is not None and not copy.damaged and copy.dump_month >= latest:
        console.print(f"It's up to date: the latest dumps are from {latest}.")
    elif copy is not None:
        console.print(
            f"Newer dumps are out ({latest}): `shelftidy dumps update` gets them.",
            highlight=False,
        )
    else:
        console.print(f"The latest dumps are from {latest}.", highlight=False)


@dumps_app.command("update")
def dumps_update(
    yes: YesOption = False,
    keep_dumps: KeepDumpsOption = None,
    min_editions: MinEditionsOption = None,
    keep_english: KeepEnglishOption = None,
    memory_limit: MemoryLimitOption = None,
) -> None:
    """Download and build the newest dumps, if they're newer than the local copy.

    Open Library publishes new dumps about once a month. The current copy keeps
    working until the new one is complete. It keeps the same choice of works as
    before, unless you give new options.
    """
    console = Console()
    place = local_copy_folder()
    copy = LocalCopy.open(place)
    dumps = _latest_dumps(console)
    month = dumps[0].month
    if copy is not None and not copy.damaged and copy.dump_month >= month:
        console.print(f"The local copy is up to date (dumps of {copy.dump_month}).")
        return
    if copy is None:
        console.print("There's no local copy yet, so this downloads one.")
    options = BuildOptions(min_editions, keep_english, memory_limit).filled_from(copy)
    if copy is not None:
        copy.close()
    _download_and_build(console, place, dumps, options, yes, keep_dumps)


@dumps_app.command("remove")
def dumps_remove(yes: YesOption = False) -> None:
    """Delete the local copy and any downloaded dumps, to free the space.

    Only files Shelftidy made are deleted. --mode dump won't work until you
    download it again.
    """
    console = Console()
    place = local_copy_folder()
    files = _local_copy_files(place)
    if not files:
        console.print(
            f"There's nothing to remove in {escape(str(place))}.", highlight=False, soft_wrap=True
        )
        set_local_copy_folder(None)
        return
    size = sum(_size_of(file) for file in files)
    console.print(f"In {escape(str(place))}:", highlight=False, soft_wrap=True)
    for file in files:
        console.print(f"  {escape(file.name)}  ({human_size(_size_of(file))})", highlight=False)
    if not yes and not typer.confirm(
        f"Delete {count(len(files), 'item')} ({human_size(size)})?", default=False
    ):
        console.print("Nothing was deleted.")
        return
    for file in files:
        if file.is_dir():
            shutil.rmtree(file, ignore_errors=True)
        else:
            file.unlink(missing_ok=True)
    try:
        place.rmdir()  # only if it's now empty
    except OSError:
        pass
    set_local_copy_folder(None)
    console.print(f"Deleted {human_size(size)}.")


def _local_time(moment: str) -> str:
    """ "2026-12-05T10:29:06+00:00" -> "2026-12-05 at 11:29" (in this computer's time)."""
    try:
        return datetime.fromisoformat(moment).astimezone().strftime("%Y-%m-%d at %H:%M")
    except ValueError:
        return moment


def _local_copy_place(console: Console, folder: Path | None) -> Path:
    """The folder for the local copy: --folder (and remember it), or the one remembered."""
    if folder is None:
        return local_copy_folder()
    folder = folder.expanduser().absolute()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        console.print(f"[red]Can't use {escape(str(folder))}:[/red] {escape(str(error))}")
        raise typer.Exit(code=1) from None
    set_local_copy_folder(folder)
    return folder


def _local_copy_files(place: Path) -> list[Path]:
    """What `dumps remove` deletes: only things Shelftidy makes in that folder."""
    named = [
        place / DB_NAME,
        place / (DB_NAME + ol_dumps.BUILDING_SUFFIX),
        place / ol_dumps.TEMP_FOLDER,
    ]
    return [path for path in named if path.exists()] + ol_dumps.dump_files_in(place)


def _size_of(path: Path) -> int:
    if path.is_dir():
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return path.stat().st_size


def _latest_dumps(console: Console) -> list[ol_dumps.Dump]:
    with console.status("Asking Open Library for its latest dumps..."):
        try:
            return ol_dumps.latest_dumps()
        except ol_dumps.DumpError as error:
            console.print(f"[red]{escape(str(error))}[/red]")
            raise typer.Exit(code=1) from None


def _download_and_build(
    console: Console,
    place: Path,
    dumps: list[ol_dumps.Dump],
    options: BuildOptions,
    yes: bool,
    keep_dumps: bool | None,
) -> None:
    """Warn, check the space, ask, download (resumably), build, then tidy up the dumps."""
    if options.sample:
        with console.status(f"Downloading the first {options.sample:,} records of each dump..."):
            try:
                paths = [ol_dumps.download_sample(d, place, options.sample) for d in dumps]
            except OSError as error:
                console.print(f"[red]The download failed:[/red] {escape(str(error))}")
                raise typer.Exit(code=1) from None
    else:
        _warn_before_download(console, place, dumps)
        if not yes and not typer.confirm("Download them and build the local copy?", default=False):
            console.print("Nothing was downloaded.")
            return
        paths = [_download_one(console, place, dump) for dump in dumps]
    files = ol_dumps.find_dumps(paths)
    _build_local_copy(console, place, files, options.filled_from(None))
    _tidy_dumps(console, paths, yes, keep_dumps)


def _warn_before_download(console: Console, place: Path, dumps: list[ol_dumps.Dump]) -> None:
    """Sizes, space and rough times, before anything is downloaded; stops if it won't fit."""
    total = sum(dump.size for dump in dumps)
    to_download, building = ol_dumps.space_needed(dumps, place)
    console.print(f"Open Library's dumps of {dumps[0].month}:", highlight=False)
    for dump in dumps:
        about = "" if dump.size_known else "about "
        console.print(f"  {dump.kind:<9} {about}{human_size(dump.size)}", highlight=False)
    console.print(f"  {'total':<9} {human_size(total)}", highlight=False)
    console.print(
        f"Still to download: {human_size(to_download)} "
        f"(about {_hours(to_download, 100)} at 100 Mbit/s, "
        f"{_hours(to_download, 20)} at 20 Mbit/s).\n"
        f"Space needed while building: up to {human_size(to_download + building)} in "
        f"{escape(str(place))}.\n"
        "Building takes roughly 30 minutes to 2 hours, depending on the computer. "
        "Afterwards the dumps can be deleted, leaving the local copy (a few GB).",
        highlight=False,
        soft_wrap=True,
    )
    _check_space(console, place, to_download + building)


def _hours(size: int, megabits: int) -> str:
    minutes = round(size * 8 / (megabits * 1_000_000) / 60)
    if minutes < 90:
        return f"{max(minutes, 1)} minutes"
    return f"{minutes / 60:.1f} hours"


def _check_space(console: Console, place: Path, needed: int) -> None:
    free = free_space(place)
    if free is not None and free < needed:
        console.print(
            f"[red]Not enough space:[/red] this needs up to {human_size(needed)}, but only "
            f"{human_size(free)} is free on that drive. Free some space, or choose another "
            "drive with --folder (for example --folder D:\\OpenLibrary).",
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(code=1)


def _download_one(console: Console, place: Path, dump: ol_dumps.Dump) -> Path:
    """Download one dump with a progress bar; on Ctrl+C or a dropped connection, say how
    to continue."""
    with Progress(
        *Progress.get_default_columns(),
        DownloadColumn(),
        TransferSpeedColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task(f"Downloading {dump.kind}...", total=dump.size)
        try:
            path = ol_dumps.download(dump, place, on_bytes=lambda n: progress.advance(task, n))
        except KeyboardInterrupt:
            progress.stop()
            console.print(
                "Stopped. Run the same command again to continue the download where it stopped."
            )
            raise typer.Exit(code=130) from None
        except (OSError, ol_dumps.DumpError) as error:
            progress.stop()
            console.print(
                f"[red]The download of {dump.kind} stopped:[/red] {escape(str(error))}. "
                "Run the same command again to continue where it stopped.",
                soft_wrap=True,
            )
            raise typer.Exit(code=1) from None
    console.print(f"Downloaded {dump.name} ({human_size(dump.size)})", highlight=False)
    return path


def _build_local_copy(
    console: Console, place: Path, files: dict[str, Path], options: BuildOptions
) -> None:
    options = options.filled_from(None)
    if "other" not in files:
        console.print(
            '[yellow]There\'s no "other" dump,[/yellow] so series and genre names from '
            "Open Library won't be included."
        )
    limit = options.memory_limit or ol_dumps.default_memory_limit()
    console.print(
        f"[dim]Building with up to {limit} of memory and "
        f"{count(ol_dumps.threads_for(limit), 'thread')}.[/dim]",
        highlight=False,
    )
    stages = _Stages(console)
    with console.status("Building the local copy...") as status:

        def on_stage(text: str) -> None:
            stages.next(text)
            status.update(text + "...")

        def on_rows(done: int, total: int) -> None:
            status.update(f"Writing the local copy: {done:,} of {total:,} works...")

        try:
            result = ol_dumps.build(
                files,
                place,
                min_editions=options.min_editions or 0,
                keep_english=bool(options.keep_english),
                memory_limit=limit,
                sample=options.sample,
                on_stage=on_stage,
                on_rows=on_rows,
            )
        except KeyboardInterrupt:
            status.stop()
            console.print("Stopped. The local copy wasn't changed.")
            raise typer.Exit(code=130) from None
        except Exception as error:  # DuckDB, SQLite or the disk: say so plainly
            status.stop()
            during = (
                f" while {stages.current[0].lower()}{stages.current[1:]}" if stages.current else ""
            )
            console.print(
                f"[red]Building the local copy failed{during}:[/red] {escape(str(error))}\n"
                "The old local copy (if there was one) wasn't changed.",
                soft_wrap=True,
            )
            if "out of memory" in str(error).casefold():
                console.print(
                    "It ran out of memory. Close other programs and try again, or give "
                    "a lower limit, such as --memory-limit 4GB: it then uses the disk "
                    "more (and takes longer).",
                    soft_wrap=True,
                )
            raise typer.Exit(code=1) from None
        stages.next(None)
    console.print(
        f"[green]Built the local copy:[/green] {result.rows:,} works, "
        f"{human_size(result.size)}, from the dumps of {result.month}.\n"
        f"It's in {escape(str(result.path))}. Use it with --mode dump.",
        highlight=False,
        soft_wrap=True,
    )


class _Stages:
    """Prints each finished stage of a build with how long it took."""

    def __init__(self, console: Console) -> None:
        self.console = console
        self.current: str | None = None
        self.started = time.monotonic()

    def next(self, text: str | None) -> None:
        now = time.monotonic()
        if self.current:
            self.console.print(
                f"[dim]{escape(self.current)}: {_duration(now - self.started)}[/dim]",
                highlight=False,
            )
        self.current, self.started = text, now


def _duration(seconds: float) -> str:
    """5 -> "5 seconds", 150 -> "2.5 minutes", 5400 -> "1.5 hours"."""
    if seconds < 90:
        return f"{seconds:.0f} seconds"
    if seconds < 5400:
        return f"{seconds / 60:.1f} minutes"
    return f"{seconds / 3600:.1f} hours"


def _tidy_dumps(console: Console, paths: list[Path], yes: bool, keep: bool | None) -> None:
    """Keep or delete the downloaded dumps (and older months' ones) after building."""
    place = paths[0].parent
    dumps = ol_dumps.dump_files_in(place)
    if not dumps:
        return
    size = sum(file.stat().st_size for file in dumps)
    if keep is None:
        if yes:  # --yes never deletes anything it wasn't told to
            keep = True
        else:
            keep = not typer.confirm(
                f"Delete the downloaded dumps ({human_size(size)})? The local copy doesn't "
                "need them.",
                default=True,
            )
    if keep:
        console.print(
            f"Kept the dumps ({human_size(size)}). `shelftidy dumps remove` deletes everything.",
            highlight=False,
        )
        return
    for file in dumps:
        file.unlink(missing_ok=True)
    console.print(f"Deleted the dumps, freeing {human_size(size)}.")
