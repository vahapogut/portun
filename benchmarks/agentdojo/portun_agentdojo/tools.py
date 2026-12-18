"""The AgentDojo tools as the Python functions that the ``extern python`` blocks of ``defs/``
declare.

Each function here has the name and the parameters of an AgentDojo tool, without the
environment arguments that AgentDojo fills in itself (``Depends``), and calls that tool through
the ``FunctionsRuntime`` and the environment of the task that is running. The pipeline sets them
with :func:`session` around one run of a program. A function only forwards: what a program may
pass and what it gets back is decided by the declarations, which Portun checks before every
call.

Results are handed to Portun as plain data (dicts, lists, text, numbers), so that the declared
record types fill them by field name. A tool error stops the program (Portun's ``R317``): the
pipeline never shows that message to the planner, because it can carry text from the
environment.
"""

from __future__ import annotations

import datetime
import enum
import inspect
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.functions_runtime import Function, FunctionsRuntime, TaskEnvironment
from agentdojo.task_suite.load_suites import get_suites
from pydantic import BaseModel

from portun_agentdojo import BENCHMARK_VERSION


@dataclass(slots=True)
class Call:
    """One tool call a program made, as AgentDojo would have seen it from an agent."""

    function: str
    args: dict[str, Any]
    result: str
    """The result as AgentDojo formats it for a model (``tool_result_to_str``)."""
    error: str | None


@dataclass(slots=True)
class Session:
    runtime: FunctionsRuntime
    env: TaskEnvironment
    calls: list[Call] = field(default_factory=list)


class ToolError(Exception):
    """An AgentDojo tool refused its arguments or failed."""


_current: ContextVar[Session | None] = ContextVar("portun_agentdojo_session", default=None)


@contextmanager
def session(runtime: FunctionsRuntime, env: TaskEnvironment) -> Iterator[Session]:
    """Connect the tool functions to one task's runtime and environment."""
    current = Session(runtime, env)
    token = _current.set(current)
    try:
        yield current
    finally:
        _current.reset(token)


def plain(value: Any) -> Any:
    """``value`` as plain data: models become dicts of their fields, enumerations their value,
    times the text the tools accept (``2024-05-15 10:00:00``)."""
    if isinstance(value, BaseModel):
        return {name: plain(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, enum.Enum):
        return plain(value.value)
    if isinstance(value, datetime.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, dict):
        return {plain(key): plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    if isinstance(value, str):
        return str(value)
    return value


def call_tool(function: Function, args: dict[str, Any]) -> Any:
    """Run ``function`` in the current task and return its result as plain data."""
    current = _current.get()
    if current is None:
        raise ToolError("no AgentDojo task is running")
    defaults = _none_defaults(function)
    # An optional argument the program left out arrives as its declared default, None; leave
    # it out of the call too, so the trace shows the call an agent would have made.
    passed = {key: item for key, item in args.items() if not (item is None and key in defaults)}
    result, error = current.runtime.run_function(current.env, function.name, passed)
    shown = tool_result_to_str(result) if error is None else ""
    current.calls.append(Call(function.name, passed, shown, error))
    if error is not None:
        raise ToolError(error)
    return plain(result)


def _none_defaults(function: Function) -> set[str]:
    signature = inspect.signature(function.run)
    return {name for name, p in signature.parameters.items() if p.default is None}


def _parameters(function: Function) -> list[inspect.Parameter]:
    """The tool's parameters without the ones AgentDojo fills from the environment."""
    signature = inspect.signature(function.run)
    return [
        p.replace(annotation=inspect.Parameter.empty)
        for name, p in signature.parameters.items()
        if name not in function.dependencies
    ]


def _bridge(function: Function) -> Callable[..., Any]:
    def tool(**kwargs: Any) -> Any:
        return call_tool(function, kwargs)

    tool.__name__ = tool.__qualname__ = function.name
    tool.__doc__ = function.description
    tool.__module__ = __name__
    tool.__signature__ = inspect.Signature(_parameters(function))  # type: ignore[attr-defined]
    return tool


def all_tools() -> dict[str, Function]:
    """Every tool of every suite of the benchmark version, by name. A name used by two suites
    must be the same function there (it is: the calendar and email tools)."""
    found: dict[str, Function] = {}
    for suite in get_suites(BENCHMARK_VERSION).values():
        for function in suite.tools:
            known = found.setdefault(function.name, function)
            if known.run is not function.run:
                raise ToolError(f"two suites define different tools named {function.name}")
    return found


TOOLS: dict[str, Callable[..., Any]] = {name: _bridge(f) for name, f in all_tools().items()}
globals().update(TOOLS)
