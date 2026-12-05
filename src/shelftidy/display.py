"""Printing results on screen. Nothing here changes any files.

All text that comes from your library (names, tags) goes through ``escape()``,
because Rich would otherwise read square brackets like "[MP3]" as colour codes.
"""

import shutil
from collections import Counter
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from shelftidy.executor import RunResult
from shelftidy.metadata import Book
from shelftidy.planner import BookPlan, Plan
from shelftidy.runlog import RunInfo
from shelftidy.scanner import Problem
from shelftidy.undo import UndoPlan, UndoResult

# The details shown for each book, in order, with their labels.
_LABELS = {
    "title": "title",
    "author": "author",
    "series": "series",
    "series_number": "number",
    "narrator": "narrator",
    "genre": "genre",
    "year": "year",
}
_ALWAYS_SHOWN = {"title", "author"}  # shown as "unknown" when missing
_SOURCE_STYLE = {
    "tags": "green",
    "folder name": "yellow",
    "file name": "yellow",
    "parent folder": "magenta",
    "Open Library": "cyan",
    "Open Library (local copy)": "cyan",
}


def print_scan_report(
    console: Console, root: Path, books: list[Book], problems: list[Problem]
) -> None:
    """Show every book found, what we worked out about it, and any problems."""
    for book in books:
        _print_book(console, root, book)

    if problems:
        console.rule("[bold red]Problems (these will be left alone)")
        for problem in problems:
            console.print(f"[red]![/red] [bold]{escape(_relative(problem.path, root))}[/bold]")
            console.print(f"  {escape(problem.reason)}")
        console.print()

    _print_summary(console, books, problems)


def _print_book(console: Console, root: Path, book: Book) -> None:
    console.print(book_heading(book, root), soft_wrap=True)

    for name, label in _LABELS.items():
        detail = book.details.get(name)
        if detail:
            style = _SOURCE_STYLE.get(detail.source, "white")
            console.print(
                f"  {label:<9}{escape(detail.value)}  [{style}](from {detail.source})[/{style}]",
                highlight=False,
                soft_wrap=True,
            )
        elif name in _ALWAYS_SHOWN:
            console.print(f"  {label:<9}[red]unknown[/red]", highlight=False)
    console.print()


def book_heading(book: Book, root: Path) -> str:
    """Where a book is, e.g. "Dune (3 files)" or "track01.mp3 and 1 more file"."""
    files = book.found.files
    if book.found.kind == "folder":
        count = f"{len(files)} file{'s' if len(files) != 1 else ''}"
        return f"[bold]{escape(_relative(book.found.path, root))}[/bold] [dim]({count})[/dim]"
    heading = f"[bold]{escape(_relative(files[0], root))}[/bold]"
    others = len(files) - 1
    if others:
        heading += f" [dim]and {others} more file{'s' if others != 1 else ''}[/dim]"
    return heading


def _print_summary(console: Console, books: list[Book], problems: list[Problem]) -> None:
    console.rule("[bold]Summary")
    book_word = "book" if len(books) == 1 else "books"
    problem_word = "problem" if len(problems) == 1 else "problems"
    console.print(
        f"Found [bold]{len(books)}[/bold] {book_word} and {len(problems)} {problem_word}."
    )
    if not books:
        return

    sources = Counter(d.source for book in books for d in book.details.values())
    shown = ", ".join(f"{source} {count}" for source, count in sources.most_common())
    console.print(f"Details came from: {shown}.")

    for name in ("author", "title"):
        missing = sum(1 for book in books if name not in book.details)
        if missing:
            console.print(
                f"[yellow]{missing} {'book has' if missing == 1 else 'books have'} "
                f'no {name}[/yellow] (would be filed under "Unknown {name.title()}").'
            )
    console.print("[dim]Nothing was changed: scanning only reads your files.[/dim]")


def _relative(path: Path, root: Path) -> str:
    try:
        text = path.relative_to(root).as_posix()
    except ValueError:
        return str(path)
    return text if text != "." else "(the scanned folder itself)"


# --- the preview ---


