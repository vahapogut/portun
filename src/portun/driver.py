"""The check-then-run pipeline.

Invariant I9: a program is executed only after the checker has run and reported no errors.
:func:`run_source` is the only path from the CLI to the interpreter, and it has no option to
skip the check (ADR-0017).

:func:`check_source` runs the stages of ADR-0028: parse, resolve names, check declarations,
then the label checker (I1-I4), which only runs on programs without name and type errors.

The pure modules a program may import (``[python] pure`` in ``portun.toml``, invariant I6) are
part of the check: :func:`run_source` takes them from the services that will run the program,
so the checker and the runtime always agree on them.

Test blocks are taken out of the program first (:mod:`portun.testblocks`): the main program
and every test program go through the same stages, and the test programs are kept in
:attr:`CheckResult.tests` for ``portun test``.

A plan that ``portun plan`` generated (ADR-0084) is checked with :class:`PlanRules`: it may
declare nothing (rule 4, ``E222``, before anything is loaded), its tools file is loaded from
the text the planner saw, and after the label checker the rules of a plan are checked
(rule 5 ``S022``, rule 6 ``S023``; :mod:`portun.plan.constants`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import TextIO

from portun import ast as A
from portun import effects, loading, owndefs
from portun.allowlists import NamedList
from portun.checker import analyze_labels
from portun.config import Operator
from portun.declarations import Declarations, check_declarations
from portun.diagnostics import Diagnostic, Severity
from portun.errors import (
    PortunApprovalDenied,
    PortunError,
    PortunRuntimeError,
    PortunSecurityError,
    PortunSyntaxError,
)
from portun.interpreter import execute
from portun.labels import BOTTOM, Label
from portun.operator import conflicts
from portun.parser import parse
from portun.plan.constants import PlanAnalysis, analyze_plan
from portun.plan.rules import PlanRules
from portun.resolver import Resolution, resolve
from portun.runtime.context import Services, answers_in_order
from portun.source import Source, Span
from portun.testblocks import TestBlock, split_tests

STOPPING_ERRORS = (PortunRuntimeError, PortunSecurityError, PortunApprovalDenied)
"""Errors that stop a running program. Portun code cannot catch any of them (I7)."""


@dataclass(slots=True)
class Checked:
    """One program after every check stage."""

    module: A.Module
    resolution: Resolution
    declarations: Declarations
    diagnostics: list[Diagnostic]
    handle_label: Label


@dataclass(slots=True)
class TestCase:
    """A checked test, ready for ``portun test`` (ADR-0058)."""

    name: str
    span: Span
    program: Checked


@dataclass(slots=True)
class CheckResult:
    source: Source
    module: A.Module | None
    resolution: Resolution | None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    declarations: Declarations | None = None
    handle_label: Label = BOTTOM
    """The checker's label of values from Python objects; the runtime's floor (ADR-0050)."""
    tests: list[TestCase] = field(default_factory=list)
    plan: PlanAnalysis | None = None
    """For a generated plan: what rule 5 found and what its summary shows."""

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity is Severity.ERROR]


@dataclass(slots=True)
class RunResult:
    check: CheckResult
    executed: bool
    diagnostics: list[Diagnostic] = field(default_factory=list)
    error: PortunError | None = None
    """The error that stopped the program, if any."""

    @property
    def ok(self) -> bool:
        return not any(d.severity is Severity.ERROR for d in self.diagnostics)


def check_source(
    source: Source,
    *,
    pure_modules: tuple[str, ...] = (),
    ordered_llm: bool = False,
    ordered_human: bool = False,
    variables: Mapping[str, object] | None = None,
    mcp_servers: Collection[str] | None = None,
    allowlists: Mapping[str, NamedList] | None = None,
    plan: PlanRules | None = None,
    operator: Operator | None = None,
) -> CheckResult:
    """Parse and check a program without running it.

    ``pure_modules`` is ``[python] pure``: the only Python modules the program may import.
    ``variables`` is ``[vars]``: the names ``vars.get`` may read (none without it).
    ``mcp_servers`` names the servers of ``[mcp]`` (``E219`` for any other); ``None`` when
    the configuration is not known, and then a server is only refused when it is started.
    ``allowlists`` is ``[allowlists]``, read: the lists ``allowlist.named`` may read (none
    without it).
    ``ordered_llm`` and ``ordered_human`` say that the model or the person that will run the
    program answer in order (ADR-0059); test programs are always checked that way, because
    ``llm.script`` and ``human.script`` answer in order.

    ``plan`` makes it a generated plan (ADR-0084): a program that starts with the ``use``
    line of its tools file, checked with the rules of a plan as well."""
    if plan is not None and not source.text.startswith(plan.tools.use_line):
        raise ValueError("a generated plan starts with the use line of its tools")
    try:
        module = parse(source)
    except PortunSyntaxError as error:
        return CheckResult(source, None, None, [error.diagnostic])
    if plan is not None:
        # Rule 4: a plan grants itself nothing. Its declarations are reported alone, before
        # anything is loaded, since anything else would be checked against them.
        declared = plan_declarations(module, source)
        if declared:
            return CheckResult(source, None, None, declared)
    # ADR-0077: `use` lines become the declarations they name before anything is checked.
    # A program whose declarations could not all be loaded is not checked further or run.
    unloaded = loading.load(module, source, plan.tools if plan is not None else None)
    if unloaded:
        return CheckResult(source, None, None, unloaded)
    program, blocks, diagnostics = split_tests(module, source)
    variables = variables if variables is not None else {}
    allowlists = allowlists if allowlists is not None else {}
    main = check_program(
        program,
        source,
        pure_modules,
        ordered_llm,
        ordered_human,
        variables,
        mcp_servers,
        allowlists,
    )
    found = {_key(d): d for d in (*diagnostics, *main.diagnostics)}
    if operator:
        for diag in conflicts(operator, main.declarations, source.path):
            found.setdefault(_key(diag), diag)
    tests: list[TestCase] = []
    for block in blocks:
        checked = check_program(
            block.module, source, pure_modules, True, True, variables, mcp_servers, allowlists
        )
        if operator:
            checked.diagnostics.extend(conflicts(operator, checked.declarations, source.path))
        for diag in checked.diagnostics:
            if _key(diag) not in found:
                found[_key(diag)] = _in_test(diag, block)
        tests.append(TestCase(block.name, block.span, checked))
    analysis = None
    if plan is not None and not any(
        d.severity is Severity.ERROR and d.code.startswith("E") for d in found.values()
    ):
        analysis = analyze_plan(main.module, source, main.declarations, plan, variables)
        for diag in analysis.diagnostics:
            found.setdefault(_key(diag), diag)
    ordered = sorted(
        loading.annotate(list(found.values()), source),
        key=lambda d: (d.file != source.path, d.file, d.span.line, d.span.col),
    )
    return CheckResult(
        source,
        main.module,
        main.resolution,
        ordered,
        main.declarations,
        main.handle_label,
        tests,
        analysis,
    )


_DECLARATIONS: dict[type, tuple[str, str]] = {
    A.Use: ("load declarations", "this is a `use` line"),
    A.ExternBlock: ("declare extern functions", "this is an `extern` block"),
    A.Import: ("import Python modules", "this is an `import`"),
    A.TestDef: ("contain tests", "this is a `test` block"),
}


def plan_declarations(module: A.Module, source: Source) -> list[Diagnostic]:
    """``E222`` for every declaration in a plan after its first line (rule 4 of ADR-0084):
    the powers of a plan are exactly those of its tools file, which line 1 loads."""
    found: list[Diagnostic] = []

    def visit(body: list[A.Stmt]) -> None:
        for stmt in body:
            kind = _DECLARATIONS.get(type(stmt))
            if kind is not None:
                found.append(
                    Diagnostic(
                        code="E222",
                        message=f"a generated plan cannot {kind[0]}",
                        file=source.path,
                        span=loading.first_line(stmt.span, source),
                        label=kind[1],
                        help=["a plan has exactly the declarations of its tools file (--tools)"],
                    )
                )
                continue
            for inner in _bodies(stmt):
                visit(inner)

    visit(module.body[1:])
    return found


def _bodies(stmt: A.Stmt) -> list[list[A.Stmt]]:
    match stmt:
        case A.If(body=body, orelse=orelse):
            return [body, orelse]
        case A.While(body=body) | A.For(body=body) | A.FunctionDef(body=body):
            return [body]
    return []


def check_program(
    module: A.Module,
    source: Source,
    pure_modules: tuple[str, ...] = (),
    ordered_llm: bool = False,
    ordered_human: bool = False,
    variables: Mapping[str, object] | None = None,
    mcp_servers: Collection[str] | None = None,
    allowlists: Mapping[str, NamedList] | None = None,
) -> Checked:
    """Resolve names, check declarations, then labels (only without name and type errors)."""
    resolution = resolve(module, source, pure_modules)
    declarations = check_declarations(module, source, variables, mcp_servers, allowlists)
    diagnostics = [*resolution.diagnostics, *declarations.diagnostics]
    # ADR-0073: before the labels are looked at, because they are only as true as the
    # declarations. A program that weakens a shipped definition is never run (I9).
    diagnostics += owndefs.conflicts(module, declarations, source, owndefs.shipped_definitions())
    # ADR-0075: the same for standard library functions whose effect is known.
    diagnostics += effects.conflicts(module, declarations, source)
    handle_label = BOTTOM
    if not any(d.severity is Severity.ERROR for d in diagnostics):
        analysis = analyze_labels(
            module,
            source,
            resolution,
            declarations,
            ordered_llm=ordered_llm,
            ordered_human=ordered_human,
            variables=variables,
        )
        diagnostics += analysis.diagnostics
        handle_label = analysis.handle_label
    return Checked(module, resolution, declarations, diagnostics, handle_label)


def _key(diag: Diagnostic) -> tuple[str, Span, str]:
    return (diag.code, diag.span, diag.message)


def _in_test(diag: Diagnostic, block: TestBlock) -> Diagnostic:
    """A problem that only a test program has, outside the test body: say why."""
    if block.contains(diag.span):
        return diag
    note = f"before test '{block.name}', only the definitions and assignments at the top level run"
    return replace(diag, help=[*diag.help, note])


def check_with(source: Source, services: Services, plan: PlanRules | None = None) -> CheckResult:
    """Check ``source`` with the options that ``services`` give a run: the check of
    :func:`run_source`, and of every attempt of the planner (ADR-0095), which must be the
    same check."""
    return check_source(
        source,
        pure_modules=services.pure.declared,
        ordered_llm=answers_in_order(services.llm),
        ordered_human=answers_in_order(services.approvals),
        variables=services.project.values,
        mcp_servers=services.mcp.servers,
        allowlists=services.allowlists,
        operator=services.operator,
        plan=plan,
    )


def run_source(
    source: Source, *, stdout: TextIO | None = None, services: Services | None = None
) -> RunResult:
    """Check a program and run it only if the check found no errors (I9).

    ``services`` connects the program to extern implementations, an LLM provider, an approval
    handler, an audit log and pure modules; the defaults are the safe ones (:class:`Services`)."""
    services = services if services is not None else Services()
    plan = services.plan.rules if services.plan is not None else None
    check = check_with(source, services, plan)
    if check.errors or check.module is None or check.resolution is None:
        return RunResult(check, executed=False, diagnostics=check.diagnostics)
    try:
        execute(
            check.module,
            check.resolution,
            source,
            stdout=stdout,
            declarations=check.declarations,
            services=services,
            handle_label=check.handle_label,
        )
    except STOPPING_ERRORS as error:
        loading.annotate([error.diagnostic], source)
        return RunResult(
            check, executed=True, diagnostics=[*check.diagnostics, error.diagnostic], error=error
        )
    return RunResult(check, executed=True, diagnostics=check.diagnostics)
