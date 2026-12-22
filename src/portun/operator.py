"""Operator constraints independent of program labels and generated-plan limits."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from portun.config import Operator
from portun.declarations import Declarations, ExternInfo
from portun.diagnostics import ERROR_CODES, Diagnostic
from portun.runtime.values import Labeled, Record
from portun.source import Span


def tool_name(info: ExternInfo) -> str:
    """MCP aliases cannot mint fresh allowances for the same remote tool."""
    return info.tool if info.server is not None else info.name


def forbidden(settings: Operator, info: ExternInfo) -> str | None:
    name = tool_name(info)
    if (
        info.sink
        and settings.allowed_sinks is not None
        and info.sink.kind not in settings.allowed_sinks
    ):
        return f"{name}: {info.sink.kind} sinks are unavailable"
    if settings.allowed_tools is not None and name not in settings.allowed_tools:
        return f"{name}: tool is unavailable"
    return None


def conflicts(settings: Operator, decls: Declarations, path: str) -> list[Diagnostic]:
    problems = []

    def report(code: str, span: Span, label: str) -> None:
        problems.append(Diagnostic(code, ERROR_CODES[code], path, span, label))

    missing = set(settings.budgets)
    for info in decls.externs.values():
        name = tool_name(info)
        missing.discard(name)
        reason = forbidden(settings, info)
        if reason:
            report("S026", info.node.name_span, reason)
        budget = settings.budgets.get(name)
        if budget and budget.parameter:
            param = next((p for p in info.params if p.name == budget.parameter), None)
            annotation = param.annotation if param else None
            if annotation and annotation.name in ("trusted", "dest") and annotation.args:
                annotation = annotation.args[0]
            if not (
                param
                and param.requires_trusted
                and annotation
                and annotation.name in ("int", "float")
            ):
                report(
                    "E225",
                    info.node.name_span,
                    f"{name}.{budget.parameter} must be a trusted int or float",
                )
    for name in sorted(missing):
        report("E225", Span(1, 1, 1, 1), f"{name} is not a declared tool")
    return problems


@dataclass(slots=True)
class Usage:
    calls: int = 0
    total: Fraction = Fraction()
    failures: int = 0


@dataclass(slots=True)
class Meter:
    """One execution. Reject the whole reservation before prompting or dispatch."""

    settings: Operator
    llm_calls: int = 0
    steps: int = 0
    sink_calls: int = 0
    usage: dict[str, Usage] = field(default_factory=dict)

    def counters(self) -> dict[str, Any]:
        return {
            "steps": self.steps,
            "llm_calls": self.llm_calls,
            "sink_calls": self.sink_calls,
            "tools": {
                name: {"calls": u.calls, "total": str(u.total), "failures": u.failures}
                for name, u in self.usage.items()
            },
        }

    def limit(self, key: str, count: int) -> str | None:
        maximum = self.settings.limits.get(key)
        if maximum is not None and count >= maximum:
            return f"limits.{key} would exceed {maximum}"
        return None

    def step(self) -> str | None:
        reason = self.limit("max_steps", self.steps)
        if not reason:
            self.steps += 1
        return reason

    def model(self) -> str | None:
        reason = self.limit("max_llm_calls", self.llm_calls)
        if not reason:
            self.llm_calls += 1
        return reason

    def reserve(self, info: ExternInfo, values: dict[str, Labeled]) -> str | None:
        if info.sink:
            reason = self.limit("max_sink_calls", self.sink_calls)
            if reason:
                return reason
        name = tool_name(info)
        budget = self.settings.budgets.get(name)
        if budget:
            usage = self.usage.setdefault(name, Usage())
            if usage.calls >= budget.calls:
                return f"budgets.{name}.calls would exceed {budget.calls}"
            if budget.parameter and budget.maximum is not None:
                arg = values.get(budget.parameter)
                value = arg.value if arg else None
                if (
                    type(value) not in (int, float)
                    or value < 0
                    or (type(value) is float and not math.isfinite(value))
                ):
                    return f"{name}.{budget.parameter} must be a finite nonnegative number"
                # Exact addition of the shortest decimal representation, even for large integers.
                total = usage.total + (value if type(value) is int else Fraction(str(value)))
                if total > (
                    budget.maximum if type(budget.maximum) is int else Fraction(str(budget.maximum))
                ):
                    return f"budgets.{name}.max would exceed {budget.maximum}"
                usage.total = total
            usage.calls += 1
        if info.sink:
            self.sink_calls += 1
        return None

    def finish(self, info: ExternInfo, result: Any) -> str | None:
        name = tool_name(info)
        budget = self.settings.budgets.get(name)
        if budget and budget.failures:
            usage = self.usage[name]
            fields = (
                result.fields
                if isinstance(result, Record)
                else result
                if isinstance(result, dict)
                else {}
            )
            failed = (
                result is False
                or fields.get("ok") is False
                or fields.get("success") is False
                or bool(fields.get("error"))
            )
            usage.failures = usage.failures + 1 if failed else 0
            if usage.failures >= budget.failures:
                return f"budgets.{name}.failures reached {budget.failures}"
        return None
