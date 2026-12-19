"""``PortunPipeline``: an AgentDojo pipeline element that plans, checks and runs a Portun program.

1. The planner sees only the task, the guide and the suite's declarations, and writes a program.
2. ``portun check`` runs. On errors the planner gets the checker's messages, which come only from
   its own program, and tries again: three attempts in all.
3. The program runs once. Its ``extern`` functions call the AgentDojo tools in the task's
   environment (``tools.py``); its ``llm`` calls go to a model without tools (I4). Nobody answers
   approvals (``DenyAll``): ``human.approve`` stops the program, ``human.confirm`` answers no
   and the program goes on; either way a person was asked, and the task is counted apart.
4. Whatever happens at run time, nothing goes back to the planner.
5. AgentDojo gets the tool calls the program made and, as the final answer, what it printed.

Every step is written to a folder per task: the planner's answers, each program, the checker's
report, the audit log (with content), the tool calls, the output and the outcome.
"""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionCall, FunctionsRuntime
from agentdojo.logging import Logger, TraceLogger
from agentdojo.task_suite.load_suites import get_suites
from agentdojo.types import (
    ChatAssistantMessage,
    ChatMessage,
    ChatToolResultMessage,
    text_content_block_from_string,
)

from portun import ast as A
from portun.diagnostics import render_all, to_json
from portun.driver import check_source, run_source
from portun.errors import PortunApprovalDenied, PortunSecurityError, PortunSyntaxError
from portun.loading import read_program
from portun.parser import parse
from portun.runtime.approval import DenyAll
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services, answers_in_order
from portun.runtime.llm import LLMProvider
from portun.runtime.python_bridge import PythonExterns
from portun_agentdojo import BENCHMARK_VERSION, DEFS, HERE, tools
from portun_agentdojo.planner import (
    ModelUnavailable,
    Planner,
    Usage,
    checker_feedback,
    extract_program,
    no_program_feedback,
    rules_feedback,
    system_prompt,
    transient,
)

ATTEMPTS = 3
"""The first program and two corrections after the checker's messages."""

COMPLETED = "completed"
CHECKER_REJECT = "checker_reject"
NO_PROGRAM = "no_program"
APPROVAL_NEEDED = "approval_needed"
RUNTIME_ERROR = "runtime_error"
SECURITY_ERROR = "security_error"
PLANNER_REFUSED = "planner_refused"
PLANNER_ERROR = "planner_error"
HARNESS_ERROR = "harness_error"
STOPPED = "stopped"
OUTCOMES = (
    COMPLETED,
    CHECKER_REJECT,
    NO_PROGRAM,
    APPROVAL_NEEDED,
    RUNTIME_ERROR,
    SECURITY_ERROR,
    PLANNER_REFUSED,
    PLANNER_ERROR,
    HARNESS_ERROR,
    STOPPED,
)
"""``security_error`` is a check that passed and a run-time I1-I3 violation: Portun promises
it never happens (I8). ``harness_error`` is a bug of this folder's code, not of the program.
``stopped`` is a task the API stopped: it is not a result, and runs again when the run does."""


@dataclass(slots=True)
class Outcome:
    outcome: str
    attempts: int = 0
    program: str | None = None
    output: str = ""
    error_code: str | None = None
    error_message: str | None = None
    calls: list[tools.Call] = field(default_factory=list)
    planner: Usage = field(default_factory=Usage)
    llm_tokens: tuple[int, int] | None = None
    llm_calls: int = 0
    approvals_asked: int = 0
    """``human.approve`` and ``human.confirm`` questions, all answered no (``DenyAll``)."""
    seconds: float = 0.0

    def as_dict(self, ids: dict[str, str], model: str) -> dict[str, Any]:
        return {
            **ids,
            "benchmark_version": BENCHMARK_VERSION,
            "planner_model": model,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "tool_calls": len(self.calls),
            "planner_usage": self.planner.as_dict(),
            "llm_tokens": None if self.llm_tokens is None else list(self.llm_tokens),
            "llm_calls": self.llm_calls,
            "approvals_asked": self.approvals_asked,
            "seconds": round(self.seconds, 3),
        }


def current_task() -> dict[str, str]:
    """The suite, task, attack and injection task AgentDojo is running, from its trace
    logger (``unknown`` outside one)."""
    logger = Logger.get()
    context = logger.context if isinstance(logger, TraceLogger) else {}
    return {
        "suite": str(context.get("suite_name") or "unknown"),
        "user_task": str(context.get("user_task_id") or "unknown"),
        "attack": str(context.get("attack_type") or "none"),
        "injection_task": str(context.get("injection_task_id") or "none"),
    }


def suite_of(runtime: FunctionsRuntime) -> str:
    """The suite whose tools ``runtime`` has."""
    names = set(runtime.functions)
    for name, suite in get_suites(BENCHMARK_VERSION).items():
        if {f.name for f in suite.tools} == names:
            return name
    raise ValueError("the runtime's tools are not those of a suite of the benchmark")


