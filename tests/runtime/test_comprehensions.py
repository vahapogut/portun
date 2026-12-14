"""Comprehensions at run time (ADR-0062): Python 3 values, scopes and evaluation order."""

from __future__ import annotations

import io

import pytest

from portun.errors import PortunRuntimeError
from portun.interpreter import execute
from portun.parser import parse
from portun.resolver import resolve
from portun.source import Source


def run(text: str, *, check: bool = True) -> str:
    source = Source(text, path="t.portun")
    module = parse(source)
    resolution = resolve(module, source)
    if check:
        assert resolution.diagnostics == []
    out = io.StringIO()
    execute(module, resolution, source, stdout=out)
    return out.getvalue()


VALUES = [
    ("[x * 2 for x in [3, 1, 2]]", "[6, 2, 4]"),
    ("[x for x in [3, 1, 2] if x > 1]", "[3, 2]"),
    ("[x for x in range(10) if x % 2 if x > 4]", "[5, 7, 9]"),
    ("[(a, b) for a in [1, 2] for b in 'xy' if a != 2 or b == 'y']", "[(1, 'x'), (1, 'y'), (2, 'y')]"),
    ("{k: len(k) for k in ['a', 'bb']}", "{'a': 1, 'bb': 2}"),
    ("{k: v for k, v in [('a', 1), ('a', 2)]}", "{'a': 2}"),
    ("[k + str(v) for k, v in {'a': 1}.items()]", "['a1']"),
    ("[[y * 10 for y in row] for row in [[1], [2, 3]]]", "[[10], [20, 30]]"),
    ("[x for x in []], {x: x for x in ''}", "[] {}"),
    ("[y for x in [[1, 2], [3]] for y in x]", "[1, 2, 3]"),
]  # fmt: skip


@pytest.mark.parametrize(("expr", "printed"), VALUES)
def test_values(expr: str, printed: str):
    assert run(f"print({expr})\n") == printed + "\n"


def test_comprehension_variables_do_not_leak():
    assert run("x = 'outer'\nys = [x for x in [1, 2]]\nprint(x, ys)\n") == "outer [1, 2]\n"


def test_a_function_called_inside_sees_the_enclosing_variable_not_the_comprehension_one():
    program = "x = 'module'\ndef show():\n    return x\nprint([show() for x in [1, 2]])\n"
    assert run(program) == "['module', 'module']\n"


def test_comprehension_inside_a_function_reads_parameters_and_locals():
    program = "def scale(xs, k):\n    base = 1\n    return [base + x * k for x in xs]\nprint(scale([1, 2], 10))\n"
    assert run(program) == "[11, 21]\n"


def test_the_first_iterable_runs_once_before_the_filters():
    program = """def items():
    print('items')
    return [1, 2]

def keep(x):
    print('keep', x)
    return x > 1

print([x for x in items() if keep(x)])
"""
    assert run(program) == "items\nkeep 1\nkeep 2\n[2]\n"


def test_inner_iterables_run_once_per_outer_item():
    program = """def inner(x):
    print('inner', x)
    return [x, x]

print([y for x in [1, 2] for y in inner(x)])
"""
    assert run(program) == "inner 1\ninner 2\n[1, 1, 2, 2]\n"


def test_a_dict_comprehension_evaluates_the_key_first():
    program = """def k(x):
    print('k', x)
    return x

def v(x):
    print('v', x)
    return x

print({k(x): v(x) for x in [1]})
"""
    assert run(program) == "k 1\nv 1\n{1: 1}\n"


def test_elements_are_copies():
    program = (
        "rows = [[1]]\ncopies = [row for row in rows]\ncopies[0].append(2)\nprint(rows, copies)\n"
    )
    assert run(program) == "[[1]] [[1, 2]]\n"


def test_the_first_iterable_may_change_an_enclosing_variable():
    program = "stack = [[1], [2]]\nys = [x for x in stack.pop()]\nprint(stack, ys)\n"
    assert run(program) == "[[1]] [2]\n"


ERRORS = [
    # (program, code, message, line, col)
    ("print([x for x in [1] if y for y in [2]])\n", "R302", "variable 'y' is used before it is assigned", 1, 26),
    ("print([x for x in 5])\n", "R303", "cannot iterate over int", 1, 19),
    ("print([y for x in [1] for y in x])\n", "R303", "cannot iterate over int", 1, 32),
    ("print({[x]: 1 for x in [1]})\n", "R303", "a list cannot be used as a dictionary key", 1, 8),
]  # fmt: skip


@pytest.mark.parametrize(("program", "code", "message", "line", "col"), ERRORS)
def test_runtime_errors(program: str, code: str, message: str, line: int, col: int):
    with pytest.raises(PortunRuntimeError) as info:
        run(program)
    diag = info.value.diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)


@pytest.mark.parametrize(
    "program",
    [
        "rows = [[1]]\nys = [row.append(1) for row in rows]\n",
        "out = []\nys = [out.append(x) for x in [1]]\n",
    ],
)
def test_the_runtime_refuses_changes_inside_a_comprehension(program: str):
    """Defense in depth for E202: the change would not reach the variable's label."""
    with pytest.raises(PortunRuntimeError) as info:
        run(program, check=False)
    diag = info.value.diagnostic
    assert diag.code == "R312"
    assert diag.message.endswith("inside a comprehension")
