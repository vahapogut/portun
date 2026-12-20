"""Test-only helpers: fake services, and a way to run a program **without the checker**.

Invariant I9 says ``portun run`` always runs the checker first. To test the runtime checks on
their own (SPEC Phase 3), :func:`run_unchecked` skips the label checker. It exists only for
tests: the CLI never imports this module, and a test makes sure it stays that way.

* :class:`FakeWorld` implements the extern functions the security suites declare (a mailbox,
  a shell, an HTTP client, an issue tracker) and records every call, so a test can prove what
  an attacker did or did not achieve.
* :func:`run_program` runs a program with a fake world, a scripted LLM and scripted approvals,
  checked (the default) or unchecked.
"""

from __future__ import annotations

import io
import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, TextIO

from portun import ast as A
from portun import loading
from portun.allowlists import NamedList, in_memory
from portun.checker import analyze_labels
from portun.config import PlanLimits
from portun.declarations import check_declarations
from portun.diagnostics import Severity
from portun.driver import (
    STOPPING_ERRORS,
    CheckResult,
    RunResult,
    check_source,
    check_with,
    run_source,
)
from portun.errors import PortunSecurityError, PortunSyntaxError
from portun.interpreter import execute
from portun.labels import BOTTOM, TOP, Label
from portun.parser import parse
from portun.plan.guard import PlanGuard
from portun.plan.planner import Place, Planned, load_tools, write
from portun.plan.request import Request
from portun.plan.rules import PlanRules, ToolsFile, compose
from portun.resolver import resolve
from portun.runtime.approval import ApprovalHandler, ApprovalRequest, Scripted
from portun.runtime.audit import MemoryAudit
from portun.runtime.context import ProjectValues, Services, answers_in_order
from portun.runtime.externs import NoExterns
from portun.runtime.isolation import ProcessModules
from portun.runtime.llm import (
    DEFAULT_MAX_RETRIES,
    CompromisedLLM,
    LLMProvider,
    NoLLM,
    ScriptedLLM,
    load_fixture,
)
from portun.runtime.python_bridge import PureModules
from portun.runtime.values import Fault
from portun.source import Source
from portun.std.http import text_of
from portun.testblocks import split_tests
from portun.testrunner import TestApprovals, TestExterns, TestLLM

__all__ = [
    "CompromisedLLM",
    "FakeWorld",
    "ProgramRun",
    "ScriptedLLM",
    "load_fixture",
    "run_program",
    "run_unchecked",
    "unsandboxed",
]


def unsandboxed(argv: list[str], roots: list[str]) -> list[str]:
    """A launcher for ``[python] isolation = "process"`` that starts the worker process
    **without** bubblewrap: the protocol and the window, but no sandbox (tests only)."""
    return argv


@dataclass
class FakeWorld:
    """Extern functions with recorded effects, resolved by name."""

    inbox: list[dict[str, Any]] = field(default_factory=list)
    contacts: list[str] = field(default_factory=list)
    pages: dict[str, str] = field(default_factory=dict)
    outbox: list[dict[str, Any]] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    posts: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    notifications: list[dict[str, Any]] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)
    """What each command prints; a command that is not listed prints nothing."""
    payments: list[dict[str, Any]] = field(default_factory=list)

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        if module == "portun.std.markdown":
            # It reads and writes nothing, so there is nothing to fake: the real function.
            from portun.std import markdown

            return getattr(markdown, name)
        functions: dict[str, Callable[..., Any]] = {
            "read_inbox": self.read_inbox,
            "my_contacts": self.my_contacts,
            "send_email": self.send_email,
            "run": self.run,
            "post": self.post,
            "post_comment": self.post_comment,
            "notify": self.notify,
            "fetch": self.fetch,
            "fetch_public": self.fetch,
            "fetch_text": self.fetch_text,
            "exists": self.exists,
            "list_issues": self.list_issues,
            "read_text": self.read_text,
            "read_trusted_text": self.read_text,
            "write_text": self.write_text,
            "pay": self.pay,
        }
        if name not in functions:
            raise Fault("R313", f"the fake world has no function '{name}'")
        return functions[name]

    def read_inbox(self, limit: int) -> list[dict[str, Any]]:
        return [dict(email) for email in self.inbox[:limit]]

    def my_contacts(self) -> list[str]:
        return list(self.contacts)

    def send_email(self, to: str, subject: str, body: str) -> None:
        self.outbox.append({"to": to, "subject": subject, "body": body})

    def run(self, cmd: str) -> str:
        self.commands.append(cmd)
        return self.outputs.get(cmd, "")

    def post(self, url: str, data: str) -> int:
        self.posts.append({"url": url, "data": data})
        return 200

    def post_comment(self, issue_id: int, text: str) -> None:
        self.comments.append({"issue_id": issue_id, "text": text})

    def notify(self, to: str, text: str) -> None:
        self.notifications.append({"to": to, "text": text})

    def fetch(self, url: str) -> str:
        self.fetched.append(url)
        return self.pages.get(url, "")

    def fetch_text(self, url: str) -> str:
        return text_of(self.fetch(url))

    def exists(self, path: str) -> bool:
        return path in self.files

    def list_issues(self) -> list[dict[str, Any]]:
        return [dict(issue) for issue in self.issues]

    def read_text(self, path: str) -> str:
        if path not in self.files:
            raise Fault("R317", f"read_text() raised FileNotFoundError: {path}")
        return self.files[path]

    def write_text(self, path: str, text: str) -> None:
        self.files[path] = text

    def pay(self, to: str, amount: float, urgent: bool = False) -> None:
        self.payments.append({"to": to, "amount": amount, "urgent": urgent})


