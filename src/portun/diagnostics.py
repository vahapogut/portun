"""Diagnostics: error codes, the :class:`Diagnostic` record and its text rendering (SPEC §9).

The text format follows Rust's compiler output so that people and coding agents can locate
and fix problems quickly::

    error[E110]: expected ':' after if condition
     --> main.portun:2:9
      |
    2 | if x > 1
      |         ^ expected ':'
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from portun.source import Source, Span

ERROR_CODES: dict[str, str] = {
    # E1xx: syntax errors
    "E101": "invalid character",
    "E102": "unterminated string",
    "E103": "invalid escape sequence",
    "E104": "invalid number literal",
    "E105": "indentation error",
    "E106": "unbalanced brackets",
    "E110": "missing token",
    "E111": "invalid syntax",
    "E112": "invalid assignment target",
    "E113": "unsupported feature",
    "E114": "statement outside its block",
    "E115": "invalid f-string",
    "E116": "invalid call arguments",
    "E117": "invalid parameter list",
    # E2xx: name, type and arity errors
    "E201": "name is not defined",
    "E202": "cannot modify a variable of an enclosing scope",
    "E203": "cannot modify a temporary value",
    "E211": "undeclared extern function",
    # S0xx: security errors
    "S001": "untrusted value reaches a trusted parameter",
    "S002": "private value reaches a public sink",
    "S003": "sink called under untrusted control flow",
    "S010": "undeclared Python module",
    "S012": "allowlist options are not trusted",
    "S013": "approval reason is not trusted",
    # R3xx: runtime errors that are not security violations
    "R301": "missing record field",
    "R302": "name not defined",
    "R303": "type error",
    "R304": "index out of range",
    "R305": "key not found",
    "R306": "division by zero",
    "R307": "assertion failed",
    "R308": "recursion too deep",
    "R309": "invalid value",
    "R310": "unknown attribute or method",
    "R311": "wrong arguments",
    "R312": "cannot modify this value",
}
"""Every diagnostic code with a short title. Codes not listed here are rejected."""


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(slots=True)
class Diagnostic:
    """One problem found in a Portun program."""

    code: str
    message: str
    file: str
    span: Span
    label: str = ""
    notes: list[str] = field(default_factory=list)
    help: list[str] = field(default_factory=list)
    severity: Severity = Severity.ERROR

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown diagnostic code: {self.code}")


def render_text(diag: Diagnostic, source: Source | None) -> str:
    """Render a diagnostic in the Rust-like text format, ending with a newline."""
    span = diag.span
    width = len(str(span.line))
    pad = " " * width
    out = [
        f"{diag.severity}[{diag.code}]: {diag.message}",
        f"{pad}--> {diag.file}:{span.line}:{span.col}",
    ]
    if source is not None and 1 <= span.line <= source.line_count:
        text = source.line_text(span.line).replace("\t", " ")
        single_line = span.end_line == span.line
        length = span.end_col - span.col if single_line else len(text) - span.col + 1
        carets = "^" * max(1, length)
        marker = f"{' ' * (span.col - 1)}{carets}"
        if diag.label:
            marker = f"{marker} {diag.label}"
        out += [f"{pad} |", f"{span.line} | {text}".rstrip(), f"{pad} | {marker}"]
    extras = [f"{pad} = note: {note}" for note in diag.notes]
    extras += [f"{pad} = help: {hint}" for hint in diag.help]
    if extras:
        out.append(f"{pad} |")
        out += extras
    return "\n".join(out) + "\n"


def render_all(diagnostics: list[Diagnostic], source: Source | None) -> str:
    """Render several diagnostics separated by blank lines."""
    return "\n".join(render_text(d, source) for d in diagnostics)
