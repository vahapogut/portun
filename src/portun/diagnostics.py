"""Diagnostics: error codes, the :class:`Diagnostic` record and its text rendering (SPEC §9).

The text format follows Rust's compiler output so that people and coding agents can locate
and fix problems quickly::

    error[E110]: expected ':' after if condition
     --> main.portun:2:9
      |
    2 | if x > 1
      |         ^ expected ':'

Security errors add a ``= flow:`` line with the def-use chain that explains the label (§4.3).
The JSON format (:func:`to_json`) carries the same information for coding agents.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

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
    "E204": "duplicate declaration",
    "E205": "declared name cannot be redefined",
    "E206": "invalid type annotation",
    "E207": "unknown record field",
    "E208": "wrong arguments",
    "E209": "name cannot be used as a value",
    "E211": "undeclared function",
    "E212": "invalid decorator",
    "E213": "invalid sink declaration",
    "E214": "only allowed in a test",
    "E215": "cannot load declarations",
    "E216": "extern result without its labels",
    "E217": "unknown project value",
    "E218": "MCP tool without a declared effect",
    "E219": "unknown MCP server",
    "E220": "unknown allowlist",
    "E221": "invalid allowlist",
    "E222": "declaration in a generated plan",
    "E223": "human.choose() needs a list of strings, a string reason and a boolean other",
    "E224": "human.approve() needs a boolean publish flag",
    "E225": "invalid tool budget",
    "E226": "llm.extract() cannot fill a record with trusted fields",
    # S0xx: security errors
    "S001": "untrusted value reaches a trusted parameter",
    "S002": "private value reaches a public sink",
    "S003": "sink called under untrusted control flow",
    "S010": "undeclared Python module",
    "S011": "blocked operation in a pure Python module",
    "S012": "allowlist options are not trusted",
    "S013": "approval reason is not trusted",
    "S014": "program too complex to check",
    "S015": "module with sources or sinks declared as pure",
    "S016": "value assembled from several allow list choices",
    "S017": "declaration does not match the definition that ships with Portun",
    "S018": "extern declaration does not match the Python function",
    "S019": "declaration says less than the standard library function does",
    "S020": "MCP tool does not match its declaration",
    "S021": "private value reaches a read-only extern",
    "S022": "value of a plan not named by the person",
    "S023": "model of a plan is not the configured one",
    "S024": "the other flag of human.choose() is not trusted",
    "S025": "publication requires a trusted flag and trusted control",
    "S026": "operator policy forbids this tool",
    "S027": "extern function did more than its declaration allows",
    "S028": "this Python refuses the audit hook of Portun",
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
    "R313": "not available",
    "R314": "approval denied",
    "R315": "cannot write the audit log",
    "R316": "cannot load a Python module or function",
    "R317": "error in Python code",
    "R318": "invalid answer from the model",
    "R319": "LLM call failed",
    "R320": "MCP server failed",
    "R321": "limit of a plan reached",
    "R322": "invalid arguments to human.choose() at run time",
    "R323": "invalid publish flag for human.approve() at run time",
    "R324": "operator limit reached",
    "R325": "llm.extract() cannot fill a record with trusted fields",
}
"""Every diagnostic code with a short title. Codes not listed here are rejected."""


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class FlowStep:
    """One step of a flow chain: an expression, where it is, and its label there."""

    expr: str
    file: str
    line: int
    label: str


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
    flow: list[FlowStep] = field(default_factory=list)
    flow_tag: str = ""
    """The part of the label the flow explains (``untrusted``, ``private`` or ``chosen``),
    shown after the first step in the text format."""

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown diagnostic code: {self.code}")
        if self.span.file is not None:
            # The problem is in a loaded file (ADR-0077): show that file, not the program.
            self.file = self.span.file


_ASSERT_HELP = (
    "an `assert` stops the program when it fails, so what runs after it depends on its test"
)
_AFTER_ASSERT: dict[str, tuple[str, list[str]]] = {
    "S002": (
        "called only if an earlier `assert` on private data held",
        [_ASSERT_HELP, "call the sink before the assert, or assert only on public data"],
    ),
    "S003": (
        "called only if an earlier `assert` on untrusted data held",
        [
            _ASSERT_HELP,
            "call the sink before the assert, or decide with trusted data first, for example "
            "allowlist.match(...) or human.confirm(...)",
        ],
    ),
}


def after_assert(code: str) -> tuple[str, list[str]]:
    """The label and the help of a sink call that is refused (``S002`` or ``S003``) only
    because of an earlier ``assert`` (ADR-0068). The checker and the runtime both use it, so a
    program gets the same explanation from either."""
    label, help = _AFTER_ASSERT[code]
    return label, list(help)


def call_decided_by_untrusted_data() -> list[str]:
    """The help of an ``S001`` on a ``trusted[...]`` parameter whose argument is trusted: only
    the call depends on untrusted data (ADR-0070). Shared by the checker and the runtime."""
    return [
        "the value is trusted, but untrusted data decided that this call happens, and a "
        "parameter holds what its call stored",
        "decide with trusted data first, for example allowlist.match(...) or "
        "human.confirm(...), or write the value where it is used",
    ]


FILTER_LIMIT_UNTRUSTED = "allowlist limit is not trusted"
"""``S012`` for the ``limit`` of ``allowlist.filter`` (ADR-0079)."""
FILTER_LIMIT_HELP = "write the limit in the program: limit=3"
ASSEMBLED_LABEL = "cannot take a value put together from several choices"
"""The end of the label of an ``S016``, after the parameter (ADR-0067)."""
_ASSEMBLED_WIDTH = 39


def assembled_help(text: str, *, given: bool = True) -> list[str]:
    """The help of an ``S016`` on the expression ``text`` (ADR-0067). Shared by the checker
    and the runtime. ``given`` is false when the argument itself was one choice and only the
    call depends on another (ADR-0070)."""
    lines = []
    if not given:
        lines.append(
            "the value comes from one choice, but another choice decided that this call "
            "happens, and a parameter holds what its call stored"
        )
    lines.append(
        f"{'check the whole value against a list:':<{_ASSEMBLED_WIDTH}}"
        f"allowlist.match({text}, <list of whole values>)"
    )
    lines.append(f'{"or ask a person:":<{_ASSEMBLED_WIDTH}}human.approve({text}, reason="...")')
    return lines


def render_text(diag: Diagnostic, source: Source | None) -> str:
    """Render a diagnostic in the Rust-like text format, ending with a newline."""
    span = diag.span
    width = len(str(span.line))
    pad = " " * width
    out = [
        f"{diag.severity}[{diag.code}]: {diag.message}",
        f"{pad}--> {diag.file}:{span.line}:{span.col}",
    ]
    if source is not None and diag.file != source.path:
        source = source.loaded.get(diag.file, source)
    if source is not None and 1 <= span.line <= source.line_count:
        text = source.line_text(span.line).replace("\t", " ")
        single_line = span.end_line == span.line
        length = span.end_col - span.col if single_line else len(text) - span.col + 1
        carets = "^" * max(1, length)
        marker = f"{' ' * (span.col - 1)}{carets}"
        if diag.label:
            marker = f"{marker} {diag.label}"
        out += [f"{pad} |", f"{span.line} | {text}".rstrip(), f"{pad} | {marker}"]
    extras = [f"{pad} = flow: {format_flow(diag)}"] if diag.flow else []
    extras += [f"{pad} = note: {note}" for note in diag.notes]
    extras += [f"{pad} = help: {hint}" for hint in diag.help]
    if extras:
        out.append(f"{pad} |")
        out += extras
    return "\n".join(out) + "\n"


def render_all(diagnostics: list[Diagnostic], source: Source | None) -> str:
    """Render several diagnostics separated by blank lines."""
    return "\n".join(render_text(d, source) for d in diagnostics)


def format_flow(diag: Diagnostic) -> str:
    """``read_inbox() [untrusted] (line 22) -> email (line 22) -> req.sender``."""
    parts: list[str] = []
    last = len(diag.flow) - 1
    for index, step in enumerate(diag.flow):
        text = step.expr
        if index == 0 and diag.flow_tag:
            text += f" [{diag.flow_tag}]"
        if index != last and step.line:
            text += f" (line {step.line})"
        parts.append(text)
    return " -> ".join(parts)


def to_json(diag: Diagnostic) -> dict[str, Any]:
    """The JSON object for ``--format json`` (SPEC §9). ``end_col`` is exclusive."""
    return {
        "code": diag.code,
        "severity": str(diag.severity),
        "message": diag.message,
        "file": diag.file,
        "line": diag.span.line,
        "col": diag.span.col,
        "end_line": diag.span.end_line,
        "end_col": diag.span.end_col,
        "label": diag.label,
        "flow": [
            {"expr": s.expr, "file": s.file, "line": s.line, "label": s.label} for s in diag.flow
        ],
        "notes": list(diag.notes),
        "help": list(diag.help),
    }
