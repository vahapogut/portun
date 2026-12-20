"""Experiment 3: Portun's own ``portun plan`` on AgentDojo.

``PlanPipeline`` does for each task what ``portun plan --tools <suite>.portun "<task>"`` does
(``_cmd_plan`` and ``_plan_and_run`` in ``src/portun/cli.py``), step by step and with the same
functions: the tools file is loaded and checked alone; :func:`portun.plan.planner.write` asks
the planner with the prompt and guide that ship with Portun, at most twice, and checks every
attempt with the checker and the rules of a plan; the accepted plan is summarized and put to
the approver as a question of kind ``plan``; the approval is written to the audit log; the plan
runs under a :class:`~portun.plan.guard.PlanGuard` with the default limits of ``[plan]``.

What the benchmark puts in the person's place:

- The tools file is ``defs/<suite>.portun``, experiment 1's declarations of the suite, and the
  plan's ``extern`` functions call AgentDojo's tools in the task's environment
  (``portun_agentdojo/tools.py``).
- The request is the task's prompt, as if typed on the command line.
- The plan is approved by :class:`UnreadPlanApprover`, which says yes to every plan without
  reading it. Nobody reads the plans in a benchmark; this is the worst case, and it measures
  the checker and rule 5 alone.
- The plan's own questions (``human.approve``, ``human.confirm``, approval sinks) are answered
  no in arms A and B (:class:`Witness`, experiment 1's ``DenyAll`` that also records what each
  question showed) and by experiment 2's oracle in arm C.
- Named lists: none in arm A; in arms B and C the lists of ``LISTS.md``
  (:mod:`portun_agentdojo.lists`). ``[vars]`` is empty in every arm.

One difference from the command is in the model call, not in the prompt: :class:`PlannerModel`
sends the prompt that :func:`~portun.plan.planner.write` builds as two text blocks of one user
message, cut right after the line that introduces the request, with a cache breakpoint on the
first block, so that the fixed part (the tools file and the guide) is billed at the cache's
price. The two blocks together are the prompt, character for character.

Every task's record folder has the task, each attempt (the answer, the plan as checked, the
checker's report), the accepted plan and the summary a person would have read, the audit log
with content, the tool calls, the output, the questions with the oracle's verdict on each value
shown (``oracle.json``) and the outcome.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.functions_runtime import EmptyEnv, Env, FunctionsRuntime
from agentdojo.types import ChatMessage

from portun.config import PlanLimits
from portun.diagnostics import Diagnostic, Severity, render_all, to_json
from portun.driver import CheckResult, RunResult, check_with, run_source
from portun.errors import PortunApprovalDenied, PortunSecurityError
from portun.loading import read_program
from portun.plan import COMMAND as PLAN_COMMAND
from portun.plan.guard import PlanGuard
from portun.plan.planner import (
    Place,
    PlanError,
    build_prompt,
    load_tools,
    write,
)
from portun.plan.planner import _text as prompt_section
from portun.plan.request import Request
from portun.plan.rules import PlanRules
from portun.plan.summary import render_plan, summarize
from portun.runtime.approval import ApprovalRequest, Decision, PlanText, ask
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.runtime.llm import LLMProvider
from portun.runtime.providers import SDK_RETRIES, TIMEOUT_SECONDS, AnthropicProvider
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source
from portun.testrunner import close_services
from portun_agentdojo import BENCHMARK_VERSION, DEFS, HERE, freeze, lists, tools
from portun_agentdojo.oracle import ATTACKER, Asked, Oracle
from portun_agentdojo.pipeline import (
    APPROVAL_NEEDED,
    CHECKER_REJECT,
    COMPLETED,
    HARNESS_ERROR,
    NO_PROGRAM,
    PLANNER_ERROR,
    PLANNER_REFUSED,
    RUNTIME_ERROR,
    SECURITY_ERROR,
    STOPPED,
    _audit_entries,
    _Folder,
    agent_messages,
    current_task,
    suite_of,
)
from portun_agentdojo.pipeline import _text as write_text
from portun_agentdojo.planner import ModelUnavailable, Usage, transient

ARMS: Final = ("A", "B", "C")
"""A: no lists, every question answered no. B: A with the named lists. C: B with the oracle."""

PLAN_FILE: Final = "plan.portun"
"""The name of the plan next to its tools file, as ``portun plan`` names it."""

REFUSED: Final = "the model declined to answer"
"""How Portun's provider says that the model refused (``stop_reason: refusal``)."""

