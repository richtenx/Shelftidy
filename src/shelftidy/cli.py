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
from rich.progress import Progress

from shelftidy import __version__, scanner
from shelftidy.display import print_scan_report
from shelftidy.metadata import describe_book
from shelftidy.presets import DEFAULT_PRESET, EXAMPLE_BOOKS, PRESETS
from shelftidy.tags import read_album
from shelftidy.template import TemplateError, render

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


@app.command()
def scan(
    folder: Annotated[
        Path,
        typer.Argument(help="The folder that contains your audiobooks.", show_default=False),
    ],
) -> None:
    """Show which books Shelftidy finds and what it works out about each one.

    This only reads your files; it never changes anything.
    """
    console = Console()
    root = folder.expanduser().resolve()
    if not root.is_dir():
        console.print(f"[red]Not a folder:[/red] {escape(str(root))}")
        raise typer.Exit(code=2)

    with console.status("Looking for audiobooks..."):
        result = scanner.scan(root, album_of=read_album)
    books = []
    with Progress(transient=True, console=console) as progress:
        for found in progress.track(result.books, description="Reading tags..."):
            books.append(describe_book(found, root))

    print_scan_report(console, root, books, result.problems)
