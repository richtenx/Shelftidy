# shelftidy

Tidy a messy audiobook folder into the layout [Audiobookshelf](https://www.audiobookshelf.org/) expects. It's a small, dependency-free Python command-line tool.

It **previews first** (dry run by default), never overwrites anything, and writes an **undo log** every time it moves files.

## Why

Downloaded and ripped audiobooks usually arrive in folders like `Frank_Herbert - Dune #1 - Dune (Unabridged) [MP3]`. Audiobookshelf works best with a consistent structure:

```
Author/Title
Author/Series/Vol N - Title
```

shelftidy reads the folder names and rearranges them for you.

## Install

Requires Python 3.8 or newer. No third-party packages.

```
git clone https://github.com/<your-username>/shelftidy
cd shelftidy
pip install .
```

You can also run it without installing: `python -m shelftidy PATH`.

## Usage

```
# 1. Preview what would change (nothing is moved)
shelftidy "D:\Audiobooks"

# 2. Apply the changes (writes shelftidy-undo-<timestamp>.json)
shelftidy "D:\Audiobooks" --apply

# 3. Changed your mind? Put everything back
shelftidy --undo shelftidy-undo-20261205-035236.json

# Optional: build the tidy library somewhere else
shelftidy "D:\Audiobooks" --dest "E:\Library" --apply
```

## Folder names it understands

| Folder name                                         | Result                              |
| --------------------------------------------------- | ----------------------------------- |
| `Author - Title`                                    | `Author/Title`                      |
| `Author - Title (2021)`                             | `Author/Title`                      |
| `Author - Series #2 - Title`                        | `Author/Series/Vol 2 - Title`       |
| `Author_Name - Title (Unabridged) [MP3]`            | `Author Name/Title` (junk removed)  |

A "book folder" is any folder that directly contains audio files (`.mp3`, `.m4b`, `.m4a`, `.flac`, `.ogg`, `.opus`, `.aac`, `.wma`).

## Safety

- Dry run by default; nothing changes without `--apply`.
- Existing files and folders are never overwritten. Clashes are reported as `CONFLICT`.
- Folders it can't read are listed as `REVIEW` and left alone.
- Every `--apply` run writes an undo log, updated after each move.

## Known limitations

- It only reads folder names, not audio tags (tag support is planned).
- A standalone book and a series with the same name (for example `Dune` and `Dune #2`) clash; give the standalone book a series number, such as `Dune #1 - Dune`.
- Loose audio files at the top level of the library are ignored.

## Roadmap

- Read embedded tags (author, title, series) as a fallback
- Narrator support (`{Narrator}` in folder names)
- A config file for custom naming patterns

## Development

```
python -m unittest discover -s tests -v
```

Issues and pull requests are welcome.

## Licence

MIT, see [LICENSE](LICENSE).
