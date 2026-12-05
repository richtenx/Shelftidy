# Shelftidy

Shelftidy is an audiobook organiser to help users organise their audiobooks, podcasts and other audio media by author, series, genre and other categories.

> **Status:** early development. The tool doesn't organise anything yet.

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
