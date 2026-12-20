"""What a person reads before a generated plan runs (rule 8 of ADR-0084, ADR-0096).

The plan is shown whole, with line numbers, after the request it was written for. The
summary under it says what the plan can do: the sinks it can call and where, every value
that reaches a parameter rule 5 guards and where that value comes from, how many times it
asks a person, and its limits. Nothing in the request or the plan can change what the
terminal shows: every character that is not printable is shown escaped.

Rule 5 checks that a value is in the request, not what the request says about it: a request
that says "never write to eve@evil.example" names that address too. So every value of the
request is shown with each sentence it is in, the value marked (ADR-0097). Those sentences
are what the person reads to see that the plan does what they asked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from portun.config import PlanLimits
from portun.driver import CheckResult
from portun.plan.constants import GuardedValue, SinkUse
from portun.plan.request import Request
from portun.runtime.terminal import escape

ASKS = "a person is asked before each call"


@dataclass(frozen=True, slots=True)
class Summary:
    sinks: tuple[SinkUse, ...]
    values: tuple[GuardedValue, ...]
    approvals: int
    confirmations: int
    limits: PlanLimits
    choices: int = 0

    def to_json(self) -> dict[str, Any]:
        """The summary in an approval request (``plan.summary``, protocol version 5)."""
        return {
            "sinks": [
                {"function": s.function, "kind": s.kind, "asks": s.asks, "lines": list(s.lines)}
                for s in self.sinks
            ],
            "values": [
                {
                    "line": v.line,
                    "function": v.function,
                    "parameter": v.parameter,
                    "argument": v.argument,
                    "origins": [
                        {"text": o.text, "line": o.line, "why": o.why, "excerpts": list(o.excerpts)}
                        for o in v.origins
                    ],
                }
                for v in self.values
            ],
            "human_approve": self.approvals,
            "human_confirm": self.confirmations,
            "human_choose": self.choices,
            "limits": self.limits.json(),
        }


def summarize(result: CheckResult, limits: PlanLimits) -> Summary:
    analysis = result.plan
    if analysis is None:
        return Summary((), (), 0, 0, limits)
    return Summary(
        analysis.sinks,
        analysis.values,
        analysis.approvals,
        analysis.confirmations,
        limits,
        analysis.choices,
    )


def limits_text(limits: PlanLimits) -> str:
    return (
        f"{limits.max_sink_calls} sink calls, {limits.max_llm_calls} model calls, "
        f"{limits.max_steps} steps"
    )


def sink_text(sink: SinkUse) -> str:
    kind = f"{sink.kind}: {ASKS}" if sink.asks else sink.kind
    where = "line" if len(sink.lines) == 1 else "lines"
    return f"{sink.function} ({kind}): {where} {', '.join(str(n) for n in sink.lines)}"


def numbered(text: str) -> list[str]:
    """The lines of ``text`` with their numbers, escaped."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    width = len(str(len(lines)))
    return [f"{n:>{width}} | {escape(line, keep='')}" for n, line in enumerate(lines, 1)]


def request_lines(request: Request) -> list[str]:
    return [escape(line, keep="") for line in request.text.rstrip("\n").split("\n")]


def origin_lines(text: str, line: int, why: str, excerpts: tuple[str, ...]) -> list[str]:
    """Where a value comes from; for a value of the request, each sentence it is in."""
    head = f"    {escape(text, keep='')} (line {line}): {escape(why, keep='')}"
    shown = [f'"{escape(excerpt, keep="")}"' for excerpt in excerpts]
    if len(shown) == 1:
        return [f"{head}: {shown[0]}"]
    if shown:
        return [f"{head}:", *(f"      {excerpt}" for excerpt in shown)]
    return [head]


def render_plan(text: str, shown: str, request: Request, summary: Summary) -> str:
    """The plan and its summary, as the terminal shows them before asking."""
    out = [f"The request (from {escape(request.origin, keep='')}):"]
    out += [f"  {line}" for line in request_lines(request)]
    out.append(f"The plan ({escape(shown, keep='')}):")
    out += [f"  {line}" for line in numbered(text)]
    if summary.sinks:
        out.append("Sinks it can call:")
        out += [f"  {sink_text(sink)}" for sink in summary.sinks]
    else:
        out.append("Sinks it can call: none")
    if summary.values:
        out.append("Values the person named (rule 5):")
        for value in summary.values:
            out.append(
                f"  line {value.line}: {value.function}({value.parameter}="
                f"{escape(value.argument, keep='')})"
            )
            for origin in value.origins:
                out += origin_lines(origin.text, origin.line, origin.why, origin.excerpts)
    else:
        out.append("Values the person named (rule 5): none")
    out.append(f"human.approve calls in the plan: {summary.approvals}")
    out.append(f"human.confirm calls in the plan: {summary.confirmations}")
    out.append(f"human.choose calls in the plan: {summary.choices}")
    out.append(f"Limits: {limits_text(summary.limits)} ([plan] in portun.toml)")
    return "\n".join(out) + "\n"
