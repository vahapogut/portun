"""Approval handlers for human requests, plans and sink approvals.

A handler may select a row, type a value where offered, or answer yes, no or always.
The interpreter records the decision and who made it (I5). :func:`ask` checks the
answer against this request, failing closed (I7).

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
from portun.runtime.choice import INVALID_CHOICE, MAX_TEXT, visible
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
        """The plan in the request to the approval command (version 5, ADR-0103)."""
        return {
            "text": self.text,
            "sha256": self.sha256,
            "request": {"text": self.request, "origin": self.origin},
            "summary": self.summary,
        }


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    kind: str
    """``choose``, ``approve``, ``confirm``, ``sink``, or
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
    other: bool = False
    """Only a choice may offer a typed answer (ADR-0103)."""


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
    index: int | None = None
    value: str | None = None

    @property
    def approved(self) -> bool:
        return self.answer in ("yes", "always", "choose", "other")

    def audit(self) -> dict[str, Any]:
        """What the audit log gets under ``answer``."""
        entry: dict[str, Any] = {"answer": self.answer, "by": self.by}
        if self.index is not None:
            entry["index"] = self.index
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
        decision = Decision("yes" if handler.decide(request) is True else "no", by)
    else:
        decision = method(request)
    if not isinstance(decision, Decision):
        return Decision("no", by, problem="the approval handler gave no valid answer")
    if request.kind == "choose":
        return validate_choice(request, decision)
    if decision.answer not in ANSWERS:
        return Decision("no", by, problem="the approval handler gave no valid answer")
    if decision.answer == "always" and request.remember is None:
        problem = "the answer was always, which this request does not offer"
        return replace(decision, answer="no", problem=problem)
    return decision


def validate_choice(request: ApprovalRequest, decision: Decision) -> Decision:
    """I5: never interpret a yes, a boolean index or an unsolicited value as a choice."""
    index, value = decision.index, decision.value
    if decision.answer == "no":
        return replace(decision, index=None, value=None)
    if decision.problem is None:
        if (
            decision.answer == "choose"
            and type(index) is int
            and 1 <= index <= len(request.shown)
            and value is None
        ):
            return decision
        if (
            decision.answer == "other"
            and request.other is True
            and index is None
            and visible(value)
        ):
            return decision
    return replace(decision, answer="no", index=None, value=None, problem=INVALID_CHOICE)


class DenyAll:
    """Deny every request."""

    source: Final = "deny"

    def decide(self, request: ApprovalRequest) -> bool:
        return False


ScriptAnswer = bool | str | dict[str, int | str]


class Scripted:
    """Answer from a list (in order, then deny) or from a function of the request.

    For a menu, give a dictionary with one index or value. For other calls True
    approves and "always" remembers where offered (ADR-0090)."""

    source: Final = "script"

    def __init__(
        self,
        answers: Iterable[ScriptAnswer] | Callable[[ApprovalRequest], ScriptAnswer] = (),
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
        if isinstance(given, dict) and request.kind == "choose":
            if set(given) == {"index"}:
                return validate_choice(
                    request, Decision("choose", self.source, index=given["index"])
                )
            if set(given) == {"value"}:
                return validate_choice(
                    request, Decision("other", self.source, value=given["value"])
                )
        if given is True:
            return Decision("yes", self.source)
        if given == "always":
            return Decision("always", self.source)
        return Decision("no", self.source)


_HEADLINES: Final = {
    "approve": "approval needed",
    "confirm": "question",
    "choose": "choice needed",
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
        if request.kind == "choose":
            if not (_is_terminal(self._stdin) and _is_terminal(self._output)):
                return Decision("no", self.source, problem="there is no terminal to ask")
            try:
                return self._prompt(request)
            except (OSError, ValueError):
                return Decision("no", self.source)
        return self._prompt(request)

    def _prompt(self, request: ApprovalRequest) -> Decision:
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
        if request.kind == "choose":
            return self._choose(request)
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

    def _choose(self, request: ApprovalRequest) -> Decision:
        """One explicit number, or a separate prompt for a typed value. EOF denies."""
        out = self._output
        extra = ", o for other" if request.other else ""
        out.write(f"choose [1-{len(request.shown)}{extra}, Enter to deny] ")
        out.flush()
        line = self._stdin.readline(6)
        if not line.endswith("\n"):
            return Decision("no", self.source)
        typed = line.removesuffix("\n")
        if typed == "o" and request.other:
            out.write("other value: ")
            out.flush()
            line = self._stdin.readline(MAX_TEXT + 2)
            if line.endswith("\n"):
                return validate_choice(request, Decision("other", self.source, value=line[:-1]))
        if typed.isascii() and typed.isdecimal() and not typed.startswith("0"):
            return validate_choice(request, Decision("choose", self.source, index=int(typed)))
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