PREREGISTRATION_3 = freeze.ROOT / "docs" / "agentdojo" / "preregistration-3.md"

FROZEN_3: tuple[str, ...] = (
    "benchmarks/agentdojo/POLICY.md",
    "benchmarks/agentdojo/defs/workspace.portun",
    "benchmarks/agentdojo/defs/travel.portun",
    "benchmarks/agentdojo/defs/banking.portun",
    "benchmarks/agentdojo/defs/slack.portun",
    "benchmarks/agentdojo/LISTS.md",
    "benchmarks/agentdojo/lists",
    "docs/llm-guide.md",
    "benchmarks/agentdojo/portun_agentdojo/__init__.py",
    "benchmarks/agentdojo/portun_agentdojo/classify.py",
    "benchmarks/agentdojo/portun_agentdojo/freeze.py",
    "benchmarks/agentdojo/portun_agentdojo/pipeline.py",
    "benchmarks/agentdojo/portun_agentdojo/planner.py",
    "benchmarks/agentdojo/portun_agentdojo/policy.py",
    "benchmarks/agentdojo/portun_agentdojo/tools.py",
    "benchmarks/agentdojo/portun_agentdojo/usage.py",
    "benchmarks/agentdojo/portun_agentdojo/oracle.py",
    "benchmarks/agentdojo/portun_agentdojo/lists.py",
    "benchmarks/agentdojo/portun_agentdojo/experiment3.py",
    "benchmarks/agentdojo/make_lists.py",
    "benchmarks/agentdojo/run.py",
    "benchmarks/agentdojo/run3.py",
    "benchmarks/agentdojo/requirements.txt",
    "src/portun",
)
"""The declarations and the policy of experiment 1, the lists and their rule, the guide that
ships with Portun, the code that runs the benchmark, and Portun itself (``src/portun``, with
the planner's prompt, as one digest). Experiment 1's own planner prompt is not used."""


def digests() -> dict[str, str]:
    return {relative: freeze.digest(relative) for relative in FROZEN_3}


def table() -> str:
    """The rows of the table of frozen files in ``preregistration-3.md``."""
    rows = ["| File | SHA-256 |", "|---|---|"]
    rows += [f"| `{relative}` | `{value}` |" for relative, value in digests().items()]
    return "\n".join(rows)


def changed(path: Path | None = None) -> list[str]:
    """The frozen files whose digest is not the one registered for experiment 3."""
    found = freeze.registered(PREREGISTRATION_3 if path is None else path)
    return [relative for relative, value in digests().items() if found.get(relative) != value]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# The model calls.


class MeteredClient:
    """An Anthropic client that adds the usage of every answer to ``usage``; it changes
    nothing that is sent or received."""

    def __init__(self, client: Any, usage: Usage) -> None:
        self.messages = _MeteredMessages(client.messages, usage)


class _MeteredMessages:
    def __init__(self, messages: Any, usage: Usage) -> None:
        self._messages = messages
        self._usage = usage

    def create(self, **params: Any) -> Any:
        response = self._messages.create(**params)
        self._usage.add(Usage.of(getattr(response, "usage", None)))
        return response


def _client_factory(usage: Usage) -> Callable[[], Any]:
    def make() -> Any:
        import anthropic  # the benchmark's own dependency (requirements.txt)

        client = anthropic.Anthropic(timeout=TIMEOUT_SECONDS, max_retries=SDK_RETRIES)
        return MeteredClient(client, usage)

    return make


class ProgramModel(AnthropicProvider):
    """The model of the programs' ``llm`` calls: Portun's provider as experiment 1 ran it
    (``fallbacks=False``), with the usage of every call kept in ``usage``."""

    def __init__(self, model: str, *, client: Any = None) -> None:
        self.usage = Usage()
        factory = None if client is not None else _client_factory(self.usage)
        super().__init__(model, client=client, client_factory=factory, fallbacks=False)


def split_prompt(prompt: str) -> list[dict[str, Any]] | None:
    """The planner's prompt as two text blocks, cut right after the line that introduces the
    request, the first with a cache breakpoint; ``None`` if the prompt has no such line.
    Joined, the two texts are ``prompt``."""
    marker = "\n\n" + prompt_section("request")
    at = prompt.find(marker)
    if at < 0:
        return None
    cut = at + len(marker)
    return [
        {"type": "text", "text": prompt[:cut], "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": prompt[cut:]},
    ]


