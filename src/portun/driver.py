"""The check-then-run pipeline.

Invariant I9: a program is executed only after the checker has run and reported no errors.
:func:`run_source` is the only path from the CLI to the interpreter, and it has no option to
skip the check (ADR-0017).

:func:`check_source` runs the stages of ADR-0028: parse, resolve names, check declarations,
then the label checker (I1-I4), which only runs on programs without name and type errors.

The pure modules a program may import (``[python] pure`` in ``portun.toml``, invariant I6) are
part of the check: :func:`run_source` takes them from the services that will run the program,
so the checker and the runtime always agree on them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TextIO

from portun import ast as A
from portun.checker import analyze_labels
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
from portun.parser import parse
from portun.resolver import Resolution, resolve
from portun.runtime.context import Services
from portun.source import Source

STOPPING_ERRORS = (PortunRuntimeError, PortunSecurityError, PortunApprovalDenied)
"""Errors that stop a running program. Portun code cannot catch any of them (I7)."""


@dataclass(slots=True)
class CheckResult:
    source: Source
    module: A.Module | None
    resolution: Resolution | None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    declarations: Declarations | None = None
    handle_label: Label = BOTTOM
    """The checker's label of values from Python objects; the runtime's floor (ADR-0050)."""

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


def check_source(source: Source, *, pure_modules: tuple[str, ...] = ()) -> CheckResult:
    """Parse and check a program without running it.

    ``pure_modules`` is ``[python] pure``: the only Python modules the program may import."""
    try:
        module = parse(source)
    except PortunSyntaxError as error:
        return CheckResult(source, None, None, [error.diagnostic])
    resolution = resolve(module, source, pure_modules)
    declarations = check_declarations(module, source)
    diagnostics = [*resolution.diagnostics, *declarations.diagnostics]
    handle_label = BOTTOM
    if not any(d.severity is Severity.ERROR for d in diagnostics):
        analysis = analyze_labels(module, source, resolution, declarations)
        diagnostics += analysis.diagnostics
        handle_label = analysis.handle_label
    diagnostics.sort(key=lambda d: (d.span.line, d.span.col))
    return CheckResult(source, module, resolution, diagnostics, declarations, handle_label)


def run_source(
    source: Source, *, stdout: TextIO | None = None, services: Services | None = None
) -> RunResult:
    """Check a program and run it only if the check found no errors (I9).

    ``services`` connects the program to extern implementations, an LLM provider, an approval
    handler, an audit log and pure modules; the defaults are the safe ones (:class:`Services`)."""
    services = services if services is not None else Services()
    check = check_source(source, pure_modules=services.pure.declared)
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
        return RunResult(
            check, executed=True, diagnostics=[*check.diagnostics, error.diagnostic], error=error
        )
    return RunResult(check, executed=True, diagnostics=check.diagnostics)