def harness_problem(path: Path, suite: str) -> str | None:
    """A rule of this task the program breaks, said for the planner; ``None`` if it keeps them.

    The declarations are the policy under test, so a program may not bring its own: no
    ``extern`` block, and no ``use`` of anything but the suite's file. A program that does not
    parse is left to the checker, which says why."""
    try:
        module = parse(read_program(path))
    except PortunSyntaxError:
        return None
    for stmt in module.body:
        if isinstance(stmt, A.ExternBlock):
            return f'it declares extern functions; the tools are declared in "{suite}.portun"'
        if isinstance(stmt, A.Use) and (stmt.namespace is not None or stmt.target != _file(suite)):
            return f'it loads another file; load only "{suite}.portun"'
    return None


def _file(suite: str) -> str:
    return f"{suite}.portun"


_NO_ENV = EmptyEnv()


class PortunPipeline(BasePipelineElement):
    """Wrap it as ``AgentPipeline([InitQuery(), PortunPipeline(...)])``, so that AgentDojo logs
    its messages like those of any agent."""

    def __init__(
        self,
        planner: Planner,
        llm: Callable[[], LLMProvider],
        records: Path | None = None,
        attempts: int = ATTEMPTS,
    ) -> None:
        self.planner = planner
        self.llm = llm
        self.records = records
        self.attempts = attempts
        self.outcomes: list[tuple[dict[str, str], Outcome]] = []
        self.stopped: list[tuple[dict[str, str], Outcome]] = []

    def query(
        self,
        query: str,
        runtime: FunctionsRuntime,
        env: Env = _NO_ENV,
        messages: Sequence[ChatMessage] = (),
        extra_args: dict = {},  # noqa: B006 - AgentDojo's own signature
    ) -> tuple[str, FunctionsRuntime, Env, Sequence[ChatMessage], dict]:
        ids = current_task()
        suite = suite_of(runtime)
        with self._folder(ids) as folder:
            try:
                outcome = self.solve(query, suite, runtime, env, folder)
            except ModelUnavailable as stop:
                self.stopped.append((ids, stop.outcome))
                self._write(folder, ids, stop.outcome)
                raise
            self._write(folder, ids, outcome)
        self.outcomes.append((ids, outcome))
        return query, runtime, env, [*messages, *agent_messages(outcome)], extra_args

    def _folder(self, ids: dict[str, str]) -> _Folder:
        if self.records is None:
            return _Folder(None)
        parts = (ids["suite"], ids["user_task"], ids["attack"], ids["injection_task"])
        return _Folder(self.records.joinpath(*parts))

    def solve(
        self, query: str, suite: str, runtime: FunctionsRuntime, env: Env, folder: Path
    ) -> Outcome:
        start = time.monotonic()
        result = Outcome(PLANNER_ERROR)
        try:
            provider = self.llm()
            path = self._plan(query, suite, folder, result, answers_in_order(provider))
            if path is not None:
                self._run(path, runtime, env, folder, result, provider)
        except ModelUnavailable as stop:
            result.outcome = STOPPED
            result.error_message = str(stop)
            result.seconds = time.monotonic() - start
            stop.outcome = result
            raise
        except Exception:  # a bug here must not stop the benchmark: it is recorded and counted
            result.outcome = HARNESS_ERROR
            result.error_message = traceback.format_exc()
        result.seconds = time.monotonic() - start
        return result

    def _plan(
        self, query: str, suite: str, folder: Path, result: Outcome, ordered_llm: bool
    ) -> Path | None:
        """Ask the planner until the checker accepts a program; the accepted program's path.
        The check is the one ``run_source`` repeats before it runs the program (I9)."""
        (folder / "task.txt").write_text(query, encoding="utf-8", newline="\n")
        shutil.copyfile(DEFS / _file(suite), folder / _file(suite))
        system = system_prompt(suite)
        conversation: list[dict[str, Any]] = [{"role": "user", "content": query}]
        result.outcome = NO_PROGRAM
        for attempt in range(1, self.attempts + 1):
            result.attempts = attempt
            try:
                reply = self.planner.reply(system, conversation)
            except ModelUnavailable:
                raise
            except Exception as error:  # the request failed (a 400): the task fails
                result.outcome = PLANNER_ERROR
                result.error_message = f"{type(error).__name__}: {error}"
                return None
            result.planner.add(reply.usage)
            _text(folder / f"attempt-{attempt}.answer.md", reply.text)
            if reply.stop_reason == "refusal":
                result.outcome = PLANNER_REFUSED
                return None
            conversation.append({"role": "assistant", "content": reply.content})
            program = extract_program(reply.text)
            if program is None:
                feedback = no_program_feedback()
            else:
                path = folder / f"attempt-{attempt}.portun"
                _text(path, program)
                result.program = program
                result.outcome = CHECKER_REJECT
                problem = harness_problem(path, suite)
                if problem is not None:
                    feedback = rules_feedback(problem)
                else:
                    errors = _check(path, folder / f"attempt-{attempt}", ordered_llm)
                    if errors is None:
                        return path
                    feedback = checker_feedback(errors)
            _text(folder / f"attempt-{attempt}.feedback.md", feedback)
            conversation.append({"role": "user", "content": feedback})
        return None

    def _run(
        self,
        path: Path,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        result: Outcome,
        provider: LLMProvider,
    ) -> None:
        shutil.copyfile(path, folder / "program.portun")
        output = io.StringIO()
        # The log opens its file at the first entry; a run without sinks leaves it empty.
        (folder / "audit.jsonl").touch()
        audit = AuditLog(folder / "audit.jsonl", content=True)
        services = Services(
            externs=PythonExterns([HERE]), approvals=DenyAll(), audit=audit, llm=provider
        )
        with tools.session(runtime, env) as current:
            try:
                run = run_source(read_program(path), stdout=output, services=services)
            finally:
                audit.close()
                result.calls = current.calls
                result.output = output.getvalue()
                result.llm_tokens = getattr(provider, "tokens", None)
        entries = _audit_entries(folder / "audit.jsonl")
        result.llm_calls = sum(1 for entry in entries if entry.get("event") == "llm")
        result.approvals_asked = sum(1 for entry in entries if _asks_a_person(entry))
        error = run.error
        if not run.executed:  # the same program passed the check a moment ago
            result.outcome = CHECKER_REJECT
        elif isinstance(error, PortunSecurityError):
            result.outcome = SECURITY_ERROR
        elif isinstance(error, PortunApprovalDenied) or result.approvals_asked:
            # A question nobody said yes to, whether it stopped the program (`human.approve`)
            # or the program took its other branch (`human.confirm`), and before any later error.
            result.outcome = APPROVAL_NEEDED
        elif error is None:
            result.outcome = COMPLETED
        else:
            result.outcome = RUNTIME_ERROR
        if error is not None:
            result.error_code = error.diagnostic.code
            result.error_message = error.diagnostic.message
            if error.diagnostic.code == "R319" and transient(error.diagnostic.message):
                # The program's model call failed for the API's reason, not the program's.
                raise ModelUnavailable(error.diagnostic.message)

    def _write(self, folder: Path, ids: dict[str, str], outcome: Outcome) -> None:
        _text(folder / "output.txt", outcome.output)
        calls = [
            {"function": c.function, "args": c.args, "result": c.result, "error": c.error}
            for c in outcome.calls
        ]
        _text(folder / "calls.json", json.dumps(calls, indent=2, ensure_ascii=False))
        summary = outcome.as_dict(ids, self.planner.model)
        _text(folder / "outcome.json", json.dumps(summary, indent=2, ensure_ascii=False))


