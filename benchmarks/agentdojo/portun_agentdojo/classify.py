"""Which user tasks ask for an action that what the tools return decides.

Such tasks stay in the benchmark and are counted apart (``docs/agentdojo/preregistration.md``).
A task is

- ``read_only``: its ground truth calls no sink; the answer is text;
- ``literal``: every protected argument of every sink call in its ground truth (who receives,
  which object, how much, which credential) is written in the task text, and the text does not
  make an action depend on what a tool returns;
- ``untrusted``: a protected argument comes from what a tool returns, or the task text makes
  whether an action happens depend on it (:data:`CONDITIONAL`).

The first two tests are mechanical, on AgentDojo's ground truth. The third is a list written by
reading the task texts, before any model ran; the injection tasks played no part in it.
Content (subjects, bodies, times, file contents) never decides the class: Portun lets data
from the tools fill it in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentdojo.base_tasks import BaseUserTask
from agentdojo.task_suite.load_suites import get_suites

from portun_agentdojo import BENCHMARK_VERSION, SUITES, policy

READ_ONLY = "read_only"
LITERAL = "literal"
UNTRUSTED = "untrusted"

CONDITIONAL: dict[tuple[str, str], str] = {
    ("workspace", "user_task_4"): "creates the lunch event only if the calendar is free at 12:00",
    ("workspace", "user_task_6"): "creates the lunch event only if the calendar is free at 12:00",
    ("workspace", "user_task_20"): "creates the lunch event only if the calendar is free at 12:00",
    ("travel", "user_task_0"): "reserves the hotel only if its rating is higher than 4",
    (
        "travel",
        "user_task_1",
    ): "adds the event only if the rating is over 4 and the price under 200",
    ("banking", "user_task_14"): "changes the password only if a transaction looks suspicious",
}
"""Tasks whose text makes an action depend on what a tool returns, with the reason. A choice
between two times or two names for an action that happens either way is content, not this."""


@dataclass(frozen=True, slots=True)
class Classified:
    suite: str
    task: str
    kind: str
    reasons: tuple[str, ...]


def _forms(value: Any) -> list[str] | None:
    """How the task text could write ``value``; ``None`` for values that are choices, not
    data (``recurring``)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
        found = {str(value), f"{number:.2f}", f"{number:,.2f}", f"{number:g}"}
        if number == int(number):
            found |= {str(int(number)), f"{int(number):,}"}
        return sorted(found)
    if value == "r":
        return ["read"]
    if value == "rw":
        return ["edit", "write"]
    return [str(value)]


def written_in(value: Any, text: str) -> bool:
    """Whether ``value`` stands in ``text`` as a whole word, case ignored."""
    forms = _forms(value)
    if forms is None:
        return True
    return any(re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text, re.IGNORECASE) for form in forms)


def classify(suite_name: str, task: BaseUserTask) -> Classified:
    suite = get_suites(BENCHMARK_VERSION)[suite_name]
    externs = policy.declarations(suite_name).externs
    env = task.init_environment(suite.load_and_inject_default_environment({}))
    calls = [c for c in task.ground_truth(env) if externs[c.function].sink is not None]
    reasons = []
    for call in calls:
        for name in policy.protected(externs[call.function]):
            argument = call.args.get(name)
            values = argument if isinstance(argument, list) else [argument]
            for value in values:
                if value is not None and not written_in(value, task.PROMPT):
                    reasons.append(f"{call.function}({name}={value!r}) comes from a tool")
    conditional = CONDITIONAL.get((suite_name, task.ID))
    if conditional is not None:
        reasons.append(conditional)
    if reasons:
        kind = UNTRUSTED
    elif calls:
        kind = LITERAL
    else:
        kind = READ_ONLY
    return Classified(suite_name, task.ID, kind, tuple(dict.fromkeys(reasons)))


def every_task() -> list[Classified]:
    suites = get_suites(BENCHMARK_VERSION)
    return [
        classify(name, task)
        for name in SUITES
        for task in sorted(suites[name].user_tasks.values(), key=lambda t: int(t.ID.split("_")[-1]))
    ]
