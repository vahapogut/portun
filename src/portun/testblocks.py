"""Test blocks: what ``portun test`` checks and runs (SPEC §4.2, Phase 6, ADR-0058).

A ``test "name":`` block is not part of the program: :func:`split_tests` takes every test out
of the parsed module before any other stage sees it, so ``portun check`` and ``portun run``
analyse and run the main program exactly as written without its tests.

Each test becomes a program of its own: the definitions and top-level assignments of the
program (imports, records, extern blocks, functions, ``=`` and ``+=``), then the test body as
a function, then a call of that function. The main code (calls, loops, ``if``, ``print`` and
the other statements at the top level) is left out, so a test never sends the emails of the
agent it tests.

Security reasoning: the checker checks each test program, and ``portun test`` runs exactly
the program that was checked, in a fresh interpreter. The checker and the runtime therefore
see the same code (I8) through the same stages as any other program (I9).
"""

from __future__ import annotations

from dataclasses import dataclass

from portun import ast as A
from portun.diagnostics import Diagnostic
from portun.source import Source, Span

RUN_BEFORE_TESTS = (A.Import, A.RecordDef, A.ExternBlock, A.FunctionDef, A.Assign, A.AugAssign)
"""The top-level statements that run before each test: definitions and assignments."""

TEST_FUNCTION = "<test>"
"""The name of the function that holds a test body. It is not an identifier, so no Portun
code can refer to it or redefine it."""


@dataclass(frozen=True, slots=True)
class TestBlock:
    name: str
    span: Span
    """The whole ``test`` block."""
    module: A.Module
    """The program that runs this test."""

    def contains(self, span: Span) -> bool:
        start = (span.line, span.col)
        return (self.span.line, self.span.col) <= start < (self.span.end_line, self.span.end_col)


def split_tests(
    module: A.Module, source: Source
) -> tuple[A.Module, list[TestBlock], list[Diagnostic]]:
    """The main program without its tests, one program per test, and ``E204`` for a test
    name used twice."""
    program = [stmt for stmt in module.body if not isinstance(stmt, A.TestDef)]
    before = [stmt for stmt in program if isinstance(stmt, RUN_BEFORE_TESTS)]
    tests: list[TestBlock] = []
    diagnostics: list[Diagnostic] = []
    lines: dict[str, int] = {}
    for stmt in module.body:
        if not isinstance(stmt, A.TestDef):
            continue
        if stmt.name in lines:
            message = f"test '{stmt.name}' is already declared on line {lines[stmt.name]}"
            diagnostics.append(
                Diagnostic(code="E204", message=message, file=source.path, span=stmt.name_span)
            )
            continue
        lines[stmt.name] = stmt.span.line
        tests.append(TestBlock(stmt.name, stmt.span, _test_module(module, before, stmt)))
    return A.Module(span=module.span, body=program), tests, diagnostics


def _test_module(module: A.Module, before: list[A.Stmt], test: A.TestDef) -> A.Module:
    at = test.name_span
    function = A.FunctionDef(
        span=test.span,
        name=TEST_FUNCTION,
        name_span=at,
        params=[],
        returns=None,
        body=test.body,
        test_name=test.name,
    )
    call = A.Call(span=at, func=A.Name(span=at, id=TEST_FUNCTION), args=[], keywords=[])
    return A.Module(span=module.span, body=[*before, function, A.ExprStmt(span=at, value=call)])
