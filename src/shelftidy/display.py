"""Printing results on screen. Nothing here changes any files.

All text that comes from your library (names, tags) goes through ``escape()``,
because Rich would otherwise read square brackets like "[MP3]" as colour codes.
"""

from collections import Counter
from pathlib import Path

from rich.console import Console
from rich.markup import escape

from shelftidy.metadata import Book
from shelftidy.scanner import Problem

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
