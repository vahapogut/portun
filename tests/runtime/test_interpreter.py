"""Tree-walking interpreter: Python-compatible behavior plus value semantics (ADR-0015)."""

from __future__ import annotations

import io
import sys

import pytest

from portun.diagnostics import render_text
from portun.driver import run_source
from portun.errors import PortunRuntimeError, PortunSecurityError
from portun.interpreter import execute
from portun.parser import parse
from portun.resolver import resolve
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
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


def run_error(text: str, *, check: bool = True) -> PortunRuntimeError:
    with pytest.raises(PortunRuntimeError) as info:
        run(text, check=check)
    return info.value


EXPRESSIONS = [
    ("1 + 2 * 3", "7"),
    ("7 // 2, 7 % 3, 2 ** 10, 7 / 2, -7 // 2", "(3, 1, 1024, 3.5, -4)"),
    ("'ab' + 'cd', 'ab' * 2, [0] * 3, [1, 2] + [3], (1, 2) + (3,)", "('abcd', 'abab', [0, 0, 0], [1, 2, 3], (1, 2, 3))"),
    ("1 < 2 <= 2 > 1, 'a' < 'b', [1, 2] < [1, 3], 1 == 1.0", "(True, True, True, True)"),
    ("3 if 1 > 2 else 4", "4"),
    ("0 or 'x', 1 and 0, not []", "('x', 0, True)"),
    ("'b' in 'abc', 2 in [1, 2], 'k' in {'k': 1}, 3 not in range(3)", "(True, True, True, True)"),
    ("None is None, 1 is not None", "(True, True)"),
    ("f'{1 + 1}|{3.14159:.2f}|{\"a\"!r}|{[1, \"a\"]}|{42:>4}'", "2|3.14|'a'|[1, 'a']|  42"),
    ("'Hello'[1:4], 'hello'[-1], [1, 2, 3, 4][::2], {'a': 1}['a'], range(10)[3]", "('ell', 'o', [1, 3], 1, 3)"),
    ("len('abc') + len([1]) + len({'a': 1}) + len(range(4))", "9"),
    ("' Hi '.strip().lower(), 'a,b'.split(','), '-'.join(['a', 'b']), 'a b'.split()", "('hi', ['a', 'b'], 'a-b', ['a', 'b'])"),
    ("'hello'.replace('l', 'L'), 'abc'.startswith('a'), 'abc'.endswith(('x', 'c'))", "('heLLo', True, True)"),
    ("'abc'.find('c'), 'aXbX'.count('X'), '42'.isdigit(), 'ab'.isalpha()", "(2, 2, True, True)"),
    ("'hello world'.title(), 'a\\nb'.splitlines(), 'abc'.upper(), 'xxaxx'.strip('x')", "('Hello World', ['a', 'b'], 'ABC', 'a')"),
    ("str(42) + str(1.5) + str(None), int('42') + int(3.9) + int(' 7 '), int('ff', 16)", "('421.5None', 52, 255)"),
    ("float('2.5'), bool(0), bool('x'), list('ab'), list(range(3))", "(2.5, False, True, ['a', 'b'], [0, 1, 2])"),
    ("dict(a=1), dict([('b', 2)]), dict({'c': 3}, d=4)", "({'a': 1}, {'b': 2}, {'c': 3, 'd': 4})"),
    ("min(3, 1, 2), max([4, 9]), min(['bb', 'a'], key=len), max([], default=0)", "(1, 9, 'a', 0)"),
    ("sum([1, 2, 3]), sum([0.5], 1), sum([[1], [2]], [])", "(6, 1.5, [1, 2])"),
    ("sorted([3, 1, 2]), sorted('cab'), sorted([1, 3, 2], reverse=True)", "([1, 2, 3], ['a', 'b', 'c'], [3, 2, 1])"),
    ("enumerate(['a', 'b'], 1), zip([1, 2, 3], 'ab')", "([(1, 'a'), (2, 'b')], [(1, 'a'), (2, 'b')])"),
    ("abs(-3), abs(-2.5), round(2.567, 2), round(2.5), round(3.5)", "(3, 2.5, 2.57, 2, 4)"),
    ("{'a': 1}.get('b', 0), {'a': 1}.get('a'), {'a': 1, 'b': 2}.keys(), {'a': 1}.items()", "(0, 1, ['a', 'b'], [('a', 1)])"),
    ("[3, 1, 2].index(2), [1, 1, 2].count(1), {'a': 1}.values()", "(2, 2, [1])"),
    ("..., (), (1,), {}", "(Ellipsis, (), (1,), {})"),
]  # fmt: skip


