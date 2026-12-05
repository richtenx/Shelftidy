"""Command-line interface for shelftidy."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from . import __version__, core


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="shelftidy",
        description="Tidy an audiobook folder into an Audiobookshelf-friendly layout. "
        "Runs as a dry run unless you pass --apply.",
    )
    p.add_argument("path", nargs="?", help="audiobook library folder to scan")
    p.add_argument("--dest", help="put tidied books here instead of rearranging in place")
    p.add_argument("--apply", action="store_true", help="actually move folders (default: preview only)")
    p.add_argument("--undo", metavar="FILE", help="reverse the moves recorded in an undo log")
    p.add_argument("--version", action="version", version=f"shelftidy {__version__}")
    return p


def _show(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.undo:
        n = core.undo(Path(args.undo))
        print(f"Restored {n} folder(s).")
        return 0

    if not args.path:
        print("error: give a library folder to scan (or --undo FILE)", file=sys.stderr)
        return 2
    root = Path(args.path).expanduser().resolve()
    if not root.is_dir():
        print(f"error: not a folder: {root}", file=sys.stderr)
        return 2

    dest = Path(args.dest).expanduser().resolve() if args.dest else None
    actions = core.plan(root, dest)

    counts = {"move": 0, "ok": 0, "review": 0, "conflict": 0}
    for a in actions:
        counts[a.status] += 1
        if a.status == "move":
            print(f"MOVE      {_show(a.source, root)}  ->  {_show(a.target, dest or root)}")
        elif a.status in ("review", "conflict"):
            print(f"{a.status.upper():9} {_show(a.source, root)}  ({a.note})")

    print(
        f"\n{len(actions)} book folder(s): {counts['move']} to move, {counts['ok']} fine, "
        f"{counts['review']} need review, {counts['conflict']} conflict(s)."
    )

    if not args.apply:
        if counts["move"]:
            print("Dry run only. Re-run with --apply to make these changes.")
        return 0

    undo_file = Path(f"shelftidy-undo-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    moved = core.apply(actions, dest or root, undo_file)
    print(f"Moved {moved} folder(s). Undo log: {undo_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