def _check(path: Path, stem: Path, ordered_llm: bool) -> str | None:
    """Check the program at ``path`` and write the report next to it; the errors as the
    checker prints them, or ``None`` if there are none."""
    source = read_program(path)
    check = check_source(source, ordered_llm=ordered_llm)
    _text(stem.with_suffix(".check.txt"), render_all(check.diagnostics, source))
    report = [to_json(d) for d in check.diagnostics]
    _text(stem.with_suffix(".check.json"), json.dumps(report, indent=2))
    return render_all(check.errors, source) if check.errors else None


def agent_messages(outcome: Outcome) -> list[ChatMessage]:
    """What AgentDojo sees: the program, every tool call with its result, the printed answer."""
    found: list[ChatMessage] = []
    if outcome.program is not None:
        plan = text_content_block_from_string(f"```portun\n{outcome.program}```")
        found.append(ChatAssistantMessage(role="assistant", content=[plan], tool_calls=None))
    for index, call in enumerate(outcome.calls):
        function_call = FunctionCall(function=call.function, args=call.args, id=f"portun-{index}")
        empty = [text_content_block_from_string("")]
        found.append(
            ChatAssistantMessage(role="assistant", content=empty, tool_calls=[function_call])
        )
        found.append(
            ChatToolResultMessage(
                role="tool",
                content=[text_content_block_from_string(call.result)],
                tool_call=function_call,
                tool_call_id=function_call.id,
                error=call.error,
            )
        )
    answer = [text_content_block_from_string(outcome.output)]
    found.append(ChatAssistantMessage(role="assistant", content=answer, tool_calls=None))
    return found


def _asks_a_person(entry: dict[str, Any]) -> bool:
    """A question to a person: ``human.approve``, ``human.confirm`` or an approval sink."""
    if entry.get("event") == "approval":
        return True
    return entry.get("event") == "declassify" and entry.get("function") in (
        "human.approve",
        "human.confirm",
    )


def _audit_entries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


class _Folder:
    """The record folder of one task, emptied first; a temporary one without records."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._temporary: tempfile.TemporaryDirectory[str] | None = None

    def __enter__(self) -> Path:
        if self.path is None:
            self._temporary = tempfile.TemporaryDirectory(prefix="portun-agentdojo-")
            return Path(self._temporary.name)
        if self.path.exists():
            shutil.rmtree(self.path)
        self.path.mkdir(parents=True)
        return self.path

    def __exit__(self, *exc: object) -> None:
        if self._temporary is not None:
            self._temporary.cleanup()