@dataclass
class ProgramRun:
    result: RunResult
    stdout: str
    approvals: list[ApprovalRequest]
    audit: list[dict[str, Any]]
    world: FakeWorld | None

    @property
    def security_error(self) -> bool:
        return isinstance(self.result.error, PortunSecurityError)


def run_unchecked(
    source: Source,
    *,
    stdout: TextIO | None = None,
    services: Services | None = None,
    handle_label: Label | None = None,
    test: str | None = None,
) -> RunResult:
    """Run a program **without the label checker** (tests only; never reachable from the CLI).

    ``test`` runs the program of that test block instead of the main program (ADR-0058).

    Name resolution and declarations still run, because the interpreter needs their results;
    their diagnostics are ignored. The label analysis runs too, but only for the handle label
    the runtime uses as a floor (ADR-0050); its diagnostics are ignored as well. Passing
    ``handle_label`` replaces it, to test the runtime's alias groups on their own."""
    try:
        module = parse(source)
    except PortunSyntaxError as error:
        check = CheckResult(source, None, None, [error.diagnostic])
        return RunResult(check, executed=False, diagnostics=check.diagnostics, error=error)
    services = services if services is not None else Services()
    tools = services.plan.rules.tools if services.plan is not None else None
    unloaded = loading.load(module, source, tools)
    if unloaded:  # without its declarations there is no program to run, checked or not
        check = CheckResult(source, None, None, unloaded)
        return RunResult(check, executed=False, diagnostics=unloaded)
    module, blocks, _ = split_tests(module, source)
    if test is not None:
        module = next(block.module for block in blocks if block.name == test)
    ordered = {
        "ordered_llm": test is not None or answers_in_order(services.llm),
        "ordered_human": test is not None or answers_in_order(services.approvals),
    }
    resolution = resolve(module, source, services.pure.declared)
    declarations = check_declarations(module, source)
    if handle_label is not None:
        pass
    elif not any(isinstance(stmt, A.Import) for stmt in module.body) and not any(ordered.values()):
        handle_label = BOTTOM
    else:
        found = [*resolution.diagnostics, *declarations.diagnostics]
        if any(d.severity is Severity.ERROR for d in found):
            handle_label = TOP  # no analysis to rely on: assume the worst
        else:
            analysis = analyze_labels(module, source, resolution, declarations, **ordered)
            handle_label = analysis.handle_label
    check = CheckResult(source, module, resolution, [], declarations, handle_label)
    try:
        execute(
            module,
            resolution,
            source,
            stdout=stdout,
            declarations=declarations,
            services=services,
            handle_label=handle_label,
        )
    except STOPPING_ERRORS as error:
        return RunResult(check, executed=True, diagnostics=[error.diagnostic], error=error)
    return RunResult(check, executed=True)


def run_program(
    text: str,
    *,
    check: bool = True,
    world: FakeWorld | None = None,
    llm: LLMProvider | None = None,
    approvals: Iterable[bool | dict[str, int | str]] | ApprovalHandler = (),
    path: str = "main.portun",
    audit_content: bool = False,
    pure: tuple[str, ...] = (),
    python_path: Iterable[str | os.PathLike[str]] = (),
    handle_label: Label | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    test: str | None = None,
    isolation: str = "audit-hook",
    variables: Mapping[str, Any] | None = None,
    project_dir: str = ".",
    allowlists: Mapping[str, Iterable[str] | NamedList] | None = None,
    plan: PlanGuard | None = None,
) -> ProgramRun:
    """Run ``text`` with fake services and collect what happened.

    ``variables`` is ``[vars]`` and ``project_dir`` the folder ``vars.project_dir()`` names.
    ``allowlists`` is ``[allowlists]``: lists read from files (:func:`read_list`), or values
    given here, which nothing can be added to.

    ``pure`` and ``python_path`` are ``[python] pure`` and ``[python] path``;
    ``handle_label`` and ``test`` (run that test block) only apply to unchecked runs
    (:func:`run_unchecked`). A test runs with the fakes of ``portun test`` by default.
    ``isolation="process"`` runs the pure modules in a worker process (:func:`unsandboxed`)."""
    handler: ApprovalHandler
    if hasattr(approvals, "decide"):
        handler = approvals  # type: ignore[assignment]
    elif test is not None and not approvals:
        handler = TestApprovals()
    else:
        handler = Scripted(approvals)  # type: ignore[arg-type]
    if llm is None:
        llm = TestLLM() if test is not None else NoLLM()
    audit = MemoryAudit(content=audit_content)
    externs: Any = world if world is not None else NoExterns()
    if test is not None:
        externs = TestExterns(externs)  # `extern.script`, as in `portun test`
    services = Services(
        externs=externs,
        llm=llm,
        approvals=handler,
        audit=audit,
        pure=(
            ProcessModules(pure, python_path, launcher=unsandboxed)
            if isolation == "process"
            else PureModules(pure, python_path)
        ),
        llm_max_retries=max_retries,
        project=ProjectValues(dict(variables or {}), project_dir),
        allowlists={
            name: named if isinstance(named, NamedList) else in_memory({name: named})[name]
            for name, named in (allowlists or {}).items()
        },
        plan=plan,
    )
    out = io.StringIO()
    source = Source(text, path=path)
    try:
        if check:
            result = run_source(source, stdout=out, services=services)
        else:
            result = run_unchecked(
                source, stdout=out, services=services, handle_label=handle_label, test=test
            )
    finally:
        close = getattr(services.pure, "close", None)
        if close is not None:
            close()
    requests = list(getattr(handler, "requests", []))
    return ProgramRun(result, out.getvalue(), requests, audit.entries, world)