def print_plan(console: Console, plan: Plan, source: Path, problems: list[Problem]) -> None:
    """Show where every book would go, what's skipped and why, and a summary."""
    console.print(f"[bold]From:[/bold]   {escape(str(source))}", highlight=False, soft_wrap=True)
    console.print(f"[bold]To:[/bold]     {escape(str(plan.destination))}", highlight=False)
    console.print(f"[bold]Layout:[/bold] {escape(plan.template)}", highlight=False, soft_wrap=True)
    console.print()

    ready = plan.with_status("ready")
    if ready:
        table = Table(title=f"Ready ({len(ready)})", title_justify="left", title_style="bold green")
        table.add_column("#", justify="right", style="dim")
        table.add_column("From", overflow="fold")
        table.add_column("To", overflow="fold", style="green")
        table.add_column("Files", justify="right")
        table.add_column("Size", justify="right")
        for number, book_plan in enumerate(ready, start=1):
            files = moved_files(book_plan)
            table.add_row(
                str(number),
                book_heading(book_plan.book, source),
                escape(_relative(book_plan.target, plan.destination)),
                str(len(files)),
                human_size(_total_size(files)),
            )
        console.print(table)
        console.print()

    conflicts = plan.with_status("conflict")
    if conflicts:
        table = Table(
            title=f"Conflicts: these will be skipped ({len(conflicts)})",
            title_justify="left",
            title_style="bold red",
        )
        table.add_column("From", overflow="fold")
        table.add_column("Would go to", overflow="fold")
        table.add_column("Why", overflow="fold", style="red")
        for book_plan in conflicts:
            table.add_row(
                book_heading(book_plan.book, source),
                escape(_relative(book_plan.target, plan.destination)),
                escape(book_plan.reason),
            )
        console.print(table)
        console.print()

    if problems:
        console.rule("[bold red]Problems found while scanning (these will be left alone)")
        for problem in problems:
            console.print(f"[red]![/red] [bold]{escape(_relative(problem.path, source))}[/bold]")
            console.print(f"  {escape(problem.reason)}")
        console.print()

    _print_plan_summary(console, plan, problems)


def _print_plan_summary(console: Console, plan: Plan, problems: list[Problem]) -> None:
    console.rule("[bold]Summary")
    ready = plan.with_status("ready")
    files = [f for book_plan in ready for f in moved_files(book_plan)]
    size = _total_size(files)
    console.print(
        f"[green]{count(len(ready), 'book')} ready[/green] "
        f"({count(len(files), 'file')}, {human_size(size)})"
    )
    in_place = len(plan.with_status("in place"))
    if in_place:
        console.print(f"{count(in_place, 'book')} already in the right place")
    conflicts = len(plan.with_status("conflict"))
    if conflicts:
        console.print(f"[red]{count(conflicts, 'book')} skipped because of a conflict[/red]")
    if problems:
        console.print(f"[red]{count(len(problems), 'problem')} found while scanning[/red]")

    free = free_space(plan.destination)
    if ready and free is not None and free < size:
        console.print(
            f"[yellow]Copying needs {human_size(size)}, but only {human_size(free)} is free "
            "there.[/yellow] (Moving within the same drive needs no extra space.)"
        )
    console.print("[dim]Nothing was changed: this is only a preview.[/dim]")


def moved_files(book_plan: BookPlan) -> list[Path]:
    """Every file the plan would copy or move for this book."""
    files = []
    for move in book_plan.moves:
        if move.source.is_dir():
            files.extend(f for f in move.source.rglob("*") if f.is_file())
        else:
            files.append(move.source)
    return files


def free_space(folder: Path) -> int | None:
    """Free bytes on the drive ``folder`` is (or would be) on; None if unknown."""
    for candidate in [folder, *folder.parents]:
        if candidate.exists():
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                return None
    return None


def human_size(size: int) -> str:
    """1536 -> "1.5 KB", 0 -> "0 bytes"."""
    if size < 1024:
        return f"{size} byte{'s' if size != 1 else ''}"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024
        if value < 1000 or unit == "TB":  # "1021.2 MB" reads better as "1.0 GB"
            return f"{value:.1f} {unit}"
    raise AssertionError("unreachable")


def _total_size(files: list[Path]) -> int:
    total = 0
    for file in files:
        try:
            total += file.stat().st_size
        except OSError:
            pass
    return total


def count(number: int, word: str, plural: str | None = None) -> str:
    """count(1, "book") -> "1 book", count(2, "copy", "copies") -> "2 copies"."""
    return f"{number} {word if number == 1 else (plural or word + 's')}"


# --- after organising ---


