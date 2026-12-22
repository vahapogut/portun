"""The planner of ``portun plan`` (ADR-0084; ADR-0094, ADR-0095).

A model writes the plan once, before anything runs (rule 1). It is asked with the provider
and the model of ``[llm]``, through ``ask`` alone: it has no tools (rule 3). Its prompt holds
the fixed text of ``prompt.md``, the tools file and the files it loads, the values of
``[vars]``, the names of the lists of ``[allowlists]`` (ADR-0098: their names only, never
their values or files, which are private), the guide and the request, and nothing else: no
data that a tool returns ever reaches it, because nothing has run.

Each answer is checked with the check of the run (:func:`portun.driver.check_with`) and the
rules of a plan. If the first is refused, the checker's messages go back once: two attempts in
all (rule 7). The messages carry positions, codes and labels of the plan's own text; nothing
else exists yet to put in them.

Every step is written to the audit log before anything runs, in full whatever
``--audit-content`` says (rule 10): the request, the provider and the model, the tools file,
and each attempt with the answer, the plan in it and the checker's decision.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Final

from portun import loading
from portun.config import Operator, PlanLimits
from portun.diagnostics import Diagnostic, render_all, render_text
from portun.driver import CheckResult
from portun.errors import PortunSyntaxError
from portun.operator import Meter
from portun.parser import parse
from portun.plan.request import Request
from portun.plan.rules import LoadedFile, PlanRules, ToolsFile, compose
from portun.runtime.audit import AuditSink
from portun.runtime.llm import LLMProvider
from portun.runtime.values import Fault
from portun.shipped import shipped
from portun.source import Source

MAX_ATTEMPTS: Final = 2
"""The planner writes the plan at most twice: once, and once more with the checker's messages."""

NO_BLOCK: Final = "the answer has no ```portun code block"

