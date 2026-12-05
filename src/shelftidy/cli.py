"""The command-line interface: what happens when you type `shelftidy ...`.

Typer turns ordinary Python functions into commands. Each later milestone adds a
command here (scan, preview, organise, undo, ...), but the real work always lives in
other modules, so this file stays thin.
"""

from typing import Annotated

import typer

from shelftidy import __version__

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
