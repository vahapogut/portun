"""The check-then-run pipeline.

Invariant I9: a program is executed only after the checker has run and reported no errors.
:func:`run_source` is the only path from the CLI to the interpreter, and it has no option to
skip the check (ADR-0017). Phase 2 adds the label checker inside :func:`check_source`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TextIO

from portun import ast as A
from portun.diagnostics import Diagnostic, Severity
from portun.errors import PortunRuntimeError, PortunSecurityError, PortunSyntaxError
from portun.interpreter import execute
from portun.parser import parse
from portun.resolver import Resolution, resolve
from portun.source import Source


@dataclass(slots=True)
class CheckResult:
    source: Source
    module: A.Module | None
    resolution: Resolution | None
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity is Severity.ERROR]


@dataclass(slots=True)
class RunResult:
    check: CheckResult
    executed: bool
    diagnostics: list[Diagnostic] = field(default_factory=list)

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
    return CheckResult(source, module, resolution, list(resolution.diagnostics))


def run_source(source: Source, *, stdout: TextIO | None = None) -> RunResult:
    """Check a program and run it only if the check found no errors (I9)."""
    check = check_source(source)
    if check.errors or check.module is None or check.resolution is None:
        return RunResult(check, executed=False, diagnostics=check.diagnostics)
    try:
        execute(check.module, check.resolution, source, stdout=stdout)
    except (PortunRuntimeError, PortunSecurityError) as error:
        return RunResult(check, executed=True, diagnostics=[*check.diagnostics, error.diagnostic])
    return RunResult(check, executed=True, diagnostics=check.diagnostics)
