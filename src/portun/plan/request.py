"""The request of a plan, and what "word for word in the request" means (ADR-0092).

Rule 5 of ADR-0084 lets a generated plan pass a constant to a destination, a trusted
parameter or a dangerous sink only if, among other things, the person wrote it in the
request. A substring test would accept ``100`` in ``1000`` and ``bob@example.com`` in
``bob@example.com.evil.org``, so a constant must cover whole tokens: it starts where a token
starts and ends where a token ends. The comparison is exact (case, every code point and
every space), so the Cyrillic copy of an address never matches.

The checker and the runtime both ask :meth:`Request.mentions` and :meth:`Request.has_number`,
so they cannot read the request differently (I8).

Security reasoning about where a request comes from: the command cannot know who wrote it.
Passing it, on the command line or in a file, is the person's claim that only they did
(like ``read_trusted_text``, ADR-0094). A request is never made from anything else: only
:meth:`Request.from_argument` and :meth:`Request.from_file` make one.
"""

from __future__ import annotations

import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

MAX_REQUEST_CHARS: Final = 20_000
"""The longest request: a request is what a person writes, not a document."""

OPENING: Final = frozenset("\"'`([{<\u00ab\u201c\u2018")
"""Characters that may stand in front of a token: quotes and opening brackets."""
CLOSING: Final = frozenset("\"'`)]}>\u00bb\u201d\u2019.,;:!?")
"""Characters that may follow a token: quotes, closing brackets and sentence punctuation."""

_TOKEN = re.compile(r"\S+")
_DIGITS = re.compile(r"\d+(?:\.\d+)?")
_WORD = re.compile(r"\w")
_ALLOWED_CONTROLS = frozenset("\t\n")
"""A carriage return alone is refused: on a terminal it would write over the request."""

_KEY = object()


class RequestError(Exception):
    """A request that cannot be used; ``str()`` is the message for the person."""


class Request:
    """The text a person asked for, and where it came from (``the command line`` or
    ``the file <path>``)."""

    __slots__ = ("_numbers", "_text", "ends", "origin", "starts")

    def __init__(self, text: str, origin: str, *, _key: object = None) -> None:
        if _key is not _KEY:
            raise TypeError("a Request is made with Request.from_argument or Request.from_file")
        self._text = text
        self.origin = origin
        starts: set[int] = set()
        ends: set[int] = set()
        for token in _TOKEN.finditer(text):
            start, end = token.start(), token.end()
            starts.add(start)
            ends.add(end)
            inner_start, inner_end = start, end
            while inner_start < end and text[inner_start] in OPENING:
                inner_start += 1
                starts.add(inner_start)
            while inner_end > inner_start and text[inner_end - 1] in CLOSING:
                inner_end -= 1
                ends.add(inner_end)
        self.starts = frozenset(starts)
        self.ends = frozenset(ends)
        self._numbers = _numbers(text)

    @property
    def text(self) -> str:
        return self._text

    @classmethod
    def from_argument(cls, text: str) -> Request:
        """The request as the person typed it on the command line."""
        if not isinstance(text, str):
            raise TypeError("the request is text")
        return cls(_valid(text), "the command line", _key=_KEY)

    @classmethod
    def from_file(cls, path: Path) -> Request:
        """The request in a file the person names. Read like ``read_trusted_text``: the
        person claims that only they wrote it."""
        shown = Path(path).as_posix()
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            raise RequestError(f"cannot read '{shown}': {exc.strerror or exc}") from None
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise RequestError(f"'{shown}' is not valid UTF-8") from None
        text = text.removeprefix("\ufeff").replace("\r\n", "\n")
        return cls(_valid(text), f"the file {shown}", _key=_KEY)

    def mentions(self, value: str) -> bool:
        """Whether the text ``value`` is a run of whole tokens of the request (ADR-0092, 1)."""
        if type(value) is not str or not value:
            return False
        text = self._text
        start = text.find(value)
        while start != -1:
            if start in self.starts and start + len(value) in self.ends:
                return True
            start = text.find(value, start + 1)
        return False

    def has_number(self, value: object) -> bool:
        """Whether the request has a number token equal to ``value`` (ADR-0092, 2)."""
        if type(value) is int:
            return Decimal(value) in self._numbers
        if type(value) is float and math.isfinite(value):
            return Decimal(repr(value)) in self._numbers
        return False

    def __repr__(self) -> str:
        return f"Request({self._text!r}, from {self.origin})"


def _valid(text: str) -> str:
    if len(text) > MAX_REQUEST_CHARS:
        raise RequestError(f"the request is longer than {MAX_REQUEST_CHARS} characters")
    if not text.strip():
        raise RequestError("the request is empty")
    for char in text:
        if char in _ALLOWED_CONTROLS:
            continue
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            # Escape sequences and format characters (such as right-to-left overrides) could
            # make the request look different on the terminal from what the planner reads.
            raise RequestError("the request has a control character")
    return text


def _numbers(text: str) -> frozenset[Decimal]:
    """The values of the number tokens of ``text`` (ADR-0092, 2): digits with at most one
    decimal point, with nothing glued to them, and a sign only where a sign can stand."""
    found: set[Decimal] = set()
    for match in _DIGITS.finditer(text):
        start, end = match.span()
        before = text[start - 1] if start > 0 else ""
        sign = ""
        if before in ("-", "+"):
            ahead = text[start - 2] if start > 1 else ""
            if not ahead or ahead.isspace() or ahead in "([{<":
                sign = before
        elif before and (before in ".," or _WORD.match(before)):
            continue  # `v2`, `,000`, `.5`
        after = text[end : end + 2]
        if after and _WORD.match(after[0]):
            continue  # `100EUR`
        if after[:1] in (".", ",") and len(after) == 2 and _WORD.match(after[1]):
            continue  # `1.2.3`, `1,000`
        try:
            found.add(Decimal(sign + match.group()))
        except InvalidOperation:
            continue
    return frozenset(found)