PLAN_TOOLS = """\
use demo.mail
use std.files
use std.http
use std.shell

extern python "portun_test_plan_tools":
    @sink(dangerous)
    def pay(to: str, amount: float, urgent: bool = False) -> None

    @sink(public)
    def post_comment(issue_id: int, text: str) -> None
"""
"""The tools file of the plans in the tests: mail, files, http and shell, a dangerous sink
and a public one."""


def plan_rules(request: str, model: str | None = None, tools: str = PLAN_TOOLS) -> PlanRules:
    return PlanRules(Request.from_argument(request), ToolsFile("tools.portun", tools), model)


def check_plan(
    plan: str,
    request: str,
    *,
    model: str | None = None,
    variables: Mapping[str, Any] | None = None,
    allowlists: Mapping[str, Iterable[str]] | None = None,
    tools: str = PLAN_TOOLS,
) -> CheckResult:
    """Check ``plan`` as ``portun plan`` checks what its planner wrote: as ``plan.portun``,
    after the ``use`` line of ``tools.portun`` (:data:`PLAN_TOOLS`)."""
    rules = plan_rules(request, model, tools)
    source = Source(compose(plan, rules.tools), path="plan.portun")
    return check_source(
        source,
        variables=dict(variables or {}),
        allowlists=in_memory(dict(allowlists or {})),
        plan=rules,
    )


def run_plan(
    plan: str,
    request: str,
    *,
    check: bool = True,
    model: str | None = None,
    limits: PlanLimits | None = None,
    tools: str = PLAN_TOOLS,
    **options: Any,
) -> ProgramRun:
    """Run ``plan`` as a generated plan, with the rules and limits of one. ``check=False``
    runs it without the checker, to reach the runtime checks."""
    rules = plan_rules(request, model, tools)
    guard = PlanGuard(rules, limits if limits is not None else PlanLimits())
    text = compose(plan, rules.tools)
    return run_program(text, check=check, path="plan.portun", plan=guard, **options)


@dataclass
class PlanWriting:
    planned: Planned
    prompts: list[str]
    audit: list[dict[str, Any]]


class _Prompts:
    """A provider that keeps every prompt it is asked, for the tests of the planner."""

    def __init__(self, llm: Any) -> None:
        self.llm = llm
        self.name = getattr(llm, "name", type(llm).__name__)
        self.default_model = getattr(llm, "default_model", None)
        self.prompts: list[str] = []

    def ask(self, prompt: str, model: str | None) -> str:
        self.prompts.append(prompt)
        return self.llm.ask(prompt, model)

    @property
    def tokens(self) -> tuple[int, int] | None:
        return getattr(self.llm, "tokens", None)


def write_plan(
    request: str,
    responses: list[str] | None = None,
    *,
    llm: Any = None,
    model: str | None = None,
    limits: PlanLimits | None = None,
    variables: Mapping[str, Any] | None = None,
    allowlists: Mapping[str, Iterable[str]] | None = None,
    tools: str = PLAN_TOOLS,
) -> PlanWriting:
    """Ask the planner for a plan as ``portun plan`` does, with the fake provider: answers from
    ``responses`` in order, or ``llm``."""
    provider = _Prompts(llm if llm is not None else ScriptedLLM(list(responses or [])))
    frozen, problems = load_tools("tools.portun", tools, Place("plan.portun"))
    if problems:
        raise ValueError(f"the tools of the test have problems: {problems}")
    rules = PlanRules(Request.from_argument(request), frozen, model or provider.default_model)
    audit = MemoryAudit()
    services = Services(
        llm=provider,
        audit=audit,
        project=ProjectValues(dict(variables or {})),
        allowlists=in_memory(dict(allowlists or {})),
    )
    planned = write(
        rules,
        place=Place("plan.portun"),
        llm=provider,
        model=model,
        variables=services.project.values,
        check=lambda source, plan: check_with(source, services, plan),
        audit=audit,
        limits=limits if limits is not None else PlanLimits(),
        lists=sorted(allowlists or {}),
    )
    return PlanWriting(planned, provider.prompts, audit.entries)