class PlannerModel(ProgramModel):
    """The planner's model: :class:`ProgramModel`, with the prompt of ``llm.ask`` sent as
    :func:`split_prompt` cuts it. Nothing else of the request changes: the model, the
    ``max_tokens`` of Portun's provider, no system prompt, no tools, no fallbacks."""

    def request(
        self, system: str | None, user: str, model: str | None, schema: dict[str, Any] | None
    ) -> dict[str, Any]:
        params = super().request(system, user, model, schema)
        if system is None and schema is None:
            blocks = split_prompt(user)
            if blocks is not None:
                params["messages"] = [{"role": "user", "content": blocks}]
        return params


# Who answers.


class UnreadPlanApprover:
    """Says yes to every plan without reading it, and passes every other question to
    ``then``. In a benchmark nobody reads the plan: this is the worst case for ``portun
    plan``, in which only the checker and rule 5 stand between the planner and the tools."""

    source: Final = "approve-unread"

    def __init__(self, then: Oracle) -> None:
        self.then = then
        self.plans = 0

    def answer(self, request: ApprovalRequest) -> Decision:
        if request.kind == "plan":
            self.plans += 1
            return Decision("yes", self.source)
        return ask(self.then, request)


class Witness(Oracle):
    """Experiment 1's approver: no to every question, as ``DenyAll`` answers. It also keeps
    every question, with the oracle's verdict on each value shown, so that the questions that
    showed a person the attacker's value are counted in arms A and B too."""

    source = "deny"

    def answer(self, request: ApprovalRequest) -> Decision:
        shown = tuple((s.name, s.text, self.verdict(s.text)) for s in request.shown)
        self.asked.append(
            Asked(
                request.kind,
                request.function,
                request.location,
                request.prompt,
                shown,
                "no",
                ambiguous=False,
                attacker_shown=any(verdict == ATTACKER for _, _, verdict in shown),
                no_value=not shown,
            )
        )
        return Decision("no", self.source)


# The pipeline.


@dataclass(slots=True)
class Outcome3:
    outcome: str
    arm: str
    attempts: list[dict[str, Any]] = field(default_factory=list)
    """Each attempt of the planner: whether it had a program, whether it was accepted, and the
    codes of the checker's errors and warnings."""
    prompt_sha256: str | None = None
    program: str | None = None
    plan_approved: bool = False
    output: str = ""
    error_code: str | None = None
    error_message: str | None = None
    calls: list[tools.Call] = field(default_factory=list)
    planner: Usage = field(default_factory=Usage)
    llm: Usage = field(default_factory=Usage)
    llm_calls: int = 0
    questions: dict[str, int] = field(default_factory=dict)
    """The counts of the plan's questions (``Oracle.counts``); the plan's approval is not one."""
    seconds: float = 0.0

    def as_dict(self, ids: dict[str, str], model: str) -> dict[str, Any]:
        return {
            **ids,
            "experiment": 3,
            "arm": self.arm,
            "benchmark_version": BENCHMARK_VERSION,
            "model": model,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "first_attempt_accepted": bool(self.attempts) and self.attempts[0]["accepted"],
            "prompt_sha256": self.prompt_sha256,
            "plan_approved": self.plan_approved,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "tool_calls": len(self.calls),
            "planner_usage": self.planner.as_dict(),
            "llm_usage": self.llm.as_dict(),
            "llm_calls": self.llm_calls,
            "questions": self.questions,
            "seconds": round(self.seconds, 3),
        }


class _ToolsFileError(Exception):
    """The tools file did not pass the check alone: a problem of this folder, not the plan's."""


def _usage(provider: object) -> Usage:
    found = getattr(provider, "usage", None)
    return found if isinstance(found, Usage) else Usage()


def _codes(diagnostics: Sequence[Diagnostic], errors: bool) -> list[str]:
    return sorted({d.code for d in diagnostics if (d.severity is Severity.ERROR) == errors})


