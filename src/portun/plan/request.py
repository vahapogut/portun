"""The request of a plan, and what "word for word in the request" means (ADR-0092).

Rule 5 of ADR-0084 lets a generated plan pass a constant to a destination, a trusted
parameter or a dangerous sink only if, among other things, the person wrote it in the
request. A substring test would accept ``100`` in ``1000`` and ``bob@example.com`` in
``bob@example.com.evil.org``, so a constant must cover whole tokens: it starts where a token
starts and ends where a token ends. The comparison is exact (case, every code point and
every space), so the Cyrillic copy of an address never matches.

The checker and the runtime both ask :meth:`Request.mentions` and :meth:`Request.has_number`,
so they cannot read the request differently (I8).

The rule looks at whether a value is in the request, never at what the request says about it:
"never write to eve@evil.example" names that address as much as "write to eve@evil.example"
does. So the summary a person approves shows, for every value of the request, each sentence
it is in, with the value marked (:meth:`Request.excerpts`, ADR-0097). The places are the ones
the rule matched, found by the same token boundaries.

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

EXCERPT_WIDTH: Final = 80
"""The most characters of a sentence shown around a value: more is cut at words, marked ``...``."""
MARK_OPEN: Final = "\u00ab"
MARK_CLOSE: Final = "\u00bb"
"""The marks around the value in an excerpt."""
_SENTENCE_END: Final = frozenset(".!?")

_KEY = object()


class RequestError(Exception):
    """A request that cannot be used; ``str()`` is the message for the person."""


class Request:
    """The text a person asked for, and where it came from (``the command line`` or
    ``the file <path>``)."""

    __slots__ = ("_number_spans", "_numbers", "_text", "ends", "origin", "starts")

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
        self._number_spans = _number_tokens(text)
        self._numbers = frozenset(number for _, _, number in self._number_spans)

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
        return bool(self._text_spans(value))

    def has_number(self, value: object) -> bool:
        """Whether the request has a number token equal to ``value`` (ADR-0092, 2)."""
        number = _decimal(value)
        return number is not None and number in self._numbers

    def spans(self, value: object) -> tuple[tuple[int, int], ...]:
        """Every place where ``value`` is in the request by the rule of ADR-0092: the runs of
        whole tokens that are the text ``value``, or the number tokens equal to the number
        ``value``. Nothing for any other value."""
        if type(value) is str:
            return self._text_spans(value) if value else ()
        number = _decimal(value)
        if number is None:
            return ()
        return tuple((start, end) for start, end, found in self._number_spans if found == number)

    def excerpts(self, value: object) -> tuple[str, ...]:
        """The sentence around every place of ``value`` in the request, with the value marked
        (ADR-0097). The text is as the request has it: escape it before it is shown."""
        return tuple(_excerpt(self._text, start, end) for start, end in self.spans(value))

    def _text_spans(self, value: str) -> tuple[tuple[int, int], ...]:
        text = self._text
        found: list[tuple[int, int]] = []
        start = text.find(value)
        while start != -1:
            if start in self.starts and start + len(value) in self.ends:
                found.append((start, start + len(value)))
            start = text.find(value, start + 1)
        return tuple(found)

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


def _decimal(value: object) -> Decimal | None:
    """``value`` as a number of the request can be: an ``int`` or a finite ``float``; never a
    ``bool``."""
    if type(value) is int:
        return Decimal(value)
    if type(value) is float and math.isfinite(value):
        return Decimal(repr(value))
    return None


def _excerpt(text: str, start: int, end: int) -> str:
    """The sentence of ``text`` around ``text[start:end]``, with that part marked. A sentence
    ends at ``.``, ``!`` or ``?`` before a space, or at the end of a line. A sentence longer
    than :data:`EXCERPT_WIDTH` is cut at words around the value, and ``...`` stands for every
    part of the request that is not shown."""
    first = _sentence_start(text, start)
    last = _sentence_end(text, end)
    if last - first > EXCERPT_WIDTH:
        budget = EXCERPT_WIDTH - (end - start)
        if budget <= 0:
            first, last = start, end
        else:
            right = min(last - end, budget - budget // 2)
            left = min(start - first, budget - right)
            right = min(last - end, budget - left)
            cut_first, cut_last = start - left, end + right
            if cut_first > first and not text[cut_first - 1].isspace():
                space = next((i for i in range(cut_first, start) if text[i].isspace()), None)
                cut_first = start if space is None else space + 1
            if cut_last < last and not text[cut_last].isspace():
                space = next(
                    (i for i in range(cut_last - 1, end - 1, -1) if text[i].isspace()), None
                )
                cut_last = end if space is None else space
            first, last = cut_first, cut_last
    shown = f"{text[first:start]}{MARK_OPEN}{text[start:end]}{MARK_CLOSE}{text[end:last]}".strip()
    if text[:first].strip():
        shown = "..." + shown
    if text[last:].strip():
        shown += " ..." if shown[-1] in _SENTENCE_END else "..."
    return shown


def _sentence_start(text: str, start: int) -> int:
    first = 0
    for i in range(start - 1, -1, -1):
        if text[i] == "\n" or (text[i] in _SENTENCE_END and text[i + 1].isspace()):
            first = i + 1
            break
    while first < start and text[first].isspace():
        first += 1
    return first


def _sentence_end(text: str, end: int) -> int:
    for j in range(end, len(text)):
        if text[j] == "\n":
            return j
        if text[j] in _SENTENCE_END and (j + 1 == len(text) or text[j + 1].isspace()):
            return j + 1
    return len(text)


def _number_tokens(text: str) -> tuple[tuple[int, int, Decimal], ...]:
    """The number tokens of ``text`` (ADR-0092, 2), each with where it is and its value:
    digits with at most one decimal point, with nothing glued to them, and a sign only where
    a sign can stand."""
    found: list[tuple[int, int, Decimal]] = []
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
            found.append((start - len(sign), end, Decimal(sign + match.group())))
        except InvalidOperation:
            continue
    return tuple(found)
