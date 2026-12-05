# Shelftidy

Shelftidy is an audiobook organiser to help users organise their audiobooks, podcasts and other audio media by author, series, genre and other categories.

> **Status:** early development. It can preview, copy or move books into tidy folders, and undo a run.

## Usage so far

```
uv run shelftidy scan "D:\Audiobooks"   # list the books found and what was worked out (read-only)
uv run shelftidy presets                # see the built-in folder layouts

# where every book would go, and anything in the way (read-only)
uv run shelftidy preview "D:\Audiobooks" "D:\Library"
uv run shelftidy preview "D:\Audiobooks" "D:\Library" --preset author-series
uv run shelftidy preview "D:\Audiobooks" "D:\Library" --template "{author}/{title}"
uv run shelftidy preview "D:\Audiobooks" "D:\Library" --csv plan.csv   # also save it for Excel
```

The destination can be the same folder as the source, to tidy a library where it is.
Books that would clash with something (a folder that already exists, two books
aiming for the same place...) are listed as conflicts and will be skipped: Shelftidy
never overwrites anything.

When the preview looks right, copy the books into place:

```
uv run shelftidy organise "D:\Audiobooks" "D:\Library"
```

This shows the same preview, then asks `Copy 16 books (387 files, 8.2 GB) to D:\Library? [y/N]`.
Nothing happens unless you type `y`; there is no option to skip the question. Your
original files are never changed. Every file copied is recorded straight away in
`D:\Library\.shelftidy\runs\<run id>.jsonl`, so a run can be undone later (even one
that was interrupted).

To move the files instead of copying them, add `--move`:

```
uv run shelftidy organise "D:\Audiobooks" "D:\Library" --move
```

On the same drive a move is instant and needs no extra space. To another drive, each
file is copied first and the original is only removed once the copy is complete.
Folders left empty by the move are removed (the folder you scanned is always kept).

To see past runs, or undo one:

```
uv run shelftidy history "D:\Library"
uv run shelftidy undo "D:\Library"                    # the latest run
uv run shelftidy undo "D:\Library" 20261205-060628    # a particular run
```

Undo also shows what it will do and asks first. Undoing a move puts every file back
where it was. Undoing a copy never deletes anything: the copies are moved into `D:\Library\.shelftidy\trash\<run id>\`, which you can empty yourself
once you're sure. A copy you've changed since is left where it is, and only empty
folders that Shelftidy created are removed.

To try it on a safe, made-up library first:

```
uv run python scripts/make_demo_library.py
uv run shelftidy scan sandbox/demo-library
uv run shelftidy preview sandbox/demo-library sandbox/organised
uv run shelftidy organise sandbox/demo-library sandbox/organised
uv run shelftidy undo sandbox/organised
```

## Development

You need [uv](https://docs.astral.sh/uv/). It installs the right Python and all libraries for you.

```
uv sync                     # set up the environment (first time, or after pulling changes)
uv run shelftidy --version  # run the tool
uv run pytest               # run the tests
uv run ruff check           # look for mistakes
uv run ruff format          # tidy the code layout
```

## Licence

MIT, see [LICENSE](LICENSE).
