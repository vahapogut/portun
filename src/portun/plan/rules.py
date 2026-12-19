"""What a generated plan is checked against (ADR-0084, ADR-0094).

A plan has exactly the powers of its tools file: the command puts ``use "<tools file>"`` on
line 1 and the plan after it (:func:`compose`), and the loader takes the tools file from
:class:`ToolsFile`, the text the planner was shown, never from the disk a second time.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from portun.plan.request import Request


@dataclass(frozen=True, slots=True)
class LoadedFile:
    """A definition file that the tools file loads, as it was read when the tools file was
    checked alone; the plan is checked against the same text (ADR-0094, 1)."""

    key: str
    """The name as the tools file writes it: ``std.http`` or ``more.portun``."""
    shown: str
    identity: str
    text: str


@dataclass(frozen=True, slots=True)
class ToolsFile:
    """The tools file of a plan: its name next to the plan, and its text."""

    name: str
    text: str
    loaded: tuple[LoadedFile, ...] = ()

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def use_line(self) -> str:
        return f'use "{self.name}"\n'


@dataclass(frozen=True, slots=True)
class PlanRules:
    """The rules of one generated plan: the request rule 5 reads, the tools file, and the
    model that rule 6 allows (``None``: the plan cannot name one)."""

    request: Request
    tools: ToolsFile
    model: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.request, Request):
            raise TypeError("the request of a plan is a Request")


def compose(plan: str, tools: ToolsFile) -> str:
    """The program of a plan: the ``use`` line of its tools file, then the plan."""
    if plan and not plan.endswith("\n"):
        plan += "\n"
    return tools.use_line + plan
