# Shelftidy

[![Tests](https://github.com/richtenx/Shelftidy/actions/workflows/tests.yml/badge.svg)](https://github.com/richtenx/Shelftidy/actions/workflows/tests.yml)

Shelftidy sorts a messy folder of audiobooks into tidy folders, such as
`Author/Series/Vol 1 - Title`, ready for Audiobookshelf or any audiobook player.
It works on Windows and macOS, from the command line.

It always shows you exactly what it will do first, and only copies or moves
anything after you type `y`. It never overwrites or deletes your files, and every
run can be undone.

```
Garth Nix - Old Kingdom 1 - Sabriel  Pt.1 Part 1 of 5.mp3   ─┐
Garth Nix - Old Kingdom 1 - Sabriel  Pt.1 Part 2 of 5.mp3    ├─>  Garth Nix/Old Kingdom/Vol 1 - Sabriel/
cover - Garth Nix - Old Kingdom 1 - Sabriel.jpg             ─┘
The Trial.m4b, B0348_Trial_ebook.pdf                        ──>  Franz Kafka/2011 - The Trial {Todd McLaren}/
```

> **Status:** early development (version 0.1). Everything below works, but try it on
> a copy of a few books before your whole library.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs
the right Python for you. Then:

```
uv tool install https://github.com/richtenx/Shelftidy/archive/refs/heads/main.zip
```

Now `shelftidy` works in any terminal (open a new one if it says the command isn't
found). Check with `shelftidy --version`.

- **To update** to the latest version, run the same command with `--reinstall`:
  `uv tool install --reinstall https://github.com/richtenx/Shelftidy/archive/refs/heads/main.zip`
- **To remove it:** `uv tool uninstall shelftidy`

## Quick start

The examples use Windows paths; on a Mac use paths like `~/Audiobooks`. Put a path
in quotes if it has spaces.

**1. See what Shelftidy finds** (only reads your files):

```
shelftidy scan "D:\Audiobooks"
```

For every book it lists the title, author, series and so on, and where each detail
came from (the file's tags, its folder name or its file name). Fix any surprises in
your tags before going on.

**2. Preview where everything would go** (still only reads):

```
shelftidy preview "D:\Audiobooks" "D:\Library"
```

The second folder is where the tidy library goes. It can be a new folder, an existing
library, or the same folder as the first, to tidy a library where it is. Add
`--csv plan.csv` to also save the plan as a spreadsheet.

**3. Copy (or move) the books into place:**

```
shelftidy organise "D:\Audiobooks" "D:\Library"
shelftidy organise "D:\Audiobooks" "D:\Library" --move
```

This shows the same preview, then asks, for example,
`Copy 16 books (387 files, 8.2 GB) to D:\Library? [y/N]`. Nothing happens unless you
type `y`, and there is no option to skip the question.

**4. Changed your mind? Undo it:**

```
shelftidy history "D:\Library"                     # list the runs
shelftidy undo "D:\Library"                        # undo the latest run
shelftidy undo "D:\Library" 20261205-060628        # or a particular one
```

## Commands

| Command | What it does | Changes files? |
|---|---|---|
| [`shelftidy scan`](#scan) | Lists every book it finds, with its details and where each came from | No |
| [`shelftidy preview`](#preview) | Shows where every book would go, and any conflicts | No |
| [`shelftidy organise`](#organise) | Shows the preview, asks, then copies (or moves) the books | Yes, after you type `y` |
| [`shelftidy history`](#history) | Lists the `organise` runs done in a library | No |
| [`shelftidy log`](#log) | Opens a run's change log in Notepad: what was copied or moved, and where | No |
| [`shelftidy undo`](#undo) | Undoes a run; shows what it will do and asks first | Yes, after you type `y` |
| [`shelftidy presets`](#presets) | Lists the folder layouts, or tries out your own | No |
| [`shelftidy --version`](#version-and-help) | Shows which version you have | No |
| [`shelftidy --help`](#version-and-help) | Lists the commands, or explains one | No |

In the examples, `D:\Audiobooks` is a messy folder and `D:\Library` is where the tidy
library goes. On a Mac, use paths like `~/Audiobooks` and `~/Library/Audiobooks`. Put
a path in quotes if it has spaces.

### scan

`shelftidy scan FOLDER` lists every book in `FOLDER`: its title, author, series,
narrator and so on, and where each detail came from (tags, folder name, file name or
Open Library). It ends with any problems, such as files it couldn't group into a book.
It only reads your files.

```
shelftidy scan "D:\Audiobooks"              # look books up on Open Library too (the default)
shelftidy scan "D:\Audiobooks" --offline    # use only what's in your files
shelftidy scan "D:\Audiobooks" --online     # the same as the first example
```

### preview

`shelftidy preview SOURCE DESTINATION` shows, as a table, where every book in
`SOURCE` would go inside `DESTINATION`, and lists any conflicts (books that would be
skipped, and why). `DESTINATION` can be a new folder, an existing library, or the
same folder as `SOURCE`. It only reads your files.

```
shelftidy preview "D:\Audiobooks" "D:\Library"                        # the default layout
shelftidy preview "D:\Audiobooks" "D:\Library" --preset author        # a built-in layout
shelftidy preview "D:\Audiobooks" "D:\Library" --template "{author}/{title}"   # your own layout
shelftidy preview "D:\Audiobooks" "D:\Library" --csv plan.csv         # also save the plan as a spreadsheet
shelftidy preview "D:\Audiobooks" "D:\Audiobooks"                     # tidy a folder where it is
shelftidy preview "D:\Audiobooks" "D:\Library" --offline              # without Open Library
```

The `--csv` file must not exist yet, so an old plan is never overwritten.

### organise

`shelftidy organise SOURCE DESTINATION` shows the same preview, then asks, for
example, `Copy 16 books (387 files, 8.2 GB) to D:\Library? [y/N]`. Nothing happens
unless you type `y`. `shelftidy organize` works too.

```
shelftidy organise "D:\Audiobooks" "D:\Library"                       # copy: your originals stay put
shelftidy organise "D:\Audiobooks" "D:\Library" --move                # move instead of copying
shelftidy organise "D:\Audiobooks" "D:\Library" --preset genre        # with a built-in layout
shelftidy organise "D:\Audiobooks" "D:\Library" --template "{author}/[{series}/]{title}"
shelftidy organise "D:\Audiobooks" "D:\Audiobooks" --move             # tidy a folder where it is
shelftidy organise "D:\Audiobooks" "D:\Library" --offline             # without Open Library
```

Use the same `--preset` or `--template` you previewed with, so you get what you saw.

When it's done, the [change log](#log) opens in Notepad (TextEdit on a Mac). Add
`--no-open-log` to leave it closed; it's still saved.

### history

`shelftidy history LIBRARY` lists the `organise` runs done into `LIBRARY` (the
`DESTINATION` you organised into), oldest first. Each has a run ID like
`20261205-060628` (the date and time it started), whether it copied or moved, how
many files, whether it has been undone, and which folder the books came from.

```
shelftidy history "D:\Library"
```

### log

`shelftidy log LIBRARY [RUN_ID]` opens the change log of a run (the latest, or the
one you name) in Notepad, or TextEdit on a Mac. The change log is a plain text file
that says, folder by folder, which files were copied or moved and where from, any
problems, which empty folders a move removed, and whether the run has been undone.
It's kept in `LIBRARY\.shelftidy\runs\RUN_ID.txt`. `organise` and `undo` write it
(and open it) themselves, so you only need this command to look at it again.

```
shelftidy log "D:\Library"                      # the latest run
shelftidy log "D:\Library" 20261205-060628      # a particular run (see `history`)
```

### undo

`shelftidy undo LIBRARY [RUN_ID]` undoes a run: the latest one, or the one you name.
It shows what it will do and asks first. Undoing a move puts every file back where it
was. Undoing a copy moves the copies into `LIBRARY\.shelftidy\trash\RUN_ID\` for you
to delete yourself, and leaves your originals alone. Afterwards the run's
[change log](#log) opens with an "Undone" section added (`--no-open-log` to skip that).

```
shelftidy undo "D:\Library"                      # undo the latest run
shelftidy undo "D:\Library" 20261205-060628      # undo a particular run (see `history`)
```

### presets

`shelftidy presets` lists the built-in folder layouts, each with examples of where
books would go. With `--template`, it tries out a layout of your own instead (see
[Writing your own template](#writing-your-own-template)).

```
shelftidy presets
shelftidy presets --template "{genre}/{author}/{title}"
shelftidy presets --template "{author}/[{series} {series_number} - ]{title}"
```

### Version and help

```
shelftidy --version            # e.g. "shelftidy 0.1.0"
shelftidy --help               # list the commands
shelftidy organise --help      # explain one command and its options
shelftidy --install-completion # let the Tab key complete commands in your terminal
```

### Options at a glance

| Option | Works with | What it does |
|---|---|---|
| `--offline` | `scan`, `preview`, `organise` | Don't look books up on Open Library; nothing leaves your computer (see [Looking books up online](#looking-books-up-online)) |
| `--online` | `scan`, `preview`, `organise` | Look books up on Open Library (this is the default) |
| `--preset NAME` | `preview`, `organise` | Use a built-in folder layout (see [Folder layouts](#folder-layouts)) |
| `--template "..."` | `preview`, `organise`, `presets` | Use your own folder layout; with `presets`, try one out |
| `--csv FILE` | `preview` | Also save the plan as a spreadsheet (the file must not exist yet) |
| `--move` | `organise` | Move the files instead of copying them (`undo` puts them back) |
| `--open-log` | `organise`, `undo` | Open the change log in Notepad when done (this is the default) |
| `--no-open-log` | `organise`, `undo` | Don't open the change log (it's still saved) |
| `--install-completion` | `shelftidy` itself | Let the Tab key complete commands in your terminal |
| `--help` | everything | Explain a command and its options |

## Folder layouts

Choose a layout with `--preset NAME`, or write your own with `--template "..."`
(both work with `preview` and `organise`). `shelftidy presets` shows them all with examples.

| Preset | Example |
|---|---|
| `audiobookshelf` (default) | `Frank Herbert/Dune/Vol 2 - 1969 - Dune Messiah {Scott Brick}` |
| `author` | `Frank Herbert/Dune Messiah` |
| `author-series` | `Frank Herbert/Dune/2 - Dune Messiah` |
| `genre` | `Science Fiction/Frank Herbert/Dune Messiah` |
| `narrator` | `Scott Brick/Frank Herbert/Dune Messiah` |

The `audiobookshelf` preset follows
[Audiobookshelf's folder naming](https://www.audiobookshelf.org/docs/documentation/libraries/book-library/directory-structure),
so it can read the series, volume, year and narrator straight from the folders.

### Writing your own template

- Fields: `{author}`, `{title}`, `{series}`, `{series_number}`, `{narrator}`,
  `{genre}`, `{year}`. A `/` starts a new folder level.
- `[ ... ]` is an optional part: it's only included when every field inside it is
  known. `{author}/[{series}/]{title}` puts books without a series straight under
  the author.
- A missing field outside `[ ]` becomes "Unknown Author", "Unknown Genre" and so on.
- `{{`, `}}`, `[[` and `]]` give a literal `{`, `}`, `[` or `]`.
- `{title}` must always be there.

Try one out before using it:

```
shelftidy presets --template "{genre}/{author}/[{series} {series_number} - ]{title}"
```

## How it works out what's what

**What counts as one book:**

- A folder of audio files (`.mp3`, `.m4b`, `.m4a`, `.flac`, `.ogg`, `.opus`, `.aac`,
  `.wma`) is one book, including its `CD1`, `Disc 2`... subfolders.
- A loose `.m4b` or `.m4a` file is a book by itself.
- Loose `.mp3`-style files are grouped by their album tag (ignoring "Part 1" and
  "(Unabridged)" differences). A lone file without a track number in its name is a
  book by itself.
- Folders called things like `Audiobooks`, `Downloads` or `Unsorted` are just
  containers, never a book or an author.
- Anything unclear (loose numbered files with no album tag, a folder mixing `.m4b` and
  `.mp3` files) is listed as a problem and left alone.

**Where the details come from**, best first:

1. The file's tags (album, artist, narrator, series, genre, year), read with
   [mutagen](https://mutagen.readthedocs.io/). Tags like
   `A Court of Mist and Fury: Part 1 (A Court of Thorns and Roses #2) (Unabridged)` are
   picked apart into title, series and number.
2. The book's folder or file name, such as `Frank Herbert - Dune 02 - Dune Messiah (1969)`.
3. Its parent folders, such as `Frank Herbert/Dune/` for the author and series.
4. [Open Library](https://openlibrary.org), unless you add `--offline` (see below).

**Extras travel with their book.** A cover, `.cue`, `.nfo` or `.pdf` next to a loose
book goes with it when its name matches the book. A book folder moves with everything
in it.

**Books it has seen before are remembered.** Reading every file's tags and asking
Open Library takes time, so Shelftidy remembers each book's details on your
computer. After `organise`, it also remembers each book in its new place. The next
`scan`, `preview` or `organise` of the same books (including your tidy library)
skips them and says how many it remembered. A book is read again if any of its
files has changed (editing tags changes a file's date), moved or been renamed, or
after Shelftidy is updated. Books not seen for 180 days are forgotten. To make
Shelftidy forget everything, delete `books.json` in its cache folder
(`%LOCALAPPDATA%\shelftidy\Cache` on Windows, `~/Library/Caches/shelftidy` on a Mac).

**Names are made safe** for both Windows and macOS: characters like `: ? * " < > |`
are replaced (`Dune: Messiah` becomes `Dune - Messiah`), names Windows reserves (like
`CON`) are changed, and paths too long for Windows are flagged.

## Looking books up online

`scan`, `preview` and `organise` also look each book up on
[Open Library](https://openlibrary.org), a free, open catalogue of books. To keep
everything on your computer, add `--offline`:

```
shelftidy scan "D:\Audiobooks" --offline
```

Open Library can:

- **find a missing author**: `The Eleventh Metal.mp3` is by Brandon Sanderson
- **find a missing series and number**: Superior Saturday is book 6 of The Keys to the Kingdom
- **add a genre**, for the `genre` layout
- **tidy titles**: a tag like `F1- Assassin's Apprentice` becomes `Assassin's Apprentice`,
  and names only guessed from file names get their proper spelling
- **recognise a file name** like `Dune Messiah Frank Herbert` as title and author

It's careful, because Open Library's data is patchy:

- **Your tags win.** It fills in what's missing and tidies guesses from file names,
  but never changes an author, series or genre that your tags give.
- **Only sure matches count.** The author must match; without an author, the title
  must match exactly and be more than one word (`It` could be anything).
- **Series stay together.** If your tags say "Old Kingdom" and Open Library says "The
  Old Kingdom" for another book, both use your spelling.
- **No years** come from Open Library: its dates are too often those of a later
  edition, and the year ends up in folder names.
- Every detail it supplies is shown as `(from Open Library)` in `scan`.

Only each book's title and author are sent, and only for books that need it: a book
whose tags already give its author, series and number, and genre isn't looked up at
all, since your tags would win anyway.

Shelftidy follows [Open Library's rules](https://openlibrary.org/developers/api) for
programs:

- **One request at a time**, and at most one a second.
- **Faster with contact details.** Open Library allows three requests a second from
  programs that say who to contact. Set the `SHELFTIDY_CONTACT` environment variable
  (for example to an email address) and Shelftidy sends it with each request and
  goes three times as fast. Without it, nothing identifying you is sent.
- **It backs off when asked.** If Open Library says it's busy, Shelftidy waits as
  long as it asks, then goes more slowly for the rest of the run. If it's asked to
  wait more than a minute, it stops asking, says so, and carries on with what your
  files tell it.
- **Answers are remembered** on your computer for 30 days, so `scan`, `preview` and
  `organise` only ask once.

To set `SHELFTIDY_CONTACT`, in PowerShell on Windows (open a new terminal afterwards):

```
[Environment]::SetEnvironmentVariable("SHELFTIDY_CONTACT", "you@example.com", "User")
```

On a Mac, add `export SHELFTIDY_CONTACT="you@example.com"` to `~/.zshrc`.

With `--offline`, nothing is sent anywhere. If Open Library can't be reached (no
internet, or the site is down), Shelftidy says so and carries on with what your
files tell it.

## Safety

- **Preview first, always.** `organise` shows the full plan and only starts after you
  type `y`. `scan` and `preview` never change anything.
- **Nothing is overwritten.** A book whose folder already exists, or that would clash
  with another book, is listed as a conflict and skipped. Each file is written under
  a temporary name and only renamed once it's complete.
- **Nothing is deleted.** Copying leaves your originals alone. Moving only removes an
  original once it's safely in its new place (on the same drive, it's a simple rename).
- **Everything is logged as it happens**, in `Library/.shelftidy/runs/`, one line per
  file, saved before the next file starts. Even a run that was interrupted (a crash,
  a closed window, a power cut) can be undone.
- **Undo is careful too.** Undoing a move puts every file back. Undoing a copy moves
  the copies into `Library/.shelftidy/trash/<run id>/` for you to empty yourself. A
  file you've changed since the run is left where it is, and only empty folders that
  Shelftidy created are removed.

## Try it on a made-up library

If you've cloned this repository, you can try every command on a small fake library
first:

```
uv run python scripts/make_demo_library.py      # creates sandbox/demo-library
uv run shelftidy scan sandbox/demo-library
uv run shelftidy preview sandbox/demo-library sandbox/organised
uv run shelftidy organise sandbox/demo-library sandbox/organised
uv run shelftidy undo sandbox/organised
```

## Development

```
git clone https://github.com/richtenx/Shelftidy
cd Shelftidy
uv sync                     # set up the environment (first time, or after pulling changes)
uv run shelftidy --version  # run the tool from the source code
uv run pytest               # run the tests
uv run ruff check           # look for mistakes
uv run ruff format          # tidy the code layout
```

Every push is tested on Windows and macOS with Python 3.12 and 3.14 by
[GitHub Actions](.github/workflows/tests.yml).

How the code is laid out (`src/shelftidy/`). Each step only reads the disk until
`executor.py`:

| File | Job |
|---|---|
| `scanner.py` | Decides which files make up each book |
| `tags.py` | Reads tags from the audio files |
| `names.py` | Reads details from folder and file names |
| `metadata.py` | Combines tags, names and parent folders (and Open Library's answers) |
| `openlibrary.py` | Looks books up on Open Library |
| `bookcache.py` | Remembers books already worked out, so the next run is quicker |
| `template.py`, `presets.py` | Turn a book's details into a folder path |
| `sanitize.py` | Makes names safe on Windows and macOS |
| `planner.py` | Works out where everything goes and spots conflicts |
| `executor.py` | Copies or moves the files, logging every step |
| `undo.py`, `runlog.py` | Read the logs to show history and undo runs |
| `changelog.py` | Writes the change log a person can read, and opens it |
| `cli.py`, `display.py`, `export.py` | The commands, what they print, and the CSV export |

## Licence

MIT, see [LICENSE](LICENSE).
