"""Which functions may be called again while one of their calls is still running (ADR-0070).

The checker and the interpreter bind the parameters of such a function under the control label
of the call, so both must find the same functions: `portun.blocks.recursive_functions` decides
from the program text alone. It may name too many functions, never too few.
"""

from __future__ import annotations

from portun.blocks import recursive_functions
from portun.parser import parse
from portun.source import Source


def recursive(text: str) -> list[str]:
    module = parse(Source(text, path="main.portun"))
    return sorted(fn.name for fn in recursive_functions(module.body))


def test_a_function_that_calls_itself():
    text = """\
def down(n):
    if n <= 0:
        return 0
    return down(n - 1)

def helper(n):
    return n + 1

print(down(helper(2)))
"""
    assert recursive(text) == ["down"]


def test_functions_that_call_each_other():
    text = """\
def even(n):
    if n == 0:
        return True
    return odd(n - 1)

def odd(n):
    if n == 0:
        return False
    return even(n - 1)

def plain(n):
    return even(n)
"""
    assert recursive(text) == ["even", "odd"]


def test_a_call_through_a_parameter_reaches_every_function_used_as_a_value():
    text = """\
def apply(f, x):
    return f(x)

def walk(n):
    if n <= 0:
        return 0
    return apply(walk, n - 1)

def leaf(n):
    return n

print(apply(leaf, 1))
"""
    # `apply` calls a value it was given, and `walk` is given away as a value.
    assert recursive(text) == ["apply", "walk"]


def test_a_call_through_a_variable():
    text = """\
def climb(n):
    if n <= 0:
        return 0
    return again(n - 1)

again = climb
"""
    assert recursive(text) == ["climb"]


def test_a_call_through_another_expression():
    text = """\
def first(n):
    return table[0](n)

table = [first]
"""
    assert recursive(text) == ["first"]


def test_key_functions_are_called_back():
    text = """\
def rank(xs):
    return len(sorted(xs, key=rank))

def order(xs):
    xs.sort(key=order)
    return xs

def smallest(xs):
    return min(xs, key=smallest)

def second(xs):
    return sorted(xs, second)
"""
    assert recursive(text) == ["order", "rank", "second", "smallest"]


def test_built_ins_methods_and_namespaces_call_nothing_back():
    text = """\
def tidy(xs):
    xs.append(len(xs))
    xs.sort()
    found = allowlist.match(str(xs), ["a"])
    return sorted(xs) + [max(1, 2), min(xs)]

keep = tidy
"""
    assert recursive(text) == []


def test_a_nested_function_that_calls_the_enclosing_one():
    text = """\
def outer(n):
    def inner(m):
        return outer(m - 1)
    if n <= 0:
        return 0
    return inner(n)
"""
    assert recursive(text) == ["inner", "outer"]


def test_a_default_runs_in_the_function_that_defines_it():
    text = """\
def outer(n):
    def inner(m=outer(0)):
        return m
    return inner()

def other(n):
    def unused(m=n):
        return other
    return n
"""
    assert recursive(text) == ["outer"]


def test_every_function_with_the_called_name_counts():
    text = """\
def a(n):
    def step(m):
        return m
    return step(n)

def b(n):
    def step(m):
        return b(m)
    return step(n)
"""
    assert recursive(text) == ["b", "step"]
