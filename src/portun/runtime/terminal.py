"""Escaping text before it reaches a terminal (SPEC §6.5).

Untrusted text can carry terminal control sequences: ANSI escapes that clear the screen or
rewrite earlier lines, a carriage return that overwrites a line, or bidirectional overrides
that make text read differently than it is stored. An attacker could use them to hide output
or to fake an approval prompt. :func:`escape` replaces every character that is not printable
with the escape sequence Python's ``repr`` would show, so the text stays readable and inert.

Printable text outside ASCII is left as it is: a program that prints Turkish, Greek or
Chinese prints it. Such text can still mislead a person who has to judge it, because letters
of different scripts look alike: with the Cyrillic letter U+0430 in place of its first
letter, an address reads ``alice@example.com``. Where a person decides, in the approval
prompt, the helpers below say which characters are outside ASCII and show the value in ASCII
(ADR-0069).
"""

from __future__ import annotations

import unicodedata
from typing import Final, TextIO

from portun.labels import Label

KEEP_LAYOUT: Final = "\n\t"
"""Characters ``print`` keeps: line breaks and tabs only change layout."""


def escape(text: str, *, keep: str = KEEP_LAYOUT) -> str:
    """``text`` with every non-printable character escaped, except those in ``keep``."""
    if text.isprintable():
        return text
    return "".join(ch if ch.isprintable() or ch in keep else repr(ch)[1:-1] for ch in text)


def outside_ascii(text: str) -> list[str]:
    """The distinct characters of ``text`` outside ASCII, in the order they first appear."""
    if text.isascii():
        return []
    return list(dict.fromkeys(ch for ch in text if ord(ch) > 127))


def code_point(ch: str) -> str:
    """``U+0430``: the code point of ``ch``."""
    return f"U+{ord(ch):04X}"


def character_name(ch: str) -> str | None:
    """``CYRILLIC SMALL LETTER A``: the Unicode name of ``ch``, or ``None`` when Unicode has
    no name for it (an unassigned or private-use code point, a control character)."""
    return unicodedata.name(ch, None)


def describe_character(ch: str) -> str:
    """``U+0430 CYRILLIC SMALL LETTER A``: the code point and the Unicode name of ``ch``, or
    the code point alone when Unicode has no name for it."""
    name = character_name(ch)
    return f"{code_point(ch)} {name}" if name else code_point(ch)


def ascii_form(text: str) -> str:
    """``text`` in printable ASCII only: every other character as a backslash escape, so
    that two texts that look the same and are not the same are written differently."""
    return escape(text, keep="").encode("ascii", "backslashreplace").decode("ascii")


def is_terminal(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def untrusted_text(text: str, label: Label, stream: TextIO, mark: bool | None) -> str:
    """Quote each line independently of escaping (ADR-0106).

    An injected newline must not create an unmarked status line. An explicit opt-out
    changes only the margin. Preserve the layout of a plain pipe, including tabs.
    """
    tty = is_terminal(stream)
    marked = tty if mark is None else mark
    shown = escape(text, keep="\n" if tty or marked else KEEP_LAYOUT)
    if not tty and not marked:
        return shown
    encoding = getattr(stream, "encoding", None) or "utf-8"
    if marked:
        bar = "│"
        try:
            bar.encode(encoding)
        except UnicodeEncodeError:
            bar = "|"
        names = ", ".join(sorted({escape(ref.name, keep="") for ref in label.provenance}))
        source = f"from {names}" if names else "untrusted"
        shown = f"{bar} [{source}] " + shown.replace("\n", f"\n{bar} ")
    try:
        shown.encode(encoding)
    except UnicodeEncodeError:
        return shown.encode(encoding, "backslashreplace").decode(encoding)
    return shown
