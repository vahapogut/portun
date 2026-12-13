"""Scope resolution: undefined names, value-semantics mutation rules and imports."""

from __future__ import annotations

from portun import ast as A
from portun.parser import parse
from portun.resolver import resolve
from portun.source import Source


def check(text: str):
    source = Source(text, path="t.portun")
    module = parse(source)
    return module, resolve(module, source)


def codes(text: str) -> list[tuple[str, int]]:
    _, result = check(text)
    return [(d.code, d.span.line) for d in result.diagnostics]


def test_undefined_name_suggests_a_close_match():
    _, result = check("count = 1\nprint(cout)\n")
    (diag,) = result.diagnostics
    assert (diag.code, diag.message) == ("E201", "name 'cout' is not defined")
    assert (diag.span.line, diag.span.col) == (2, 7)
    assert diag.help == ["did you mean `count`?"]


def test_builtins_and_later_globals_are_visible_in_functions():
    assert (
        codes(
            "def f():\n    return len(items) + helper()\nitems = [1]\ndef helper():\n    return 2\n"
        )
        == []
    )


def test_function_locals_include_params_assignments_loop_targets_and_nested_defs():
    module, result = check(
        "def f(a, b=1):\n    c = a\n    for i, j in pairs:\n        pass\n    def g():\n        pass\n"
    )
    fn = module.body[0]
    assert isinstance(fn, A.FunctionDef)
    assert result.function_locals[fn] == frozenset({"a", "b", "c", "i", "j", "g"})
    assert result.diagnostics[0].message == "name 'pairs' is not defined"


def test_nested_function_reads_enclosing_variables():
    assert (
        codes("def outer(x):\n    def inner():\n        return x * 2\n    return inner()\n") == []
    )


def test_function_cannot_append_to_a_global_list():
    _, result = check("log = []\ndef add(x):\n    log.append(x)\n")
    (diag,) = result.diagnostics
    assert diag.code == "E202"
    assert diag.message == "cannot modify 'log' here: it belongs to an enclosing scope"
    assert diag.help == ["pass it to the function as an argument and return the new value"]
    assert (diag.span.line, diag.span.col) == (3, 5)


def test_function_cannot_assign_into_an_enclosing_dict():
    assert codes("counts = {}\ndef bump(k):\n    counts[k] = 1\n") == [("E202", 3)]


def test_nested_function_cannot_modify_outer_function_variable():
    assert codes("def f():\n    xs = []\n    def g():\n        xs.pop()\n    g()\n") == [
        ("E202", 4)
    ]


def test_functions_may_modify_their_own_collections():
    assert (
        codes(
            "def f(xs):\n    xs.append(1)\n    ys = {}\n    ys['a'] = xs\n    ys['a'].append(2)\n    return ys\n"
        )
        == []
    )


def test_module_level_code_may_modify_module_variables():
    assert codes("xs = []\nxs.append(1)\nd = {'k': []}\nd['k'].append(2)\n") == []


def test_cannot_modify_a_temporary_value():
    _, result = check("def items():\n    return []\nitems().append(1)\n")
    (diag,) = result.diagnostics
    assert diag.code == "E203"
    assert diag.message == "cannot modify a temporary value with '.append()'"
    assert diag.help == ["store the value in a variable first"]


def test_imports_are_rejected_until_pure_modules_are_supported():
    _, result = check("import math as m\nprint(m)\n")
    (diag,) = result.diagnostics
    assert diag.code == "S010"
    assert diag.message == "Python module 'math' is not declared as a pure module"


def test_all_errors_are_reported_in_source_order():
    assert codes("print(a)\nxs = []\ndef f():\n    xs.append(b)\n") == [
        ("E201", 1),
        ("E202", 4),
        ("E201", 4),
    ]


def test_unknown_receiver_is_reported_once_as_undefined():
    assert codes("def f():\n    missing.append(1)\n") == [("E201", 2)]


def test_parameter_defaults_are_resolved_in_the_enclosing_scope():
    assert codes("def f(x=y):\n    return x\n") == [("E201", 1)]
