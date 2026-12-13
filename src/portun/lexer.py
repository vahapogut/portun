"""Lexer: turns Portun source text into tokens with precise positions.

Python-like layout rules: indentation produces ``INDENT``/``DEDENT`` tokens, a logical line
ends with ``NEWLINE``, and newlines inside brackets or after a backslash are ignored.
Tabs in indentation are rejected (ADR-0018), invalid escape sequences are errors, and
f-string fields are kept as source text with their position so that the parser can parse
them with exact columns.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import Final

from portun.diagnostics import Diagnostic
from portun.errors import PortunSyntaxError
from portun.source import Source, Span


class TokenKind(Enum):
    NAME = "name"
    NUMBER = "number"
    STRING = "string"
    FSTRING = "f-string"
    OP = "operator"
    NEWLINE = "newline"
    INDENT = "indent"
    DEDENT = "dedent"
    EOF = "end of file"


@dataclass(frozen=True, slots=True)
class FStringText:
    """A literal piece of an f-string (escapes and doubled braces already decoded)."""

    text: str


@dataclass(frozen=True, slots=True)
class FStringField:
    """A ``{expression!conversion:spec}`` field of an f-string."""

    source: str
    line: int
    col: int
    conversion: str | None
    spec: str | None
    span: Span


FStringPart = FStringText | FStringField


@dataclass(frozen=True, slots=True)
class Token:
    kind: TokenKind
    text: str
    span: Span
    value: object = None


MAX_DECIMAL_DIGITS: Final = 4300
"""Longest decimal integer literal: the default limit of Python's ``int(str)``."""

KEYWORDS = frozenset(
    [
        "False",
        "None",
        "True",
        "and",
        "as",
        "assert",
        "async",
        "await",
        "break",
        "class",
        "continue",
        "def",
        "del",
        "elif",
        "else",
        "except",
        "finally",
        "for",
        "from",
        "global",
        "if",
        "import",
        "in",
        "is",
        "lambda",
        "nonlocal",
        "not",
        "or",
        "pass",
        "raise",
        "return",
        "try",
        "while",
        "with",
        "yield",
    ]
)
"""Python's hard keywords: none of them can be used as a name in Portun."""

_OPERATORS = sorted(
    [
        *("**=", "//=", ">>=", "<<=", "..."),
        *("**", "//", "==", "!=", "<=", ">=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^="),
        *("->", "<<", ">>", ":="),
        *"+-*/%<>=()[]{},:.;@&|^~",
    ],
    key=len,
    reverse=True,
)
_OPENING = {"(": ")", "[": "]", "{": "}"}
_CLOSING = {")": "(", "]": "[", "}": "{"}

_IDENTIFIER = re.compile(r"[^\W\d]\w*")
_NUMBER = re.compile(
    r"""
      0[xX](?:_?[0-9a-fA-F])+
    | 0[oO](?:_?[0-7])+
    | 0[bB](?:_?[01])+
    | (?:\d(?:_?\d)*)?\.\d(?:_?\d)*(?:[eE][+-]?\d(?:_?\d)*)?
    | \d(?:_?\d)*\.(?:[eE][+-]?\d(?:_?\d)*)?
    | \d(?:_?\d)*[eE][+-]?\d(?:_?\d)*
    | \d(?:_?\d)*
    """,
    re.VERBOSE,
)
_SIMPLE_ESCAPES = {
    "\\": "\\",
    "'": "'",
    '"': '"',
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}
_HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}
_STRING_PREFIXES = frozenset({"r", "f", "rf", "fr", "u"})
_BYTES_PREFIXES = frozenset({"b", "br", "rb"})


class _Positions:
    """Maps offsets in a piece of text to (line, col) in the original source."""

    def __init__(self, text: str, base_line: int, base_col: int) -> None:
        self._starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self._base_line = base_line
        self._base_col = base_col

    def at(self, offset: int) -> tuple[int, int]:
        index = bisect_right(self._starts, offset) - 1
        col = offset - self._starts[index] + 1
        if index == 0:
            col += self._base_col - 1
        return self._base_line + index, col

    def span(self, start: int, end: int) -> Span:
        line, col = self.at(start)
        end_line, end_col = self.at(end)
        return Span(line, col, end_line, end_col)