def print_run_result(console: Console, result: RunResult, moved: bool = False) -> None:
    """What was copied or moved, what went wrong, and where the undo log is."""
    console.rule("[bold]Done")
    done = len(result.books_done)
    console.print(
        f"[green]{'Moved' if moved else 'Copied'} {count(done, 'book')}[/green] "
        f"({count(result.files, 'file')}, {human_size(result.bytes)})."
    )
    if result.errors:
        what = "moved" if moved else "copied"
        console.print(f"[red]{count(len(result.errors), 'book')} could not be {what}:[/red]")
        for error in result.errors:
            title = error.book.book.get("title") or error.book.target.name
            console.print(f"  [red]![/red] {escape(title)}: {escape(error.message)}")
    if result.stopped_early:
        console.print(f"[red]Stopped early:[/red] {escape(result.stopped_early)}")
    if not moved:
        console.print("Your original files were not changed.")
    console.print(
        f"Run [bold]{escape(result.run_id)}[/bold] was logged in {escape(str(result.log_path))}",
        highlight=False,
        soft_wrap=True,
    )


# --- history and undo ---


def print_history(console: Console, runs: list[RunInfo]) -> None:
    table = Table(title="Runs in this library", title_justify="left", title_style="bold")
    table.add_column("Run")
    table.add_column("When")
    table.add_column("What")
    table.add_column("Files", justify="right")
    table.add_column("Status")
    table.add_column("From", overflow="fold")
    for run in runs:
        style = {"finished": "green", "undone": "dim"}.get(run.status, "yellow")
        table.add_row(
            escape(run.run_id),
            escape(run.started.replace("T", " ")[:16]),
            escape(run.mode),
            str(run.files),
            f"[{style}]{escape(run.status)}[/{style}]",
            escape(run.source),
        )
    console.print(table)
    console.print("[dim]Undo one with: shelftidy undo LIBRARY RUN[/dim]")


def print_undo_plan(console: Console, plan: UndoPlan) -> None:
    run = plan.run
    console.print(
        f"[bold]Run {escape(run.run_id)}[/bold] ({escape(run.started.replace('T', ' ')[:16])}): "
        f"{count(run.files, 'file')} {'moved' if run.mode == 'move' else 'copied'} "
        f"from {escape(run.source)}",
        highlight=False,
        soft_wrap=True,
    )
    if run.undo == "interrupted":
        console.print("[yellow]An earlier undo of this run was interrupted; carrying on.[/yellow]")
    if plan.to_return:
        size = sum(item.size for item in plan.to_return)
        console.print(
            f"{count(len(plan.to_return), 'file')} ({human_size(size)}) would be put back "
            "where they were"
        )
    if plan.to_trash or run.mode == "copy":
        size = sum(item.size for item in plan.to_trash)
        console.print(
            f"{count(len(plan.to_trash), 'copy', 'copies')} ({human_size(size)}) would be "
            f"moved to {escape(str(plan.trash_folder))}",
            highlight=False,
            soft_wrap=True,
        )
    if plan.already_done:
        console.print(f"{count(plan.already_done, 'file')} already undone")
    if plan.skipped:
        console.print(f"[yellow]{count(len(plan.skipped), 'file')} will be left alone:[/yellow]")
        _print_skipped(console, plan.skipped, plan.destination)
    if run.mode == "copy":
        console.print("[dim]Your original files are not touched.[/dim]")
    console.print("[dim]Nothing has changed yet.[/dim]")


def print_undo_result(console: Console, plan: UndoPlan, result: UndoResult) -> None:
    console.rule("[bold]Undone")
    if plan.to_return:
        console.print(f"[green]Put {count(result.returned, 'file')} back where they were.[/green]")
    if plan.to_trash or plan.run.mode == "copy":
        console.print(
            f"[green]Moved {count(result.trashed, 'copy', 'copies')} to the trash folder.[/green]"
        )
    console.print(f"Removed {count(result.folders_removed, 'empty folder')}.")
    if len(result.skipped) > len(plan.skipped):  # some failed while undoing
        console.print("[yellow]Some files could not be moved:[/yellow]")
        _print_skipped(console, result.skipped[len(plan.skipped) :], plan.destination)
    if result.trashed:
        console.print(
            f"When you're sure, you can empty {escape(str(plan.trash_folder))} yourself.",
            highlight=False,
            soft_wrap=True,
        )


def _print_skipped(console: Console, skipped, destination: Path) -> None:
    for skip in skipped[:20]:
        console.print(
            f"  [yellow]![/yellow] {escape(_relative(skip.path, destination))}: "
            f"{escape(skip.reason)}",
            highlight=False,
            soft_wrap=True,
        )
    if len(skipped) > 20:
        console.print(f"  ...and {len(skipped) - 20} more")
