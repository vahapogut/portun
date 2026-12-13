"""Escaping text before it reaches a terminal (SPEC §6.5).

Untrusted text can carry terminal control sequences: ANSI escapes that clear the screen or
rewrite earlier lines, a carriage return that overwrites a line, or bidirectional overrides
that make text read differently than it is stored. An attacker could use them to hide output
or to fake an approval prompt. :func:`escape` replaces every character that is not printable
with the escape sequence Python's ``repr`` would show, so the text stays readable and inert.
"""

from __future__ import annotations

from typing import Final

KEEP_LAYOUT: Final = "\n\t"
"""Characters ``print`` keeps: line breaks and tabs only change layout."""


def escape(text: str, *, keep: str = KEEP_LAYOUT) -> str:
    """``text`` with every non-printable character escaped, except those in ``keep``."""
    if text.isprintable():
        return text
    return "".join(ch if ch.isprintable() or ch in keep else repr(ch)[1:-1] for ch in text)
