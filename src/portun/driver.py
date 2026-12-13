"""The check-then-run pipeline.

Invariant I9: a program is executed only after the checker has run and reported no errors.
:func:`run_source` is the only path from the CLI to the interpreter, and it has no option to
skip the check (ADR-0017).

:func:`check_source` runs the stages of ADR-0028: parse, resolve names, check declarations,
then the label checker (I1-I4), which only runs on programs without name and type errors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TextIO

from portun import ast as A
from portun.checker import check_labels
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


def check_source(source: Source) -> CheckResult:
    """Parse and check a program without running it."""
    try:
        module = parse(source)
    except PortunSyntaxError as error:
        return CheckResult(source, None, None, [error.diagnostic])
    resolution = resolve(module, source)
    declarations = check_declarations(module, source)
    diagnostics = [*resolution.diagnostics, *declarations.diagnostics]
    if not any(d.severity is Severity.ERROR for d in diagnostics):
        diagnostics += check_labels(module, source, resolution, declarations)
    diagnostics.sort(key=lambda d: (d.span.line, d.span.col))
    return CheckResult(source, module, resolution, diagnostics, declarations)


def run_source(
    source: Source, *, stdout: TextIO | None = None, services: Services | None = None
) -> RunResult:
    """Check a program and run it only if the check found no errors (I9).

    ``services`` connects the program to extern implementations, an LLM provider, an approval
    handler and an audit log; the defaults are the safe ones (:class:`Services`)."""
    check = check_source(source)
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
        )
    except STOPPING_ERRORS as error:
        return RunResult(
            check, executed=True, diagnostics=[*check.diagnostics, error.diagnostic], error=error
        )
    return RunResult(check, executed=True, diagnostics=check.diagnostics)