@pytest.mark.parametrize(("expr", "printed"), EXPRESSIONS)
def test_expression(expr: str, printed: str):
    assert run(f"print(({expr}))") == printed + "\n"


def test_print_separators_and_nested_values():
    program = "print(1, 'a', [1, 'b'], {'k': None}, (1,), sep='|', end='!\\n')\nprint()\n"
    assert run(program) == "1|a|[1, 'b']|{'k': None}|(1,)!\n\n"


def test_print_shows_functions_by_name():
    assert run("def greet():\n    pass\nprint(greet, [len])\n") == (
        "<function greet> [<built-in function len>]\n"
    )


def test_while_loop_with_break_and_continue():
    program = """
total = 0
n = 0
while True:
    n += 1
    if n % 2 == 0:
        continue
    if n > 9:
        break
    total += n
print(total)
"""
    assert run(program) == "25\n"


def test_for_loop_with_tuple_unpacking_and_single_line_suites():
    program = """
pairs = {'a': 1, 'b': 2}
for key, value in pairs.items(): print(key, value)
for i, (x, y) in enumerate([(1, 2), (3, 4)]):
    print(i, x + y)
"""
    assert run(program) == "a 1\nb 2\n0 3\n1 7\n"


def test_functions_with_defaults_keywords_and_multiple_results():
    program = """
def split(total, parts=2):
    return total // parts, total % parts

q, r = split(7)
print(q, r, split(parts=4, total=9))
"""
    assert run(program) == "3 1 (2, 1)\n"


def test_recursion_and_nested_closures():
    program = """
def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)

def make_scaled(xs, factor):
    def scale(x):
        return x * factor
    result = []
    for x in xs:
        result.append(scale(x))
    return result

print(fib(20), make_scaled([1, 2], 10))
"""
    assert run(program) == "6765 [10, 20]\n"


def test_sorted_and_min_accept_portun_key_functions():
    program = """
def last_letter(word):
    return word[-1]

words = ['cab', 'abc', 'bca']
print(sorted(words, key=last_letter), min(words, key=last_letter))
"""
    assert run(program) == "['bca', 'cab', 'abc'] bca\n"


def test_assignment_forms():
    program = """
a = b = [1]
a.append(2)
x, y = 1, 2
x, y = y, x
counts = {'a': 1}
counts['a'] += 1
counts['b'] = 5
xs = [1, 2, 3]
xs[0], xs[2] = xs[2], xs[0]
xs[-1] -= 10
s = 'ab'
s += 'c'
print(a, b, x, y, counts, xs, s)
"""
    assert run(program) == "[1, 2] [1] 2 1 {'a': 2, 'b': 5} [3, 2, -9] abc\n"


def test_list_and_dict_mutating_methods():
    program = """
xs = [3, 1, 2]
xs.append(4)
xs.extend([5])
xs.insert(0, 0)
xs.remove(3)
last = xs.pop()
first = xs.pop(0)
xs.sort()
xs.reverse()
d = {'a': 1, 'b': 2}
d.update({'c': 3}, d=4)
gone = d.pop('a')
missing = d.pop('zzz', None)
copy = xs.copy()
copy.clear()
print(xs, last, first, d, gone, missing, copy)
"""
    assert run(program) == "[4, 2, 1] 5 0 {'b': 2, 'c': 3, 'd': 4} 1 None []\n"


# ---------------------------------------------------------------------- value semantics


VALUE_SEMANTICS = [
    ("a = [1, 2]\nb = a\nb.append(3)\nprint(a, b)\n", "[1, 2] [1, 2, 3]"),
    ("def add(xs):\n    xs.append(9)\n    return xs\nys = [1]\nzs = add(ys)\nprint(ys, zs)\n", "[1] [1, 9]"),
    ("def f(xs=[]):\n    xs.append(1)\n    return xs\nprint(f(), f())\n", "[1] [1]"),
    ("row = [0]\ngrid = [row, row]\ngrid[0].append(1)\nprint(grid, row)\n", "[[0, 1], [0]] [0]"),
    ("rows = [[1], [2]]\nfor row in rows:\n    row.append(0)\nprint(rows)\n", "[[1], [2]]"),
    ("xs = [1, 2]\nfor x in xs:\n    xs.append(x)\nprint(xs)\n", "[1, 2, 1, 2]"),
    ("inner = [1]\nd = {'k': inner}\nd['k'].append(2)\nprint(inner, d)\n", "[1] {'k': [1, 2]}"),
    ("a = [1]\nb = []\nb.append(a)\na.append(2)\nprint(b)\n", "[[1]]"),
    ("t = ([1],)\nu = t\nu[0].append(2)\nprint(t, u)\n", "([1],) ([1, 2],)"),
    ("d = {'xs': [1]}\nxs = d.get('xs')\nxs.append(2)\nprint(d)\n", "{'xs': [1]}"),
    ("xs = [1]\nxs.extend(xs)\nxs.append(xs)\nprint(xs)\n", "[1, 1, [1, 1]]"),
]  # fmt: skip


