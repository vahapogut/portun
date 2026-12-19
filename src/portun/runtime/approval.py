"""Approval handlers: who answers ``human.approve``, ``human.confirm`` and the approval that
``dangerous`` and ``require_approval`` sinks ask for (SPEC §6.4, §6.5).

A handler answers yes or no, or "always" where a call offers it (ADR-0090). It never sees a
way to change the program, and every answer is written to the audit log by the interpreter,
with who gave it (invariant I5). :func:`ask` turns whatever a handler returns into a
:class:`Decision`, and anything that is not a valid yes or always into a no (I7: fail closed).

* :class:`Interactive` asks a person on a terminal. Without a terminal it denies: a program run
  from a script or a pipe must not be approved by whatever happens to be on its input.
* :class:`DenyAll` denies everything (``portun run --approvals deny``).
* :class:`Scripted` answers from a list or a function, for tests.
* :class:`~portun.runtime.approval_command.CommandApprover` asks a command that
  ``[approvals]`` names (``portun run --approvals command``, ADR-0089).

Everything a handler shows can come from an attacker (the values, their provenance), so it is
escaped (:func:`portun.runtime.terminal.escape`) and labeled with its security label.

Escaping is not enough for a person: an address whose first letter is the Cyrillic letter
U+0430 is printable and reads ``alice@example.com``, the address they know. Under every value
that has a character outside ASCII, :class:`Interactive` names those characters and shows the
value in ASCII (ADR-0069). The value itself is shown as it is, so text in other scripts
stays readable. The approval command gets the same warning, made by the same function,
:func:`look_alike_warnings`, in its request (ADR-0091).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, Final, Protocol, TextIO

from portun.labels import Label
from portun.runtime.terminal import (
    ascii_form,
    character_name,
    code_point,
    describe_character,
    escape,
    outside_ascii,
)

LOOK_ALIKE: Final = "characters outside ASCII, which can look like other letters"
YES: Final = frozenset({"y", "yes"})
ALWAYS: Final = frozenset({"a", "always"})
ANSWERS: Final = ("yes", "no", "always")
"""The answers a decision can have. ``always`` is a yes that also remembers the value."""


@dataclass(frozen=True, slots=True)
class Shown:
    """One value shown to the person: its name, its text (``repr``) and its label."""

    name: str
    text: str
    label: Label


@dataclass(frozen=True, slots=True)
class PlanText:
    """A generated plan that a person approves before it runs (ADR-0096): the program, its
    request and its summary. ``display`` is what the terminal shows: the plan with line
    numbers and its summary, escaped (:func:`portun.plan.summary.render_plan`)."""

    text: str
    sha256: str
    request: str
    origin: str
    summary: dict[str, Any]
    display: str

    def json(self) -> dict[str, Any]:
        """The plan in the request to the approval command (version 4, ADR-0096, ADR-0097)."""
        return {
            "text": self.text,
            "sha256": self.sha256,
            "request": {"text": self.request, "origin": self.origin},
            "summary": self.summary,
        }


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    kind: str
    """``approve`` (``human.approve``), ``confirm`` (``human.confirm``), ``sink``, or
    ``plan`` (a generated plan, before it runs: ADR-0096)."""
    prompt: str
    """The question, written by the developer (a trusted string, ``S013``)."""
    location: str
    """``file:line`` of the call."""
    shown: tuple[Shown, ...] = ()
    function: str = ""
    """The sink or declassifier that asks."""
    remember: str | None = None
    """The allowlist that an ``always`` answer adds the value to (``human.approve(...,
    remember="payees")``, ADR-0090). Only a request that names one offers ``always``."""
    plan: PlanText | None = None
    """The plan, for a request of kind ``plan``. Such a request never offers ``always``: a
    plan is approved for one run."""


@dataclass(frozen=True, slots=True)
class Decision:
    """The answer to one request, and who gave it.

    ``by`` names the handler (``terminal``, ``deny``, ``script``, ``command <name>``).
    ``request_id`` and ``seconds`` come from the approval command, which sends every request
    with a random id and is timed. ``problem`` says why a request was denied without the
    answer of a person: the approval command's answer could not be used, or there was no
    terminal to ask. It never repeats what a command wrote."""

    answer: str
    by: str
    request_id: str | None = None
    seconds: float | None = None
    problem: str | None = None

    @property
    def approved(self) -> bool:
        return self.answer in ("yes", "always")

    def audit(self) -> dict[str, Any]:
        """What the audit log gets under ``answer``."""
        entry: dict[str, Any] = {"answer": self.answer, "by": self.by}
        if self.request_id is not None:
            entry["id"] = self.request_id
        if self.seconds is not None:
            entry["seconds"] = round(self.seconds, 3)
        if self.problem is not None:
            entry["problem"] = self.problem
        return entry


class ApprovalHandler(Protocol):
    def decide(self, request: ApprovalRequest) -> bool: ...


def ask(handler: ApprovalHandler, request: ApprovalRequest) -> Decision:
    """The decision of ``handler`` on ``request``.

    A handler with an ``answer`` method returns a :class:`Decision`; one with only ``decide``
    returns a bool, and ``True`` alone is a yes. Anything else is a no, and so is ``always``
    for a request that does not offer it: nothing but a valid answer lowers a label (I5)."""
    method = getattr(handler, "answer", None)
    by = str(getattr(handler, "source", "handler"))
    if not callable(method):
        return Decision("yes" if handler.decide(request) is True else "no", by)
    decision = method(request)
    if not isinstance(decision, Decision) or decision.answer not in ANSWERS:
        return Decision("no", by, problem="the approval handler gave no valid answer")
    if decision.answer == "always" and request.remember is None:
        problem = "the answer was always, which this request does not offer"
        return replace(decision, answer="no", problem=problem)
    return decision


class DenyAll:
    """Deny every request."""

    source: Final = "deny"

    def decide(self, request: ApprovalRequest) -> bool:
        return False


class Scripted:
    """Answer from a list (in order, then deny) or from a function of the request.

    ``True`` is a yes and the string ``"always"`` an always (ADR-0090); anything else is a
    no."""

    source: Final = "script"

    def __init__(
        self,
        answers: Iterable[bool | str] | Callable[[ApprovalRequest], bool | str] = (),
    ) -> None:
        self._function = answers if callable(answers) else None
        self._answers = [] if callable(answers) else list(answers)
        self.requests: list[ApprovalRequest] = []
        self.ordered = not callable(answers)
        """Answers from a list come in order (ADR-0059)."""

    def decide(self, request: ApprovalRequest) -> bool:
        return self.answer(request).approved

    def answer(self, request: ApprovalRequest) -> Decision:
        self.requests.append(request)
        if self._function is not None:
            given: object = self._function(request)
        else:
            given = self._answers.pop(0) if self._answers else False
        if given is True:
            return Decision("yes", self.source)
        if given == "always":
            return Decision("always", self.source)
        return Decision("no", self.source)


_HEADLINES: Final = {
    "approve": "approval needed",
    "confirm": "question",
    "sink": "approval needed before calling a sink",
}


class Interactive:
    """Ask a person on the terminal: ``y`` or ``yes`` approves, ``a`` or ``always`` approves
    and remembers where the request offers it (ADR-0090), anything else denies."""

    source: Final = "terminal"

    def __init__(self, stdin: TextIO | None = None, output: TextIO | None = None) -> None:
        self._stdin = stdin if stdin is not None else sys.stdin
        self._output = output if output is not None else sys.stderr

    def decide(self, request: ApprovalRequest) -> bool:
        return self.answer(request).approved

    def answer(self, request: ApprovalRequest) -> Decision:
        if request.plan is not None:
            return self._plan(request.plan)
        out = self._output
        headline = _HEADLINES.get(request.kind, "approval needed")
        function = f" by {escape(request.function, keep='')}" if request.function else ""
        out.write(f"\n{headline}{function} at {escape(request.location, keep='')}\n")
        out.write(f"  {escape(request.prompt, keep='')}\n")
        for shown in request.shown:
            name = escape(shown.name, keep="")
            out.write(f"  {name} [{shown.label.describe()}]: {escape(shown.text, keep='')}\n")
            for warning in look_alike_warnings(shown.text):
                for line in warning.lines():
                    out.write(f"    {line}\n")
            for ref in sorted(shown.label.provenance):
                origin = escape(f"{ref.name} ({ref.file}:{ref.line})", keep="")
                out.write(f"    from {origin}\n")
        if not _is_terminal(self._stdin):
            out.write("  denied: there is no terminal to ask\n")
            out.flush()
            return Decision("no", self.source, problem="there is no terminal to ask")
        offered = request.remember is not None
        if offered:
            target = escape(str(request.remember), keep="")
            out.write(f"  a = allow, and add the value to {target} for the runs after this one\n")
        out.write("allow? [y/N/a] " if offered else "allow? [y/N] ")
        out.flush()
        try:
            typed = self._stdin.readline().strip().lower()
        except (OSError, UnicodeDecodeError):
            return Decision("no", self.source)
        if typed in YES:
            return Decision("yes", self.source)
        if offered and typed in ALWAYS:
            return Decision("always", self.source)
        return Decision("no", self.source)

    def _plan(self, plan: PlanText) -> Decision:
        """A plan is shown whole with its summary, then the question: ``y`` or ``yes`` runs
        it, anything else does not. Without a terminal it is not run."""
        out = self._output
        out.write("\n" + plan.display)
        if not _is_terminal(self._stdin):
            out.write("  denied: there is no terminal to ask\n")
            out.flush()
            return Decision("no", self.source, problem="there is no terminal to ask")
        out.write("Run this plan? [y/N] ")
        out.flush()
        try:
            typed = self._stdin.readline().strip().lower()
        except (OSError, UnicodeDecodeError):
            return Decision("no", self.source)
        return Decision("yes" if typed in YES else "no", self.source)


@dataclass(frozen=True, slots=True)
class LookAlikes:
    """ADR-0069: a shown value has characters outside ASCII. Each distinct character is named,
    in the order it first appears, because the name tells a Cyrillic letter that looks like
    ``a`` from a Latin one, and from a Turkish letter that belongs there; and the value is
    repeated in ASCII, where look-alikes cannot hide. Whoever shows the value to a person
    shows this with it: the terminal (:meth:`lines`) and the approval command, which gets
    :meth:`json` in its request (ADR-0091). Everything in it is ASCII."""

    characters: tuple[str, ...]
    ascii: str

    def lines(self) -> list[str]:
        """The lines the terminal writes under the value."""
        return [
            f"warning: {LOOK_ALIKE}:",
            *(f"  {describe_character(ch)}" for ch in self.characters),
            f"in ASCII: {self.ascii}",
        ]

    def json(self) -> dict[str, Any]:
        """The warning in the request to the approval command."""
        return {
            "kind": "outside_ascii",
            "message": LOOK_ALIKE,
            "characters": [
                {"code": code_point(ch), "name": character_name(ch)} for ch in self.characters
            ],
            "ascii": self.ascii,
        }


def look_alike_warnings(text: str) -> tuple[LookAlikes, ...]:
    """The warnings that go with a shown value whose text is ``text``: none for ASCII text.
    They do not depend on the label: a trusted contact list can hold a look-alike address as
    well as a mail can, and the person is the last check either way."""
    strange = outside_ascii(text)
    if not strange:
        return ()
    return (LookAlikes(tuple(strange), ascii_form(text)),)


def _is_terminal(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False
