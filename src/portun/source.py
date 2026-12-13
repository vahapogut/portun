"""Source files and positions.

Every diagnostic points at a :class:`Span` inside a :class:`Source`. Conventions
(docs/DECISIONS.md, ADR-0018): lines and columns are 1-based, ``end_col`` is exclusive,
columns count Unicode code points, and line endings are normalized to ``\\n`` so positions
are identical on every platform.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePath


@dataclass(frozen=True, slots=True)
class Span:
    """A region of source text: from (line, col) up to, but not including, (end_line, end_col)."""

    line: int
    col: int
    end_line: int
    end_col: int

    def to(self, other: Span) -> Span:
        """Return the span from the start of ``self`` to the end of ``other``."""
        return Span(self.line, self.col, other.end_line, other.end_col)

    def start_point(self) -> Span:
        """A one-character span at the start of ``self``."""
        return Span(self.line, self.col, self.line, self.col + 1)

    def end_point(self) -> Span:
        """A one-character span just after the end of ``self`` (for "expected X" errors)."""
        return Span(self.end_line, self.end_col, self.end_line, self.end_col + 1)


def display_path(path: str | PurePath) -> str:
    """Show a path with ``/`` separators so diagnostics match on every platform."""
    return str(path).replace("\\", "/")


class Source:
    """The text of one Portun file, with line endings normalized to ``\\n``."""

    __slots__ = ("_lines", "path", "text")

    def __init__(self, text: str, path: str | PurePath = "<string>") -> None:
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.path = display_path(path)
        self._lines = self.text.split("\n")

    @classmethod
    def from_file(cls, path: str | Path) -> Source:
        """Read a UTF-8 file (a leading byte-order mark is ignored)."""
        text = Path(path).read_text(encoding="utf-8-sig")
        return cls(text, path)

    def line_text(self, line: int) -> str:
        """Return the text of a 1-based line without its newline, or ``""`` if out of range."""
        if 1 <= line <= len(self._lines):
            return self._lines[line - 1]
        return ""

    @property
    def line_count(self) -> int:
        return len(self._lines)
