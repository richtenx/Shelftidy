"""Turn a layout template such as ``{author}/[{series}/]{title}`` into folder names.

Template rules:

- ``{field}`` is replaced by the book's value. The fields are listed in ``FIELDS``.
- ``/`` starts a new folder level.
- ``[ ... ]`` is an optional piece. It is kept only if **every** field inside it
  has a value, so one template works for books with and without a series::

      {author}/[{series}/][{series_number} - ]{title}
        Frank Herbert/Dune/2 - Dune Messiah      (a series book)
        Andy Weir/Project Hail Mary              (a standalone book)

- A field outside ``[ ]`` with no value becomes "Unknown Author", "Unknown Genre"...
- To write a literal ``{ } [ ]``, double it: ``{{`` ``}}`` ``[[`` ``]]``.
- Every folder name is passed through ``safe_name``, and a ``/`` inside a value
  (such as the author "AC/DC") never creates an extra folder.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from difflib import get_close_matches

from shelftidy.sanitize import safe_name

#: The fields a template can use.
FIELDS = ("author", "title", "series", "series_number", "narrator", "genre", "year")


class TemplateError(ValueError):
    """The template has a mistake in it. The message explains what to fix."""


# A parsed template is a list of these three kinds of piece:
@dataclass(frozen=True)
class _Text:
    text: str  # literal text, which may contain "/" folder breaks


@dataclass(frozen=True)
class _Field:
    name: str  # e.g. "author"


@dataclass(frozen=True)
class _Optional:
    parts: tuple[_Text | _Field, ...]  # the contents of [ ... ]


def render(template: str, fields: Mapping[str, object]) -> tuple[str, ...]:
    """Fill in ``template`` with a book's ``fields`` and return the folder names.

    >>> render("{author}/[{series}/]{title}", {"author": "Andy Weir", "title": "Hail Mary"})
    ('Andy Weir', 'Hail Mary')
    """
    folders = [""]  # the folder names being built; the last one is "in progress"

    def add_text(text: str) -> None:
        first, *rest = text.split("/")
        folders[-1] += first
        folders.extend(rest)  # each "/" starts a new folder

    def add_field(name: str) -> None:
        # Added as-is: a "/" inside a value must NOT start a new folder.
        folders[-1] += _value(fields, name) or f"Unknown {_label(name)}"

    for piece in parse(template):
        if isinstance(piece, _Text):
            add_text(piece.text)
        elif isinstance(piece, _Field):
            add_field(piece.name)
        elif all(_value(fields, p.name) for p in piece.parts if isinstance(p, _Field)):
            for part in piece.parts:
                if isinstance(part, _Text):
                    add_text(part.text)
                else:
                    add_field(part.name)

    # Skip empty levels (e.g. from "a//b"), then make each name safe.
    return tuple(safe_name(folder) for folder in folders if folder.strip())


def parse(template: str) -> list[_Text | _Field | _Optional]:
    """Check ``template`` and split it into pieces. Raises ``TemplateError`` if wrong."""
    top: list[_Text | _Field | _Optional] = []
    optional: list[_Text | _Field] | None = None  # set while inside [ ... ]
    text = ""  # literal text collected so far
    i = 0

    def flush() -> None:
        nonlocal text
        if text:
            (top if optional is None else optional).append(_Text(text))
            text = ""

    while i < len(template):
        char = template[i]
        if char in "{}[]" and template[i + 1 : i + 2] == char:  # "{{" means a literal "{"
            text += char
            i += 2
        elif char == "{":
            end = template.find("}", i + 1)
            if end == -1:
                raise TemplateError(f"The '{{' at position {i + 1} is never closed with '}}'.")
            flush()
            field = _Field(_check_field_name(template[i + 1 : end]))
            (top if optional is None else optional).append(field)
            i = end + 1
        elif char == "}":
            raise TemplateError(
                f"The '}}' at position {i + 1} has no matching '{{'. "
                "To use a literal '}', write '}}'."
            )
        elif char == "[":
            if optional is not None:
                raise TemplateError("Optional pieces [ ] can't be put inside each other.")
            flush()
            optional = []
            i += 1
        elif char == "]":
            if optional is None:
                raise TemplateError(
                    f"The ']' at position {i + 1} has no matching '['. "
                    "To use a literal ']', write ']]'."
                )
            flush()
            if not any(isinstance(p, _Field) for p in optional):
                raise TemplateError("An optional piece [ ] must contain at least one {field}.")
            top.append(_Optional(tuple(optional)))
            optional = None
            i += 1
        else:
            text += char
            i += 1

    if optional is not None:
        raise TemplateError("A '[' is never closed with ']'.")
    flush()
    if _Field("title") not in top:
        raise TemplateError(
            "The template must include {title} (outside [ ]), so every book gets its own folder."
        )
    return top


def _check_field_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise TemplateError("Empty {} found. Put a field name inside, such as {author}.")
    if name not in FIELDS:
        close = get_close_matches(name, FIELDS, n=1)
        hint = f" Did you mean {{{close[0]}}}?" if close else ""
        raise TemplateError(
            f"Unknown field {{{name}}}.{hint} Available fields: "
            + ", ".join(f"{{{f}}}" for f in FIELDS)
        )
    return name


def _value(fields: Mapping[str, object], name: str) -> str | None:
    """The field's value as text, or None if it's missing or blank."""
    value = fields.get(name)
    if value is None:
        return None
    return str(value).strip() or None


def _label(name: str) -> str:
    return name.replace("_", " ").title()  # "series_number" -> "Series Number"