class Lexer:
    """Tokenizer for one source file or, in expression mode, for one f-string field."""

    def __init__(
        self,
        source: Source,
        *,
        text: str | None = None,
        base_line: int = 1,
        base_col: int = 1,
        expression_mode: bool = False,
    ) -> None:
        self.source = source
        self.text = source.text if text is None else text
        self.expression_mode = expression_mode
        self.pos = _Positions(self.text, base_line, base_col)

    # ------------------------------------------------------------------ errors

    def _error(
        self, code: str, message: str, start: int, end: int, help: list[str] | None = None
    ) -> PortunSyntaxError:
        diag = Diagnostic(
            code=code,
            message=message,
            file=self.source.path,
            span=self.pos.span(start, max(end, start + 1)),
            help=help or [],
        )
        return PortunSyntaxError(diag)

    # ------------------------------------------------------------------ main loop

    def tokens(self) -> Iterator[Token]:
        text = self.text
        n = len(text)
        i = 0
        indents = [0]
        brackets: list[tuple[str, int]] = []
        at_line_start = not self.expression_mode
        line_has_tokens = False

        while True:
            if at_line_start:
                j = i
                while j < n and text[j] in " \t\f":
                    if text[j] == "\t":
                        message = "indentation contains a tab; use spaces"
                        raise self._error("E105", message, j, j + 1)
                    j += 1
                if j >= n:
                    i = j
                    break
                if text[j] == "\n":
                    i = j + 1
                    continue
                if text[j] == "#":
                    i = text.find("\n", j)
                    i = n if i < 0 else i + 1
                    continue
                width = text.count(" ", i, j)
                if width > indents[-1]:
                    indents.append(width)
                    yield Token(TokenKind.INDENT, text[i:j], self.pos.span(i, j))
                elif width < indents[-1]:
                    while width < indents[-1]:
                        indents.pop()
                        yield Token(TokenKind.DEDENT, "", self.pos.span(j, j))
                    if width != indents[-1]:
                        raise self._error(
                            "E105", "unindent does not match any outer indentation level", i, j
                        )
                i = j
                at_line_start = False

            if i >= n:
                break
            c = text[i]

            if c == "\n":
                if brackets or self.expression_mode:
                    i += 1
                    continue
                if line_has_tokens:
                    yield Token(TokenKind.NEWLINE, "\n", self.pos.span(i, i + 1))
                i += 1
                at_line_start = True
                line_has_tokens = False
                continue
            if c in " \t\f":
                i += 1
                continue
            if c == "#":
                end = text.find("\n", i)
                i = n if end < 0 else end
                continue
            if c == "\\":
                if i + 1 < n and text[i + 1] == "\n":
                    i += 2
                    continue
                raise self._error(
                    "E101", "unexpected character after line continuation character", i, i + 1
                )

            line_has_tokens = True

            if c.isdigit() or (c == "." and i + 1 < n and text[i + 1].isdigit()):
                token, i = self._number(i)
                yield token
                continue

            ident = _IDENTIFIER.match(text, i)
            if ident:
                word = ident.group()
                end = ident.end()
                if end < n and text[end] in "'\"":
                    if word.lower() in _BYTES_PREFIXES:
                        raise self._error(
                            "E113", "bytes literals are not supported in Portun", i, end + 1
                        )
                    if word.lower() in _STRING_PREFIXES:
                        token, i = self._string(i, end, word.lower())
                        yield token
                        continue
                yield Token(TokenKind.NAME, word, self.pos.span(i, end))
                i = end
                continue

            if c in "'\"":
                token, i = self._string(i, i, "")
                yield token
                continue

            op = next((o for o in _OPERATORS if text.startswith(o, i)), None)
            if op is None:
                raise self._error("E101", f"invalid character {c!r} (U+{ord(c):04X})", i, i + 1)
            if op in _OPENING:
                brackets.append((op, i))
            elif op in _CLOSING:
                if not brackets:
                    raise self._error("E106", f"unmatched {op!r}", i, i + 1)
                opener, _ = brackets.pop()
                if _OPENING[opener] != op:
                    raise self._error(
                        "E106", f"closing {op!r} does not match opening {opener!r}", i, i + 1
                    )
            yield Token(TokenKind.OP, op, self.pos.span(i, i + len(op)))
            i += len(op)

        if brackets:
            opener, where = brackets[-1]
            raise self._error("E106", f"{opener!r} was never closed", where, where + 1)
        if line_has_tokens and not self.expression_mode:
            yield Token(TokenKind.NEWLINE, "", self.pos.span(n, n))
        if not self.expression_mode:
            for _ in indents[1:]:
                yield Token(TokenKind.DEDENT, "", self.pos.span(n, n))
        yield Token(TokenKind.EOF, "", self.pos.span(n, n))

    # ------------------------------------------------------------------ numbers

    def _number(self, i: int) -> tuple[Token, int]:
        text = self.text
        match = _NUMBER.match(text, i)
        end = match.end() if match else i
        tail = end
        while tail < len(text) and (text[tail].isalnum() or text[tail] == "_"):
            tail += 1
        literal = text[i:tail]
        if match is None or tail != end:
            raise self._error("E104", f"invalid number literal {literal!r}", i, tail)
        clean = literal.replace("_", "")
        if clean[:2].lower() in ("0x", "0o", "0b"):
            value: int | float = int(clean, 0)
        elif any(ch in clean for ch in ".eE"):
            value = float(clean)
        else:
            if len(clean) > 1 and clean[0] == "0" and clean.strip("0"):
                raise self._error(
                    "E104",
                    "leading zeros in decimal integer literals are not permitted",
                    i,
                    end,
                    help=["write the number without leading zeros, or use 0o for octal"],
                )
            try:
                if len(clean) > MAX_DECIMAL_DIGITS:
                    raise ValueError(clean)
                value = int(clean)
            except ValueError:  # Python's own limit on decimal conversions (CVE-2020-10735)
                raise self._error(
                    "E104",
                    f"integer literal has too many digits (at most {MAX_DECIMAL_DIGITS})",
                    i,
                    end,
                    help=["compute large numbers instead, for example 10 ** 5000"],
                ) from None
        return Token(TokenKind.NUMBER, literal, self.pos.span(i, end), value), end

    # ------------------------------------------------------------------ strings

    def _string(self, start: int, quote_at: int, prefix: str) -> tuple[Token, int]:
        """Lex a string or f-string whose opening quote is at ``quote_at``."""
        text = self.text
        n = len(text)
        raw = "r" in prefix
        is_f = "f" in prefix
        q = text[quote_at]
        triple = text.startswith(q * 3, quote_at)
        delim = q * 3 if triple else q
        k = quote_at + len(delim)
        literal: list[str] = []
        parts: list[FStringPart] = []

        def unterminated(at: int) -> PortunSyntaxError:
            if triple:
                return self._error(
                    "E102", "unterminated triple-quoted string literal", start, quote_at + 3
                )
            return self._error("E102", "unterminated string literal", start, at)

        while True:
            if k >= n:
                raise unterminated(n)
            ch = text[k]
            if text.startswith(delim, k):
                k += len(delim)
                break
            if ch == "\n" and not triple:
                raise unterminated(k)
            if ch == "\\":
                if raw:
                    literal.append(text[k : k + 2])
                    k += 2
                else:
                    decoded, k = self._escape(k)
                    literal.append(decoded)
                continue
            if is_f and ch == "{":
                if text.startswith("{{", k):
                    literal.append("{")
                    k += 2
                    continue
                if literal:
                    parts.append(FStringText("".join(literal)))
                    literal = []
                field, k = self._fstring_field(k, delim)
                parts.append(field)
                continue
            if is_f and ch == "}":
                if text.startswith("}}", k):
                    literal.append("}")
                    k += 2
                    continue
                raise self._error("E115", "f-string: single '}' is not allowed", k, k + 1)
            literal.append(ch)
            k += 1

        span = self.pos.span(start, k)
        if is_f:
            if literal:
                parts.append(FStringText("".join(literal)))
            return Token(TokenKind.FSTRING, text[start:k], span, tuple(parts)), k
        return Token(TokenKind.STRING, text[start:k], span, "".join(literal)), k

    def _escape(self, k: int) -> tuple[str, int]:
        """Decode the escape sequence starting with the backslash at ``k``."""
        text = self.text
        if k + 1 >= len(text):
            return "\\", k + 1
        e = text[k + 1]
        if e == "\n":
            return "", k + 2
        if e in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[e], k + 2
        if e in "01234567":
            end = k + 2
            while end < len(text) and end < k + 4 and text[end] in "01234567":
                end += 1
            return chr(int(text[k + 1 : end], 8)), end
        if e in _HEX_ESCAPES:
            digits = text[k + 2 : k + 2 + _HEX_ESCAPES[e]]
            is_hex = all(d in "0123456789abcdefABCDEF" for d in digits)
            if len(digits) == _HEX_ESCAPES[e] and is_hex:
                code = int(digits, 16)
                if code <= 0x10FFFF:
                    return chr(code), k + 2 + len(digits)
            raise self._error("E103", f"invalid escape sequence '\\{e}{digits}'", k, k + 2)
        if e == "N" and text.startswith("{", k + 2):
            close = text.find("}", k + 3)
            if close > 0:
                try:
                    return unicodedata.lookup(text[k + 3 : close]), close + 1
                except KeyError:
                    pass
            raise self._error("E103", "invalid \\N{...} escape sequence", k, k + 2)
        raise self._error(
            "E103",
            f"invalid escape sequence '\\{e}'",
            k,
            k + 2,
            help=[f"write '\\\\{e}' for a backslash, or use a raw string: r\"...\""],
        )

    def _fstring_field(self, k: int, delim: str) -> tuple[FStringField, int]:
        """Lex ``{expr!c:spec}`` starting at the ``{`` at offset ``k``."""
        text = self.text
        n = len(text)
        start = k + 1
        j = start
        depth = 0
        conversion_at = spec_at = -1
        while True:
            if j >= n or text.startswith(delim, j) or (text[j] == "\n" and len(delim) == 1):
                raise self._error("E115", "f-string: expecting '}'", k, k + 1)
            ch = text[j]
            if spec_at >= 0:
                if ch == "{":
                    message = "f-string: nested fields in format specs are not supported"
                    raise self._error("E115", message, j, j + 1)
                if ch == "}":
                    break
                j += 1
                continue
            if ch in "'\"":
                j = self._skip_nested_string(j, k)
                continue
            if ch in "([{":
                depth += 1
            elif ch in ")]}" and depth > 0:
                depth -= 1
            elif depth == 0 and ch == "}":
                break
            elif depth == 0 and ch == "!" and not text.startswith("!=", j):
                conversion_at = j
            elif depth == 0 and ch == ":":
                spec_at = j
            j += 1

        expr_end = min(x for x in (conversion_at, spec_at, j) if x >= 0)
        expression = text[start:expr_end]
        if not expression.strip():
            raise self._error("E115", "f-string: empty expression not allowed", k, j + 1)
        conversion: str | None = None
        if conversion_at >= 0:
            conv_end = spec_at if spec_at >= 0 else j
            conversion = text[conversion_at + 1 : conv_end]
            if conversion not in ("r", "s"):
                raise self._error(
                    "E115",
                    f"f-string: invalid conversion character {conversion!r}: expected 's' or 'r'",
                    conversion_at,
                    conv_end,
                )
        spec = text[spec_at + 1 : j] if spec_at >= 0 else None
        line, col = self.pos.at(start)
        field = FStringField(expression, line, col, conversion, spec, self.pos.span(k, j + 1))
        return field, j + 1

    def _skip_nested_string(self, j: int, field_start: int) -> int:
        """Skip a string literal inside an f-string field; return the offset after it."""
        text = self.text
        q = text[j]
        j += 1
        while j < len(text) and text[j] != "\n":
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == q:
                return j + 1
            j += 1
        raise self._error("E115", "f-string: expecting '}'", field_start, field_start + 1)


def tokenize(source: Source) -> list[Token]:
    """Tokenize a whole source file (raises :class:`PortunSyntaxError` on the first error)."""
    return list(Lexer(source).tokens())
