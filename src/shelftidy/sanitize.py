"""Make text safe to use as a file or folder name on both Windows and macOS.

Book titles and author names come from tags and folder names, and can contain
characters that one system or the other refuses, such as ``Dune: Messiah``. Everything
Shelftidy creates on disk goes through ``safe_name`` first.

How ``safe_name`` cleans a name, in order:

1. Unicode normalisation (NFC). macOS can store "é" as two characters (e + accent)
   where Windows stores one. Normalising means both spellings become the same name.
2. Friendly replacements. ``:`` becomes `` - ``, ``"`` becomes ``'``, and ``/ \\ |``
   become ``-``, so names stay readable instead of having characters silently deleted.
3. Safety net: pathvalidate removes anything else illegal (``? * < >``, control
   characters) and cuts very long names down to size.
4. Final tidy: squash repeated spaces, drop spaces and dots from both ends, and add ``_``
   to Windows' reserved device names such as ``CON`` and ``NUL``.
"""

import re
import unicodedata
from pathlib import Path

from pathvalidate import sanitize_filename

#: Longest name (in bytes of UTF-8) Shelftidy will create. Both systems allow 255;
#: we stay well under that because Windows also limits the length of the whole path.
MAX_NAME_BYTES = 150

#: The longest full path that most Windows programs can open
#: (the famous 260-character "MAX_PATH", minus one for an end-of-text marker).
WINDOWS_MAX_PATH = 259

# Names Windows reserves for devices. "CON", "con" and "CON.mp3" are all off limits.
_WINDOWS_RESERVED = (
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{c}" for c in "0123456789¹²³"}
    | {f"LPT{c}" for c in "0123456789¹²³"}
)

# Regular expressions (patterns for finding text):
_COLON = re.compile(r"\s*:\s+")  # "Dune: Messiah" or "Part 1 : Begin"
_SPACED_SEPARATOR = re.compile(r"\s+[/\\|]\s*|\s*[/\\|]\s+")  # "AC / DC"
_SEPARATOR = re.compile(r"[/\\|]")  # "AC/DC"
_WHITESPACE = re.compile(r"\s+")  # spaces, tabs, new lines, etc.


def safe_name(text: str, fallback: str = "Unknown", max_bytes: int = MAX_NAME_BYTES) -> str:
    """Return ``text`` cleaned up so it works as one file or folder name everywhere.

    If nothing usable is left (for example the text was only ``???``), ``fallback`` is
    returned instead.

    >>> safe_name("Dune: Messiah")
    'Dune - Messiah'
    """
    name = unicodedata.normalize("NFC", text)
    name = _friendly_replacements(name)
    name = sanitize_filename(name, platform="universal", max_len=max_bytes, fs_encoding="utf-8")
    name = _tidy_ends(name)
    if not name:
        return fallback
    if _is_windows_reserved(name):
        name += "_"
    return name


def comparison_key(name: str | Path) -> str:
    """Return a version of ``name`` for checking whether two names would clash.

    Windows and macOS usually treat "Stephen King" and "stephen king" as the same
    folder, and macOS treats the two ways of writing "é" as the same. Two names clash
    when their comparison keys are equal.
    """
    return unicodedata.normalize("NFC", str(name)).casefold()


def is_too_long_for_windows(path: str | Path) -> bool:
    """True if ``path`` is longer than most Windows programs can handle."""
    # Windows counts length in UTF-16 units, where an emoji counts as 2.
    length = len(str(path).encode("utf-16-le")) // 2
    return length > WINDOWS_MAX_PATH


def _friendly_replacements(name: str) -> str:
    name = _COLON.sub(" - ", name)  # "Dune: Messiah" -> "Dune - Messiah"
    name = name.replace(":", "-")  # "10:30" -> "10-30"
    name = name.replace('"', "'")  # 'The "Best" Book' -> "The 'Best' Book"
    name = _SPACED_SEPARATOR.sub(" - ", name)  # "AC / DC" -> "AC - DC"
    name = _SEPARATOR.sub("-", name)  # "AC/DC" -> "AC-DC"
    name = _WHITESPACE.sub(" ", name)  # tabs and new lines become plain spaces
    return name


def _tidy_ends(name: str) -> str:
    name = _WHITESPACE.sub(" ", name)  # removing characters can leave double spaces
    # Windows forbids a trailing dot or space; a leading dot hides the folder on macOS.
    return name.strip(" .")


def _is_windows_reserved(name: str) -> bool:
    # Windows looks only at the part before the first dot, ignoring trailing spaces.
    stem = name.split(".")[0].rstrip(" ")
    return stem.upper() in _WINDOWS_RESERVED
