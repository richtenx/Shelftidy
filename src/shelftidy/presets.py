"""Built-in folder layouts, so you don't have to write a template yourself.

Use one with ``--preset NAME``, or write your own with ``--template "..."``.
See template.py for how templates work.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    name: str
    template: str
    description: str


PRESETS: dict[str, Preset] = {
    p.name: p
    for p in [
        Preset(
            "audiobookshelf",
            # Matches Audiobookshelf's documented layout, e.g.
            # Terry Goodkind/Sword of Truth/Vol 1 - 1994 - Wizards First Rule {Sam Tsoutsouvas}
            "{author}/[{series}/][Vol {series_number} - ][{year} - ]{title}[ {{{narrator}}}]",
            "Author/Series/Vol N - Year - Title {Narrator}, as Audiobookshelf expects",
        ),
        Preset("author", "{author}/{title}", "Author/Title"),
        Preset(
            "author-series",
            "{author}/[{series}/][{series_number} - ]{title}",
            "Author/Series/N - Title (series folder only when there is one)",
        ),
        Preset("genre", "{genre}/{author}/{title}", "Genre/Author/Title"),
        Preset("narrator", "{narrator}/{author}/{title}", "Narrator/Author/Title"),
    ]
}

#: Used when no preset or template is chosen.
DEFAULT_PRESET = "audiobookshelf"

#: Two made-up books for showing what each preset looks like.
EXAMPLE_BOOKS = [
    {
        "author": "Frank Herbert",
        "title": "Dune Messiah",
        "series": "Dune",
        "series_number": "2",
        "narrator": "Scott Brick",
        "genre": "Science Fiction",
        "year": "1969",
    },
    {
        "author": "Andy Weir",
        "title": "Project Hail Mary",
        "narrator": "Ray Porter",
        "genre": "Science Fiction",
        "year": "2021",
    },
]


class UnknownPresetError(ValueError):
    """There is no preset with that name."""


def get_preset(name: str) -> Preset:
    """Look up a preset by name (ignoring upper/lower case)."""
    preset = PRESETS.get(name.strip().lower())
    if preset is None:
        available = ", ".join(PRESETS)
        raise UnknownPresetError(f"No preset called '{name}'. Available presets: {available}")
    return preset
