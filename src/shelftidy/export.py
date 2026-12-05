"""Save a plan as a CSV file, to check in Excel, Numbers or Google Sheets.

There's one row per file or folder that would be copied or moved. Books with
nothing to move (already in place, or skipped because of a conflict with no
moves) get one row, so every book appears at least once.
"""

import csv
from pathlib import Path

from shelftidy.planner import Plan

COLUMNS = ("status", "author", "title", "from", "to", "reason")


def write_plan_csv(plan: Plan, path: Path) -> int:
    """Write ``plan`` to a new CSV file at ``path`` and return the number of rows.

    Refuses (FileExistsError) if ``path`` already exists: nothing is overwritten.
    """
    rows = []
    for book_plan in plan.books:
        book = book_plan.book
        common = {
            "status": book_plan.status,
            "author": book.get("author") or "",
            "title": book.get("title") or "",
            "reason": book_plan.reason,
        }
        if book_plan.moves:
            for move in book_plan.moves:
                rows.append({**common, "from": str(move.source), "to": str(move.target)})
        else:
            rows.append({**common, "from": str(book.found.path), "to": str(book_plan.target)})

    # "x" mode: create the file, or fail if it exists. "utf-8-sig" lets Excel
    # recognise UTF-8, so names like "Brontë" or "東野圭吾" show correctly.
    with open(path, "x", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)
