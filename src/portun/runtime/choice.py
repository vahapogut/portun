"""Limits and validation shared by every route through human.choose (ADR-0102)."""

from __future__ import annotations

import unicodedata
from typing import Final

MAX_OPTIONS: Final = 100
MAX_TEXT: Final = 4096
MAX_TOTAL: Final = 16384
MENU_LIMIT: Final = (
    f"the menu needs 1 to {MAX_OPTIONS} options, at most {MAX_TEXT} characters each "
    f"and {MAX_TOTAL} in total"
)
INVALID_CHOICE: Final = "the answer is not a valid choice for this menu"


def fits_menu(options: list[str]) -> bool:
    """Display every row in full or refuse the whole request."""
    return (
        1 <= len(options) <= MAX_OPTIONS
        and all(len(item) <= MAX_TEXT for item in options)
        and sum(map(len, options)) <= MAX_TOTAL
    )


def visible(value: object) -> bool:
    """Control, formatting and invisible text cannot enter a trusted answer.

    Python considers variation selectors, combining marks, Hangul fillers and the
    blank Braille pattern printable. Reject these too, without rewriting the answer.
    """
    return (
        type(value) is str
        and 0 < len(value) <= MAX_TEXT
        and bool(value.strip())
        and value.isprintable()
        and all(
            not unicodedata.category(ch).startswith("M")
            and ch not in "\u115f\u1160\u2800\u3164\uffa0"
            for ch in value
        )
    )