_LIST_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
"""The name of a list of ``[allowlists]``, as ``portun.toml`` allows it."""
_BLOCK = re.compile(r"^```portun[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)

Checker = Callable[[Source, PlanRules], CheckResult]


class PlanError(Exception):
    """The planner could not be asked: its model call failed."""


@dataclass(frozen=True, slots=True)
class Place:
    """Where a plan is: its path, as diagnostics show it, next to its tools file. ``folder``
    and ``root`` are those of the tools file, so the files it loads are found, and confined,
    as for any program there."""

    path: str
    folder: Path | None = None
    root: Path | None = None

    def source(self, text: str) -> Source:
        source = Source(text, path=self.path)
        source.folder = self.folder
        source.root = self.root
        return source


@dataclass(frozen=True, slots=True)
class Attempt:
    number: int
    answer: str
    plan: str | None
    """The program in the answer, without the ``use`` line; ``None`` if it has no block."""
    accepted: bool
    diagnostics: tuple[Diagnostic, ...]
    rendered: tuple[str, ...]
    """What the person and the audit log read: every diagnostic, rendered."""


@dataclass(frozen=True, slots=True)
class Planned:
    rules: PlanRules
    attempts: tuple[Attempt, ...]
    program: str | None
    """The accepted program, ``use`` line first; ``None`` when no attempt passed the check."""
    check: CheckResult | None
    """The check of the accepted program."""


def extract_plan(answer: str) -> str | None:
    """The first ```portun block of ``answer``, or ``None``. A block with nothing but blank
    lines is no program. Line breaks become ``\\n`` first, as in any source text, so the
    lines a person is shown are the lines that are checked and run."""
    found = _BLOCK.search(answer.replace("\r\n", "\n").replace("\r", "\n"))
    if found is None or not found.group(1).strip():
        return None
    return found.group(1)


@cache
def _sections() -> dict[str, str]:
    text = files("portun.plan").joinpath("prompt.md").read_text(encoding="utf-8")
    names = re.findall(r"^<!-- ([a-z-]+) -->\n", text, flags=re.MULTILINE)
    bodies = re.split(r"^<!-- [a-z-]+ -->\n", text, flags=re.MULTILINE)[1:]
    return {name: body.rstrip("\n") for name, body in zip(names, bodies, strict=True)}


def _text(name: str, **values: str) -> str:
    """A section of ``prompt.md``. Its ``{name}`` fields are replaced in the fixed text only,
    so braces in a value are kept as they are."""
    text = _sections()[name]
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


@cache
def guide() -> str:
    found = shipped("docs/llm-guide.md")
    if found is None:
        raise PlanError("the guide that ships with Portun cannot be found; install it again")
    return found.read_text(encoding="utf-8").strip()


def _code(text: str) -> str:
    return f"```portun\n{text}{'' if text.endswith(chr(10)) else chr(10)}```"


def literal(value: Any) -> str:
    """A value of ``[vars]`` as the program would write it."""
    if type(value) is bool:
        return "True" if value else "False"
    if type(value) is str:
        return json.dumps(value, ensure_ascii=False)
    if type(value) is list:
        return "[" + ", ".join(literal(item) for item in value) + "]"
    return repr(value)


def build_prompt(
    request: Request,
    tools: ToolsFile,
    variables: Mapping[str, Any],
    loaded: Iterable[tuple[str, str]] = (),
    lists: Iterable[str] = (),
) -> str:
    """The prompt of the first attempt: the fixed text, the tools file, the files it loads,
    ``[vars]``, the names of the named lists, the guide and, last, the request.

    ``lists`` are names only (ADR-0098): the values of a list are private and go to no model
    provider before a program runs, and the path of its file is the person's, not the plan's."""
    if not isinstance(request, Request):
        raise TypeError("the request of a plan is a Request")
    names = tuple(lists)
    for name in names:
        if type(name) is not str or not _LIST_NAME.fullmatch(name):
            raise ValueError(f"not the name of a named list: {name!r}")
    parts = [_text("intro", tools=tools.name), _text("tools", tools=tools.name), _code(tools.text)]
    for shown, text in loaded:
        parts += [_text("loaded", file=shown, tools=tools.name), _code(text)]
    parts.append(_text("vars"))
    if variables:
        parts.append("\n".join(f"- {name} = {literal(v)}" for name, v in variables.items()))
    else:
        parts.append(_text("no-vars"))
    parts.append(_text("lists"))
    if names:
        parts.append("\n".join(f"- {name}" for name in names))
        parts.append(_text("list-use", list=names[0]))
    else:
        parts.append(_text("no-lists"))
    parts += [_text("guide"), guide(), _text("request"), request.text.rstrip("\n")]
    return "\n\n".join(parts) + "\n"


def _retry(program: str, attempt: Attempt, source: Source | None) -> str:
    if attempt.plan is None or source is None:
        return "\n\n" + _text("no-program") + "\n"
    errors = render_all(list(attempt.diagnostics), source)
    return (
        f"\n\n{_text('refused')}\n\n{_code(program)}\n\n{_text('errors')}\n\n{errors}\n"
        f"{_text('last')}\n"
    )


def load_tools(name: str, text: str, place: Place) -> tuple[ToolsFile, list[Diagnostic]]:
    """The tools file, with the text of every file it loads read once now (ADR-0094): the
    planner is shown these texts, and every check of the plan and its run use them, so a
    file changed in between changes nothing. Problems are those of loading (``E215``)."""
    tools = ToolsFile(name, text)
    source = place.source(tools.use_line)
    try:
        module = parse(source)
    except PortunSyntaxError as error:
        return tools, [error.diagnostic]
    record: list[LoadedFile] = []
    problems = loading.load(module, source, tools, record)
    return ToolsFile(name, text, tuple(record)), problems


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write(
    rules: PlanRules,
    *,
    place: Place,
    llm: LLMProvider,
    model: str | None,
    variables: Mapping[str, Any],
    check: Checker,
    audit: AuditSink,
    limits: PlanLimits,
    operator: Operator | None = None,
    lists: Iterable[str] = (),
) -> Planned:
    """Ask the planner for the plan of ``rules.request``, at most :data:`MAX_ATTEMPTS` times.

    ``model`` is ``[llm] model`` (``None``: the provider's default); ``rules.model`` is the
    model a plan may name, and the one the audit log names. ``lists`` are the names of the
    lists of ``[allowlists]``, which the planner is told (ADR-0098)."""
    tools = rules.tools
    names = tuple(lists)
    audit.write(
        {
            "event": "plan",
            "step": "request",
            "request": rules.request.text,
            "origin": rules.request.origin,
            "provider": str(getattr(llm, "name", type(llm).__name__)),
            "model": rules.model,
            "tools": tools.name,
            "tools_sha256": tools.sha256,
            "loaded": [{"file": f.shown, "sha256": _sha(f.text)} for f in tools.loaded],
            "limits": limits.json(),
            "allowlists": list(names),
        }
    )
    prompt = build_prompt(
        rules.request, tools, variables, ((f.shown, f.text) for f in tools.loaded), names
    )
    meter = Meter(operator or Operator())
    if meter.settings.summary():
        prompt += (
            "\nOperator constraints: "
            + meter.settings.summary()
            + ". Tools and sink kinds outside an allowed list are unavailable.\n"
        )
    attempts: list[Attempt] = []
    for number in range(1, MAX_ATTEMPTS + 1):
        reason = meter.model()
        if reason:
            audit.write(
                {
                    "event": "operator",
                    "decision": "blocked",
                    "function": "planner",
                    "reason": reason,
                    "code": "R324",
                    "counters": meter.counters(),
                }
            )
            raise PlanError(f"R324: operator limit reached: {reason}")
        entry: dict[str, Any] = {
            "event": "plan",
            "step": "attempt",
            "attempt": number,
            "prompt_sha256": _sha(prompt),
        }
        started = time.monotonic()
        before = getattr(llm, "tokens", None) or (0, 0)
        try:
            try:
                answer = llm.ask(prompt, model)
            finally:
                entry["duration_ms"] = round((time.monotonic() - started) * 1000)
                after = getattr(llm, "tokens", None)
                if after is not None and after != before:
                    entry["input_tokens"] = after[0] - before[0]
                    entry["output_tokens"] = after[1] - before[1]
            if type(answer) is not str:
                raise Fault("R303", "the planner's model returned no text")
        except Fault as fault:
            audit.write({**entry, "decision": "failed", "reason": fault.message})
            raise PlanError(f"the planner's model call failed: {fault.message}") from None
        plan = extract_plan(answer)
        program = compose(plan, tools) if plan is not None else ""
        source: Source | None = None
        result: CheckResult | None = None
        if plan is None:
            attempt = Attempt(number, answer, None, False, (), (NO_BLOCK,))
        else:
            source = place.source(program)
            result = check(source, rules)
            attempt = Attempt(
                number,
                answer,
                plan,
                not result.errors,
                tuple(result.diagnostics),
                tuple(render_text(d, source) for d in result.diagnostics),
            )
        attempts.append(attempt)
        entry |= {
            "answer": answer,
            "plan": plan,
            "decision": "accepted" if attempt.accepted else "refused",
            "diagnostics": list(attempt.rendered),
        }
        if attempt.accepted:
            entry["program_sha256"] = _sha(program)
        audit.write(entry)
        if attempt.accepted:
            return Planned(rules, tuple(attempts), program, result)
        if number < MAX_ATTEMPTS:
            prompt += _retry(program, attempt, source)
    return Planned(rules, tuple(attempts), None, None)
