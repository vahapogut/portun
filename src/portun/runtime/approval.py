"""Approval handlers: who answers ``human.approve``, ``human.confirm`` and the approval that
``dangerous`` and ``require_approval`` sinks ask for (SPEC §6.4, §6.5).

A handler only ever answers yes or no. It never sees a way to change the program, and every
answer is written to the audit log by the interpreter (invariant I5).

* :class:`Interactive` asks a person on a terminal. Without a terminal it denies: a program run
  from a script or a pipe must not be approved by whatever happens to be on its input.
* :class:`DenyAll` denies everything (``portun run --approvals deny``).
* :class:`Scripted` answers from a list or a function, for tests.

Everything a handler shows can come from an attacker (the values, their provenance), so it is
escaped (:func:`portun.runtime.terminal.escape`) and labeled with its security label.

Escaping is not enough for a person: an address whose first letter is the Cyrillic letter
U+0430 is printable and reads ``alice@example.com``, the address they know. Under every value
that has a character outside ASCII, :class:`Interactive` names those characters and shows the
value in ASCII (ADR-0069). The value itself is shown as it is, so text in other scripts
stays readable.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final, Protocol, TextIO

from portun.labels import Label
from portun.runtime.terminal import ascii_form, describe_character, escape, outside_ascii

YES: Final = frozenset({"y", "yes"})


@dataclass(frozen=True, slots=True)
class Shown:
    """One value shown to the person: its name, its text (``repr``) and its label."""

    name: str
    text: str
    label: Label


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    kind: str
    """``approve`` (``human.approve``), ``confirm`` (``human.confirm``) or ``sink``."""
    prompt: str
    """The question, written by the developer (a trusted string, ``S013``)."""
    location: str
    """``file:line`` of the call."""
    shown: tuple[Shown, ...] = ()
    function: str = ""
    """The sink or declassifier that asks."""


class ApprovalHandler(Protocol):
    def decide(self, request: ApprovalRequest) -> bool: ...


class DenyAll:
    """Deny every request."""

    def decide(self, request: ApprovalRequest) -> bool:
        return False


class Scripted:
    """Answer from a list (in order, then deny) or from a function of the request."""

    def __init__(self, answers: Iterable[bool] | Callable[[ApprovalRequest], bool] = ()) -> None:
        self._function = answers if callable(answers) else None
        self._answers = [] if callable(answers) else list(answers)
        self.requests: list[ApprovalRequest] = []
        self.ordered = not callable(answers)
        """Answers from a list come in order (ADR-0059)."""

    def decide(self, request: ApprovalRequest) -> bool:
        self.requests.append(request)
        if self._function is not None:
            return self._function(request) is True
        if not self._answers:
            return False
        return self._answers.pop(0) is True


_HEADLINES: Final = {
    "approve": "approval needed",
    "confirm": "question",
    "sink": "approval needed before calling a sink",
}


class Interactive:
    """Ask a person on the terminal: ``y`` or ``yes`` approves, anything else denies."""

    def __init__(self, stdin: TextIO | None = None, output: TextIO | None = None) -> None:
        self._stdin = stdin if stdin is not None else sys.stdin
        self._output = output if output is not None else sys.stderr

    def decide(self, request: ApprovalRequest) -> bool:
        out = self._output
        headline = _HEADLINES.get(request.kind, "approval needed")
        function = f" by {escape(request.function, keep='')}" if request.function else ""
        out.write(f"\n{headline}{function} at {escape(request.location, keep='')}\n")
        out.write(f"  {escape(request.prompt, keep='')}\n")
        for shown in request.shown:
            name = escape(shown.name, keep="")
            out.write(f"  {name} [{shown.label.describe()}]: {escape(shown.text, keep='')}\n")
            for line in _look_alike_warning(shown.text):
                out.write(f"    {line}\n")
            for ref in sorted(shown.label.provenance):
                origin = escape(f"{ref.name} ({ref.file}:{ref.line})", keep="")
                out.write(f"    from {origin}\n")
        if not _is_terminal(self._stdin):
            out.write("  denied: there is no terminal to ask\n")
            out.flush()
            return False
        out.write("allow? [y/N] ")
        out.flush()
        try:
            answer = self._stdin.readline()
        except (OSError, UnicodeDecodeError):
            return False
        return answer.strip().lower() in YES


def _look_alike_warning(text: str) -> list[str]:
    """ADR-0069: the lines under a shown value that has characters outside ASCII. Each
    distinct character is named, because the name tells a Cyrillic letter that looks like
    ``a`` from a Latin one, and from a Turkish letter that belongs there, and the value is
    repeated in ASCII, where look-alikes cannot hide. Everything written here is ASCII."""
    strange = outside_ascii(text)
    if not strange:
        return []
    return [
        "warning: characters outside ASCII, which can look like other letters:",
        *(f"  {describe_character(ch)}" for ch in strange),
        f"in ASCII: {ascii_form(text)}",
    ]


def _is_terminal(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False