@pytest.mark.parametrize(("program", "printed"), VALUE_SEMANTICS)
def test_value_semantics(program: str, printed: str):
    assert run(program) == printed + "\n"


def test_closures_read_the_current_value_of_enclosing_variables():
    program = """
def outer():
    n = 1
    def show():
        return n
    n = 2
    return show()
print(outer())
"""
    assert run(program) == "2\n"


# ---------------------------------------------------------------------- runtime errors


ERRORS = [
    # (program, code, message, line, col)
    ("x = 1 / 0\n", "R306", "division by zero", 1, 5),
    ("print(5 % 0)\n", "R306", "division by zero", 1, 7),
    ("print([1, 2][5])\n", "R304", "index 5 is out of range for a list of length 2", 1, 7),
    ("xs = []\nxs.pop()\n", "R304", "pop from an empty list", 2, 1),
    ("d = {'a': 1}\nprint(d['b'])\n", "R305", "key 'b' not found", 2, 7),
    ("print('a' + 1)\n", "R303", "cannot apply '+' to str and int", 1, 7),
    ("print(-'a')\n", "R303", "cannot apply unary '-' to str", 1, 7),
    ("print(1 < 'a')\n", "R303", "cannot compare int and str with '<'", 1, 7),
    ("print(max(1, 'a'))\n", "R303", "cannot compare str and int with '>'", 1, 7),
    ("print('%d' % 3)\n", "R303", "'%' works on numbers only", 1, 7),
    ("x = [1]\nprint(x is [1])\n", "R303", "`is` can only compare with None, True or False", 2, 7),
    ("print(int('abc'))\n", "R309", "invalid integer: 'abc'", 1, 7),
    ("print((-8) ** 0.5)\n", "R309", "a negative number cannot be raised to a fractional power", 1, 7),
    ("a, b = [1, 2, 3]\n", "R309", "too many values to unpack (expected 2)", 1, 1),
    ("a, b, c = [1, 2]\n", "R309", "not enough values to unpack (expected 3, got 2)", 1, 1),
    ("xs = [1]\nxs.remove(2)\n", "R309", "list.remove(x): value not found", 2, 1),
    ("assert 1 > 2, 'math'\n", "R307", "assertion failed: math", 1, 1),
    ("assert False\n", "R307", "assertion failed", 1, 1),
    ("x = [1]\nx.push(2)\n", "R310", "list has no method 'push'", 2, 1),
    ("x = 'a'\nprint(x.size)\n", "R310", "str has no attribute 'size'", 2, 7),
    ("x = []\nadd = x.append\n", "R310", "methods cannot be used as values; call `.append(...)` directly", 2, 7),
    ("def f(a):\n    return a\nf(1, 2)\n", "R311", "f() takes 1 argument but 2 were given", 3, 1),
    ("def f(a):\n    return a\nf()\n", "R311", "f() missing required argument 'a'", 3, 1),
    ("def f(a):\n    return a\nf(b=1)\n", "R311", "f() got an unexpected keyword argument 'b'", 3, 1),
    ("def f(a):\n    return a\nf(1, a=2)\n", "R311", "f() got multiple values for argument 'a'", 3, 1),
    ("print('a'.split(1))\n", "R303", "str.split() argument 'sep' must be str or None, not int", 1, 7),
    ("print(len(1, 2))\n", "R311", "len() takes 1 argument but 2 were given", 1, 7),
    ("x = 5\nx()\n", "R303", "a value of type int cannot be called", 2, 1),
    ("print(len(5))\n", "R303", "int has no length", 1, 7),
    ("for c in 5:\n    pass\n", "R303", "cannot iterate over int", 1, 10),
    ("print(y)\ny = 1\n", "R302", "variable 'y' is used before it is assigned", 1, 7),
    ("def f():\n    print(z)\n    z = 1\nf()\n", "R302", "variable 'z' is used before it is assigned", 2, 11),
    ("d = {[1]: 2}\n", "R303", "a list cannot be used as a dictionary key", 1, 6),
    ("s = 'abc'\ns[0] = 'x'\n", "R303", "cannot assign to an index of a str", 2, 1),
    ("print(range(3, 0, 0))\n", "R309", "range() step must not be zero", 1, 7),
    ("print(sum(['a', 'b'], ''))\n", "R303", "sum() cannot add strings", 1, 7),
    ("print(f'{[1]:>5}')\n", "R303", "format spec '>5' is not supported for list", 1, 10),
]  # fmt: skip