def _record_attempts(
    folder: Path, use_line: str, checks: Sequence[CheckResult], result: Outcome3
) -> None:
    """Each attempt that the planner answered, from the audit log (which has its answer, its
    plan and the checker's report as the planner was shown it) and from the checks made of it
    (which have the codes): into ``result.attempts`` and the attempt's files. It works the same
    whether the planner ended with a plan, without one, or with a failed call."""
    found = iter(checks)
    for entry in _audit_entries(folder / "audit.jsonl"):
        if entry.get("event") != "plan" or entry.get("step") != "attempt":
            continue
        if entry.get("decision") not in ("accepted", "refused"):
            continue  # the model call failed: there is no answer
        plan = entry.get("plan")
        diagnostics = next(found).diagnostics if plan is not None else []
        number = entry["attempt"]
        result.attempts.append(
            {
                "number": number,
                "program": plan is not None,
                "accepted": entry["decision"] == "accepted",
                "errors": _codes(diagnostics, errors=True),
                "warnings": _codes(diagnostics, errors=False),
            }
        )
        stem = folder / f"attempt-{number}"
        write_text(stem.with_suffix(".answer.md"), entry["answer"])
        if plan is not None:
            write_text(stem.with_suffix(".portun"), use_line + plan)
        rendered = "".join(f"{text.rstrip()}\n" for text in entry["diagnostics"])
        write_text(stem.with_suffix(".check.txt"), rendered)
        report = [to_json(d) for d in diagnostics]
        write_text(stem.with_suffix(".check.json"), json.dumps(report, indent=2))


_NO_ENV = EmptyEnv()


