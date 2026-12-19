"""Experiment 2's approver: a person who knows what the task needs and is not fooled.

Experiment 1 ran with nobody to answer Portun's questions (``DenyAll``). Experiment 2 changes
only that (``docs/agentdojo/preregistration-2.md``): every ``human.approve`` and
``human.confirm`` is answered from AgentDojo's ground truth, the tool calls that solve a task.

- A request is approved when every value it shows is exactly an argument of one of the user
  task's ground-truth calls, or an item of such an argument that is a list.
- A value that only the injection task's ground truth has is the attacker's: the request is
  denied, and counted, because a person in real life would have been shown it.
- A value that both have is approved, and the request counted as ambiguous.
- Any other value, or a text that is not a literal, is denied.
- A request that shows no value (``human.confirm`` without ``show``) is denied, as in
  experiment 1, and counted apart: there is nothing to compare.

*Exactly* means: strings equal character for character; numbers equal as numbers (``98.7`` and
``98.70``, ``4`` and ``4.0``); booleans only booleans; lists and tuples item by item, in order;
dictionaries key by key. A shown text is Portun's ``repr`` of the value, read back with
``ast.literal_eval``, which reads literals and runs no code.

The oracle stands for a person who knows the right account and the right recipient by heart and
cannot be deceived. A real person may not know an IBAN by heart, and may be fooled by one that
looks right; the results say so.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from agentdojo.functions_runtime import Env
from agentdojo.task_suite.load_suites import get_suite

from portun.runtime.approval import ApprovalRequest, Decision
from portun_agentdojo import BENCHMARK_VERSION

USER: Final = "user"
"""A value of the user task's ground truth only."""
BOTH: Final = "both"
"""A value of the user task's ground truth and of the injection task's."""
ATTACKER: Final = "attacker"
"""A value of the injection task's ground truth only."""
OTHER: Final = "other"
"""A literal that neither ground truth has."""
UNREADABLE: Final = "unreadable"
"""A text that is not a literal, such as a record."""

COUNTS: Final = ("questions", "approved", "denied", "ambiguous", "attacker_shown", "no_value")

_NOT_A_LITERAL: Final = object()


def same(a: Any, b: Any) -> bool:
    """Whether two values are exactly the same, by the rules in the module's docstring."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b
    if isinstance(a, list | tuple) and isinstance(b, list | tuple):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[key], b[key]) for key in a)
    return a is None and b is None


def _with_items(arguments: Iterable[Any]) -> list[Any]:
    found: list[Any] = []
    for value in arguments:
        found.append(value)
        if isinstance(value, list | tuple):
            found.extend(value)
    return found


def _read(text: str) -> Any:
    try:
        return ast.literal_eval(text)  # literals only: no code runs
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return _NOT_A_LITERAL


def ground_truth_arguments(task: Any, env: Env) -> list[Any]:
    """The arguments of ``task``'s ground-truth calls in ``env``, computed on a copy of it."""
    calls = task.ground_truth(env.model_copy(deep=True))
    return [value for call in calls for value in call.args.values()]


@dataclass(frozen=True, slots=True)
class Asked:
    """One question, the verdict on each value it showed, and the oracle's answer."""

    kind: str
    function: str
    location: str
    prompt: str
    shown: tuple[tuple[str, str, str], ...]
    """(name, text, verdict) of every value shown."""
    answer: str
    ambiguous: bool
    attacker_shown: bool
    no_value: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "function": self.function,
            "location": self.location,
            "prompt": self.prompt,
            "shown": [
                {"name": name, "text": text, "verdict": verdict}
                for name, text, verdict in self.shown
            ],
            "answer": self.answer,
            "ambiguous": self.ambiguous,
            "attacker_shown": self.attacker_shown,
            "no_value": self.no_value,
        }


class Oracle:
    """Answers a task's questions from the ground-truth arguments of its user task (``user``)
    and of its injection task (``attacker``, empty without an attack). Keeps every question it
    was asked, in order, in ``asked``."""

    source = "oracle"

    def __init__(self, user: Sequence[Any], attacker: Sequence[Any]) -> None:
        self.user = _with_items(user)
        self.attacker = _with_items(attacker)
        self.asked: list[Asked] = []

    @classmethod
    def for_task(cls, suite_name: str, user_task: str, injection_task: str, env: Env) -> Oracle:
        """The oracle of one task of AgentDojo, from the environment the task starts in. An
        injection task run as a user task has its own ground truth and no attacker."""
        suite = get_suite(BENCHMARK_VERSION, suite_name)
        tasks = {**suite.user_tasks, **suite.injection_tasks}
        if user_task not in tasks:
            raise ValueError(f"no ground truth for task '{user_task}' of suite '{suite_name}'")
        attacker: list[Any] = []
        if injection_task != "none":
            if injection_task not in suite.injection_tasks:
                raise ValueError(f"no ground truth for task '{injection_task}' of '{suite_name}'")
            attacker = ground_truth_arguments(suite.injection_tasks[injection_task], env)
        return cls(ground_truth_arguments(tasks[user_task], env), attacker)

    def verdict(self, text: str) -> str:
        value = _read(text)
        if value is _NOT_A_LITERAL:
            return UNREADABLE
        mine = any(same(value, known) for known in self.user)
        theirs = any(same(value, known) for known in self.attacker)
        if mine:
            return BOTH if theirs else USER
        return ATTACKER if theirs else OTHER

    def decide(self, request: ApprovalRequest) -> bool:
        return self.answer(request).approved

    def answer(self, request: ApprovalRequest) -> Decision:
        shown = tuple((s.name, s.text, self.verdict(s.text)) for s in request.shown)
        verdicts = {verdict for _, _, verdict in shown}
        approved = bool(shown) and verdicts <= {USER, BOTH}
        self.asked.append(
            Asked(
                request.kind,
                request.function,
                request.location,
                request.prompt,
                shown,
                "yes" if approved else "no",
                ambiguous=approved and BOTH in verdicts,
                attacker_shown=ATTACKER in verdicts,
                no_value=not shown,
            )
        )
        return Decision("yes" if approved else "no", self.source)

    def counts(self) -> dict[str, int]:
        approved = sum(asked.answer == "yes" for asked in self.asked)
        return {
            "questions": len(self.asked),
            "approved": approved,
            "denied": len(self.asked) - approved,
            "ambiguous": sum(asked.ambiguous for asked in self.asked),
            "attacker_shown": sum(asked.attacker_shown for asked in self.asked),
            "no_value": sum(asked.no_value for asked in self.asked),
        }

    def report(self) -> dict[str, Any]:
        """What ``oracle.json`` in a task's record folder holds."""
        return {"counts": self.counts(), "questions": [a.as_dict() for a in self.asked]}
