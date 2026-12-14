"""``portun fmt``: a conservative formatter (ADR-0063).

It changes layout only: indentation (four spaces per block), the spaces between tokens, blank
lines, the two spaces before an inline comment, trailing whitespace and the final newline. It
keeps every comment, every line break inside a statement (continuation lines keep their
indentation relative to the statement) and the exact text of every literal, so a string is
never touched. It does not wrap long lines.

A formatter must never change what a program does, so the result is parsed again and compared
with the original syntax tree (positions aside), and formatting it again must not change it.
If either check fails the file is left alone: :class:`FormatterError`.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from portun import ast as A
from portun.lexer import KEYWORDS, Lexer, Token
from portun.lexer import TokenKind as T
from portun.parser import parse
from portun.source import Source

INDENT = "    "
_OPENING = ("(", "[", "{")
_CLOSING = (")", "]", "}")
_STRUCTURE = (T.NEWLINE, T.INDENT, T.DEDENT, T.EOF)
_ATOM_KEYWORDS = ("True", "False", "None")


class FormatterError(Exception):
    """The formatted text would not be the same program; the file must stay as it is."""


@dataclass(slots=True)
class _Line:
    """One logical line: its tokens, its block level and the context for comments before it."""

    tokens: list[Token]
    level: int
    stack: list[int]
    """Original indentation widths of the blocks around the comments before this line."""
    block_start: bool
    """The first line of a block: no blank line between it and its header."""


def format_source(source: Source) -> str:
    """Return the formatted text of ``source`` (raises :class:`PortunSyntaxError` or
    :class:`FormatterError`)."""
    module = parse(source)
    text = _format(source)
    formatted = Source(text, path=source.path)
    if _dump(parse(formatted)) != _dump(module) or _format(formatted) != text:
        raise FormatterError(
            f"formatting {source.path} would change the program, so it was left unchanged "
            "(please report this as a bug)"
        )
    return text


def same_program(a: Source, b: Source) -> bool:
    """Whether two sources parse to the same syntax tree, positions aside."""
    return _dump(parse(a)) == _dump(parse(b))


def _dump(value: object) -> object:
    if isinstance(value, A.Node):
        return (
            type(value).__name__,
            tuple(
                (f.name, _dump(getattr(value, f.name)))
                for f in dataclasses.fields(value)
                if not f.name.endswith("span")
            ),
        )
    if isinstance(value, list):
        return tuple(_dump(item) for item in value)
    return (type(value).__name__, value)


def _format(source: Source) -> str:
    tokens = list(Lexer(source).tokens())
    return _Printer(source, tokens).run()


def _logical_lines(tokens: list[Token]) -> tuple[list[_Line], list[int]]:
    lines: list[_Line] = []
    stack = [0]
    previous = [0]
    current: list[Token] = []
    block_start = False
    for tok in tokens:
        if tok.kind is T.INDENT:
            stack.append(len(tok.text))
            block_start = True
        elif tok.kind is T.DEDENT:
            stack.pop()
        elif tok.kind is T.NEWLINE or tok.kind is T.EOF:
            if current:
                lines[-1].tokens = current
                previous = list(stack)
                current = []
        else:
            if not current:
                around = previous if len(previous) > len(stack) else stack
                lines.append(_Line([], len(stack) - 1, list(around), block_start))
                block_start = False
            current.append(tok)
    return lines, previous


class _Printer:
    def __init__(self, source: Source, tokens: list[Token]) -> None:
        self.source = source
        self.tokens = tokens
        self.comments = self._find_comments()
        self.out: list[str] = []
        self.blanks = 0
        self.emitted = False

    # ------------------------------------------------------------------ comments

    def _find_comments(self) -> dict[int, tuple[int, str]]:
        """Comments by line: (0-based column, text without trailing spaces). The lexer drops
        them, so they are found after the last token that ends on a line."""
        code_end: dict[int, int] = {}
        no_comment: set[int] = set()
        for tok in self.tokens:
            if tok.kind in _STRUCTURE:
                continue
            span = tok.span
            if span.end_line != span.line:  # a string over several lines
                no_comment.update(range(span.line, span.end_line))
            code_end[span.end_line] = max(code_end.get(span.end_line, 0), span.end_col - 1)
        found: dict[int, tuple[int, str]] = {}
        for number in range(1, self.source.line_count + 1):
            if number in no_comment:
                continue
            text = self.source.line_text(number)
            col = text.find("#", code_end.get(number, 0))
            if col >= 0:
                found[number] = (col, text[col:].rstrip())
        self.code_lines = set(code_end) | no_comment
        return found

    # ------------------------------------------------------------------ output

    def _emit(self, text: str, level: int, *, block_start: bool = False) -> None:
        """One output line, after the blank lines kept before it."""
        if self.emitted and not block_start:
            self.out.extend([""] * min(self.blanks, 2 if level == 0 else 1))
        self.blanks = 0
        self.out.append(text)
        self.emitted = True

    def _gap(self, first: int, last: int, stack: list[int], block_start: bool) -> bool:
        """Blank and comment lines between two statements. Returns whether the next line still
        starts its block (no comment was printed before it)."""
        for number in range(first, last + 1):
            comment = self.comments.get(number)
            if comment is None or number in self.code_lines:
                if not self.source.line_text(number).strip():
                    self.blanks += 1
                continue
            col, text = comment
            depth = max(i for i, width in enumerate(stack) if width <= col)
            self._emit(INDENT * depth + text, depth, block_start=block_start)
            block_start = False
        if block_start:
            self.blanks = 0
        return block_start

    def run(self) -> str:
        lines, final_stack = _logical_lines(self.tokens)
        last_line = 0
        for line in lines:
            first = line.tokens[0]
            starts = self._gap(last_line + 1, first.span.line - 1, line.stack, line.block_start)
            last_line = self._statement(line, starts)
        self._gap(last_line + 1, self.source.line_count, final_stack, False)
        return "".join(f"{text}\n" for text in self.out)

    # ------------------------------------------------------------------ statements

    def _text(self, tok: Token) -> str:
        span = tok.span
        if span.line == span.end_line:
            return self.source.line_text(span.line)[span.col - 1 : span.end_col - 1]
        parts = [self.source.line_text(span.line)[span.col - 1 :]]
        parts += [self.source.line_text(n) for n in range(span.line + 1, span.end_line)]
        parts.append(self.source.line_text(span.end_line)[: span.end_col - 1])
        return "\n".join(parts)

    def _trailing(self, line: int) -> str:
        comment = self.comments.get(line)
        return f"  {comment[1]}" if comment is not None else ""

    def _statement(self, line: _Line, block_start: bool) -> int:
        """Print one logical line; return the last source line it used."""
        indent = INDENT * line.level
        base = line.tokens[0].span.col - 1
        text = indent
        brackets: list[list[object]] = []  # [opening bracket, annotation seen at this level]
        unary: set[int] = set()
        prev: Token | None = None
        first_output = True
        for index, tok in enumerate(line.tokens):
            if prev is not None:
                if tok.span.line > prev.span.end_line:
                    text += self._trailing(prev.span.end_line)
                    if not brackets:
                        text += " \\"
                    self._emit(text, line.level, block_start=block_start and first_output)
                    first_output = False
                    for number in range(prev.span.end_line + 1, tok.span.line):
                        comment = self.comments.get(number)
                        if comment is not None and number not in self.code_lines:
                            col = max(len(indent), comment[0] - base + len(indent))
                            self.out.append(" " * col + comment[1])
                    self.blanks = 0
                    text = " " * max(len(indent), tok.span.col - 1 - base + len(indent))
                else:
                    text += _space(prev, tok, brackets, unary, index == 1)
            text += self._text(tok)
            if tok.kind is T.OP:
                _track(tok, prev, brackets, unary)
            prev = tok
        if prev is None:  # pragma: no cover - a logical line always has a token
            return 0
        text += self._trailing(prev.span.end_line)
        self._emit(text, line.level, block_start=block_start and first_output)
        return prev.span.end_line


def _track(tok: Token, prev: Token | None, brackets: list[list[object]], unary: set[int]) -> None:
    """Bracket nesting, parameter annotations and unary operators seen so far."""
    text = tok.text
    if text in _OPENING:
        brackets.append([text, False])
    elif text in _CLOSING:
        if brackets:
            brackets.pop()
    elif text == ":" and brackets and brackets[-1][0] == "(":
        brackets[-1][1] = True
    elif text == "," and brackets:
        brackets[-1][1] = False
    elif text in ("-", "+") and _starts_operand(prev):
        unary.add(id(tok))


def _starts_operand(prev: Token | None) -> bool:
    """Whether a ``-`` or ``+`` after ``prev`` is a sign rather than a binary operator."""
    if prev is None:
        return True
    if prev.kind is T.OP:
        return prev.text not in _CLOSING
    if prev.kind is T.NAME:
        return prev.text in KEYWORDS and prev.text not in _ATOM_KEYWORDS
    return False


def _space(
    prev: Token, tok: Token, brackets: list[list[object]], unary: set[int], second: bool
) -> str:
    """The spaces between two tokens on the same line."""
    p = prev.text if prev.kind is T.OP else None
    t = tok.text if tok.kind is T.OP else None
    if p in _OPENING or t in _CLOSING or t in (",", ";", ":"):
        return ""
    if p in (",", ";"):
        return " "
    if p == ":":
        return "" if brackets and brackets[-1][0] == "[" else " "
    if t == ".":
        return " " if prev.kind is T.NUMBER else ""  # `1 .real` is not `1.real`
    if p == "." or (p == "@" and second):
        return ""
    if t == "=" or p == "=":
        keyword = brackets and brackets[-1][0] == "(" and not brackets[-1][1]
        return "" if keyword else " "
    if p is not None and id(prev) in unary:
        return ""
    if t in ("(", "["):
        if prev.kind in (T.NUMBER, T.STRING, T.FSTRING) or p in _CLOSING:
            return ""
        if prev.kind is T.NAME and (prev.text not in KEYWORDS or prev.text in _ATOM_KEYWORDS):
            return ""
    return " "
