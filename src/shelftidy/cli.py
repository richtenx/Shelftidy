"""The command-line interface: what happens when you type `shelftidy ...`.

Typer turns ordinary Python functions into commands. Each later milestone adds a
command here (scan, preview, organise, undo, ...), but the real work always lives in
other modules, so this file stays thin.
"""

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.progress import DownloadColumn, Progress

from shelftidy import __version__, scanner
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
from shelftidy.metadata import Book, add_online_details, describe_book, unify_series
from shelftidy.openlibrary import Cache, OpenLibrary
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


OnlineOption = Annotated[
    bool,
    typer.Option(
        "--online/--offline",
        help="Look books up on Open Library (openlibrary.org) to fill in missing authors, "
        "series and genres; only each book's title and author are sent. --offline keeps "
        "everything on this computer.",
    ),
]


@app.command()
def scan(
    folder: Annotated[
        Path,
        typer.Argument(help="The folder that contains your audiobooks.", show_default=False),
    ],
    online: OnlineOption = True,
) -> None:
    """Show which books Shelftidy finds and what it works out about each one.

    This only reads your files; it never changes anything.
    """
    console = Console()
    root = _existing_folder(console, folder)
    books, problems = _read_library(console, root, online)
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
    online: OnlineOption = True,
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
    root, plan, problems = _make_plan(console, source, destination, preset, template, online)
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
    online: OnlineOption = True,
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
    root, plan, problems = _make_plan(console, source, destination, preset, template, online)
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
    _remember_organised(result.books_done, plan.destination, online)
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
    online: bool = True,
) -> tuple[Path, Plan, list[scanner.Problem]]:
    """Check the options, read the library and plan: shared by preview and organise."""
    layout = _choose_template(console, preset, template)
    root = _existing_folder(console, source)
    target = destination.expanduser().resolve()
    if target.exists() and not target.is_dir():
        console.print(f"[red]Not a folder:[/red] {escape(str(target))}")
        raise typer.Exit(code=2)
    books, problems = _read_library(console, root, online)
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


def _read_library(
    console: Console, root: Path, online: bool = True
) -> tuple[list[Book], list[scanner.Problem]]:
    """Find the books in ``root`` and work out their details, with progress shown.

    Books seen before, unchanged, are remembered (see bookcache.py) instead of being
    worked out again. With ``online``, the others are looked up on Open Library too
    (see metadata.add_online_details).
    """
    with console.status("Looking for audiobooks..."):
        result = scanner.scan(root, album_of=read_album)
    remembered = BookCache()
    books: list[Book] = []
    fresh: list[int] = []  # which books had to be worked out this time
    library = None
    with Progress(transient=True, console=console) as progress:
        for found in progress.track(result.books, description="Reading tags..."):
            details = remembered.get(found.files, root, online)
            if details is None:
                fresh.append(len(books))
                books.append(describe_book(found, root))
            else:
                books.append(Book(found, details))
        if online and fresh:
            cache = Cache()
            library = OpenLibrary(cache)
            task = progress.add_task("Looking books up on Open Library...", total=len(fresh))
            looked_up = add_online_details(
                [books[i] for i in fresh], library.find_work, lambda: progress.advance(task)
            )
            for i, book in zip(fresh, looked_up, strict=True):
                books[i] = book
            books = unify_series(books)
            cache.save()
    # Remember the new ones, unless Open Library couldn't be asked about them.
    if not (library and library.unreachable):
        for i in fresh:
            remembered.put(books[i].found.files, root, online, books[i].details)
    remembered.save()

    if len(fresh) < len(books):
        known = len(books) - len(fresh)
        console.print(
            f"[dim]{count(known, 'book')} remembered from before (unchanged), "
            "so not read again.[/dim]"
        )
    if library and library.busy:
        console.print(
            "[yellow]Open Library is busy and asked Shelftidy to wait, so some books "
            "weren't looked up.[/yellow] Try again later, or use --offline."
        )
    elif library and library.unreachable:
        console.print(
            "[yellow]Couldn't reach Open Library, so some books weren't looked up.[/yellow] "
            "Check your internet connection, or use --offline."
        )
    return books, result.problems


def _remember_organised(books_done: list[BookPlan], destination: Path, online: bool) -> None:
    """Remember each organised book in its new place, so the tidy library scans quickly."""
    remembered = BookCache()
    for book_plan in books_done:
        new_files = [_new_place(file, book_plan.moves) for file in book_plan.book.found.files]
        if all(new_files):
            remembered.put(new_files, destination, online, book_plan.book.details)
    remembered.save()


def _new_place(file: Path, moves: list[Move]) -> Path | None:
    """Where ``file`` went: moved itself, or inside a folder that was moved."""
    for move in moves:
        if move.source == file:
            return move.target
        if move.source in file.parents:
            return move.target / file.relative_to(move.source)
    return None
