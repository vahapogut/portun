"""The declarations of ``defs/`` as data: what each tool is, for the tests and the report."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from portun.declarations import Declarations, ExternInfo, check_declarations
from portun.loading import read_program
from portun.parser import parse
from portun_agentdojo import DEFS, SUITES


def declarations(suite: str) -> Declarations:
    source = read_program(DEFS / f"{suite}.portun")
    return check_declarations(parse(source), source)


def kind(info: ExternInfo) -> str:
    """``read`` for a tool that is not a sink, else the sink kind (``external``, ``local``,
    ``public`` or ``dangerous``)."""
    return "read" if info.sink is None else info.sink.kind.value


def protected(info: ExternInfo) -> list[str]:
    """The parameters that take only trusted values (``trusted[...]``, ``dest[...]``)."""
    return [p.name for p in info.params if p.requires_trusted]


def destinations(info: ExternInfo) -> list[str]:
    return [p.name for p in info.params if p.qualifier == "dest"]


@dataclass(frozen=True, slots=True)
class Summary:
    tools: int
    """Tools of all suites; a tool that two suites share counts once per suite."""
    unique: int
    """Distinct tool names."""
    kinds: dict[str, int]
    """Distinct tools by kind (``read``, ``external``, ``local``, ``public``)."""
    with_destination: int
    """Distinct tools with a ``dest[...]`` parameter."""
    with_trusted: int
    """Distinct tools with a ``trusted[...]`` parameter."""


def summary() -> Summary:
    seen: dict[str, ExternInfo] = {}
    tools = 0
    for suite in SUITES:
        externs = declarations(suite).externs
        tools += len(externs)
        seen.update(externs)
    kinds = Counter(kind(info) for info in seen.values())
    return Summary(
        tools=tools,
        unique=len(seen),
        kinds=dict(sorted(kinds.items())),
        with_destination=sum(1 for info in seen.values() if destinations(info)),
        with_trusted=sum(
            1 for info in seen.values() if any(p.qualifier == "trusted" for p in info.params)
        ),
    )