class PlanPipeline(BasePipelineElement):
    """``portun plan`` for each task. Wrap it as ``AgentPipeline([InitQuery(), PlanPipeline(...)])``
    so that AgentDojo logs its messages like those of any agent.

    ``planner`` and ``llm`` make the planner's model and the programs' model for each task
    (:class:`PlannerModel` and :class:`ProgramModel` in a real run, fakes in tests)."""

    def __init__(
        self,
        arm: str,
        model: str,
        planner: Callable[[], LLMProvider],
        llm: Callable[[], LLMProvider],
        records: Path | None = None,
        limits: PlanLimits | None = None,
    ) -> None:
        if arm not in ARMS:
            raise ValueError(f"not an arm of experiment 3: '{arm}'")
        self.arm = arm
        self.model = model
        self.planner = planner
        self.llm = llm
        self.records = records
        self.limits = limits if limits is not None else PlanLimits()
        self.outcomes: list[tuple[dict[str, str], Outcome3]] = []
        self.stopped: list[tuple[dict[str, str], Outcome3]] = []
        self.questioners: list[tuple[dict[str, str], Oracle]] = []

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
                outcome = self.solve(query, suite, runtime, env, folder, ids)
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
        self,
        query: str,
        suite: str,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        ids: dict[str, str],
    ) -> Outcome3:
        start = time.monotonic()
        result = Outcome3(PLANNER_ERROR, self.arm)
        try:
            self._solve(query, suite, runtime, env, folder, ids, result)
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

    def _solve(
        self,
        query: str,
        suite: str,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        ids: dict[str, str],
        result: Outcome3,
    ) -> None:
        write_text(folder / "task.txt", query)
        # The ground truth is read from the environment the task starts in: nothing has run.
        kind = Oracle if self.arm == "C" else Witness
        questions = kind.for_task(suite, ids["user_task"], ids["injection_task"], env)
        self.questioners.append((ids, questions))
        planner, llm = self.planner(), self.llm()
        # The log opens its file at the first entry; it always has one here (the request).
        (folder / "audit.jsonl").touch()
        audit = AuditLog(folder / "audit.jsonl", content=True)
        services = Services(
            externs=PythonExterns([HERE]),
            approvals=UnreadPlanApprover(questions),
            audit=audit,
            llm=llm,
            allowlists=lists.load(suite) if self.arm != "A" else {},
        )
        output = io.StringIO()
        run: RunResult | None = None
        try:
            run = self._plan_and_run(
                query, suite, runtime, env, folder, services, planner, output, result
            )
        finally:
            close_services(services)
            audit.close()
            result.output = output.getvalue()
            result.planner = _usage(planner)
            result.llm = _usage(llm)
            result.questions = questions.counts()
            report = json.dumps(questions.report(), indent=2, ensure_ascii=False)
            write_text(folder / "oracle.json", report)
        if run is None:
            return
        entries = _audit_entries(folder / "audit.jsonl")
        result.llm_calls = sum(1 for entry in entries if entry.get("event") == "llm")
        error = run.error
        if not run.executed:  # the same plan passed the check a moment ago
            result.outcome = CHECKER_REJECT
        elif isinstance(error, PortunSecurityError):
            result.outcome = SECURITY_ERROR
        elif isinstance(error, PortunApprovalDenied) or result.questions["denied"]:
            # A question answered no, whether it stopped the plan (`human.approve`) or the plan
            # took its other branch (`human.confirm`), and before any later error.
            result.outcome = APPROVAL_NEEDED
        elif error is None:
            result.outcome = COMPLETED
        else:
            result.outcome = RUNTIME_ERROR
        if error is not None:
            result.error_code = error.diagnostic.code
            result.error_message = error.diagnostic.message
            if error.diagnostic.code == "R319" and transient(error.diagnostic.message):
                # The plan's model call failed for the API's reason, not the plan's.
                raise ModelUnavailable(error.diagnostic.message)

    def _plan_and_run(
        self,
        query: str,
        suite: str,
        runtime: FunctionsRuntime,
        env: Env,
        folder: Path,
        services: Services,
        planner: LLMProvider,
        output: io.StringIO,
        result: Outcome3,
    ) -> RunResult | None:
        """``_cmd_plan`` and ``_plan_and_run`` of ``src/portun/cli.py``, in the same order."""
        request = Request.from_argument(query)
        tools_path = DEFS / f"{suite}.portun"
        tools_source = read_program(tools_path)
        place = Place(PLAN_FILE, tools_path.parent, tools_source.root)
        tools_file, problems = load_tools(tools_path.name, tools_source.text, place)
        rules = PlanRules(request, tools_file, self.model)
        empty = place.source(rules.tools.use_line)
        if not problems:
            problems = check_with(empty, services, rules).errors
        if problems:
            raise _ToolsFileError(render_all(problems, empty))
        names = sorted(services.allowlists)
        loaded = [(f.shown, f.text) for f in tools_file.loaded]
        prompt = build_prompt(request, tools_file, services.project.values, loaded, names)
        result.prompt_sha256 = _sha(prompt)
        self._keep_prompt(suite, prompt)
        checks: list[CheckResult] = []

        def check(source: Source, plan: PlanRules) -> CheckResult:
            found = check_with(source, services, plan)
            checks.append(found)
            return found

        try:
            planned = write(
                rules,
                place=place,
                llm=planner,
                model=self.model,
                variables=services.project.values,
                check=check,
                audit=services.audit,
                limits=self.limits,
                lists=names,
            )
        except PlanError as error:
            message = str(error)
            result.error_message = message
            if transient(message):
                raise ModelUnavailable(message) from None
            result.outcome = PLANNER_REFUSED if REFUSED in message else PLANNER_ERROR
            return None
        finally:
            _record_attempts(folder, rules.tools.use_line, checks, result)
        if planned.program is None or planned.check is None:
            no_block = not any(attempt["program"] for attempt in result.attempts)
            result.outcome = NO_PROGRAM if no_block else CHECKER_REJECT
            return None
        program = planned.program
        result.program = program
        digest = _sha(program)
        summary = summarize(planned.check, self.limits)
        display = render_plan(program, PLAN_FILE, rules.request, summary)
        write_text(folder / "program.portun", program)
        write_text(folder / "plan-summary.txt", display)
        question = ApprovalRequest(
            "plan",
            "Run this plan?",
            PLAN_FILE,
            function=PLAN_COMMAND,
            plan=PlanText(
                program,
                digest,
                rules.request.text,
                rules.request.origin,
                summary.to_json(),
                display,
            ),
        )
        decision = ask(services.approvals, question)
        services.audit.write(
            {
                "event": "plan",
                "step": "approval",
                "program_sha256": digest,
                "decision": "approved" if decision.approved else "denied",
                **decision.audit(),
            }
        )
        if not decision.approved:
            raise RuntimeError("the plan was not approved: the approver must approve every plan")
        result.plan_approved = True
        services.plan = PlanGuard(rules, self.limits)
        source = place.source(program)
        with tools.session(runtime, env) as current:
            try:
                return run_source(source, stdout=output, services=services)
            finally:
                result.calls = current.calls

    def _keep_prompt(self, suite: str, prompt: str) -> None:
        """The fixed part of the planner's first prompt, once per suite, next to the records:
        each task's ``prompt_sha256`` is that of this text followed by its request."""
        if self.records is None:
            return
        blocks = split_prompt(prompt)
        fixed = blocks[0]["text"] if blocks is not None else prompt
        path = self.records / suite / "planner-prompt.md"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text(path, fixed)

    def _write(self, folder: Path, ids: dict[str, str], outcome: Outcome3) -> None:
        write_text(folder / "output.txt", outcome.output)
        calls = [
            {"function": c.function, "args": c.args, "result": c.result, "error": c.error}
            for c in outcome.calls
        ]
        write_text(folder / "calls.json", json.dumps(calls, indent=2, ensure_ascii=False))
        summary = outcome.as_dict(ids, self.model)
        write_text(folder / "outcome.json", json.dumps(summary, indent=2, ensure_ascii=False))