@pytest.mark.parametrize(("program", "code", "message", "line", "col"), ERRORS)
def test_runtime_error(program: str, code: str, message: str, line: int, col: int):
    diag = run_error(program).diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)


def test_runtime_error_shows_the_call_stack():
    program = """def divide(a, b):
    return a / b

def average(xs):
    return divide(sum(xs), len(xs))

print(average([]))
"""
    source = Source(program, path="t.portun")
    error = run_error(program)
    assert render_text(error.diagnostic, source) == (
        "error[R306]: division by zero\n"
        " --> t.portun:2:12\n"
        "  |\n"
        "2 |     return a / b\n"
        "  |            ^^^^^\n"
        "  |\n"
        "  = note: in `divide` (called at line 5)\n"
        "  = note: in `average` (called at line 7)\n"
    )


def test_format_hint_for_percent_operator():
    assert run_error("print('%d' % 3)\n").diagnostic.help == [
        'use an f-string to format text: f"{value}"'
    ]


def test_recursion_is_bounded():
    error = run_error("def f(n):\n    return f(n + 1)\nf(0)\n")
    diag = error.diagnostic
    assert (diag.code, diag.message) == ("R308", "maximum call depth of 500 exceeded")
    assert len(diag.notes) <= 11  # the call stack is abbreviated


def test_deep_recursion_within_the_limit_works_and_limit_is_restored():
    before = sys.getrecursionlimit()
    program = "def depth(n):\n    if n == 0:\n        return 0\n    return 1 + depth(n - 1)\nprint(depth(490))\n"
    assert run(program) == "490\n"
    assert sys.getrecursionlimit() == before


@pytest.mark.parametrize(
    ("declared", "code"),
    [
        ('extern python "a_module_that_is_missing":\n    def sqrt(x: float)', "R316"),
        ('extern python "math":\n    def sqrt(x: float, y: float)', "S018"),
    ],
)
def test_a_program_that_never_starts_leaves_the_limit_as_it_was(declared, code):
    """A function that cannot be loaded, or that does not match its declaration, stops the
    program before its first statement. The limit of nested calls belongs to the whole process:
    a host that runs many programs must not end up without one."""
    before = sys.getrecursionlimit()
    for _ in range(2):
        services = Services(externs=PythonExterns())
        [diag] = run_source(Source(f"{declared}\nprint(1)\n"), services=services).diagnostics
        assert (diag.code, sys.getrecursionlimit()) == (code, before)


# ---------------------------------------------------------------------- defense in depth


def test_runtime_rechecks_mutation_of_a_temporary():
    error = run_error("def items():\n    return []\nitems().append(1)\n", check=False)
    diag = error.diagnostic
    assert (diag.code, diag.message) == ("R312", "cannot modify a temporary value with '.append()'")


def test_runtime_rechecks_mutation_of_an_enclosing_variable():
    program = "log = []\ndef add(x):\n    log.append(x)\nadd(1)\n"
    diag = run_error(program, check=False).diagnostic
    assert (diag.code, diag.message) == (
        "R312",
        "cannot modify 'log' here: it belongs to an enclosing scope",
    )


def test_runtime_rechecks_index_assignment_into_an_enclosing_variable():
    program = "counts = {}\ndef bump(k):\n    counts[k] = 1\nbump('a')\n"
    assert run_error(program, check=False).diagnostic.code == "R312"


def test_runtime_refuses_imports():
    with pytest.raises(PortunSecurityError) as info:
        run("import math\n", check=False)
    diag = info.value.diagnostic
    assert (diag.code, diag.message) == (
        "S010",
        "Python module 'math' is not declared as a pure module",
    )
