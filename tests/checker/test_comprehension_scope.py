"""Scopes of comprehensions (ADR-0062): their variables are local, as in Python 3, and nothing
inside them may modify a variable, because the label of the change would be lost."""

from __future__ import annotations

from portun.declarations import check_declarations
from portun.parser import parse
from portun.resolver import resolve
from portun.source import Source


def diagnostics(text: str):
    source = Source(text, path="t.portun")
    return resolve(parse(source), source).diagnostics


def test_comprehension_variables_are_visible_inside_only():
    (diag,) = diagnostics("xs = [1]\nys = [x for x in xs]\nprint(x)\n")
    assert (diag.code, diag.message, diag.span.line) == ("E201", "name 'x' is not defined", 3)


def test_later_for_clauses_and_filters_see_earlier_variables():
    text = "rows = [[1]]\nys = [y for row in rows if row for y in row if y > row[0]]\n"
    assert diagnostics(text) == []


def test_a_comprehension_cannot_modify_its_own_variable():
    (diag,) = diagnostics("rows = [[1]]\nys = [row.append(1) for row in rows]\n")
    assert diag.code == "E202"
    assert diag.message == "cannot modify 'row' inside a comprehension"
    assert diag.help == ["use a for loop to change it"]
    assert (diag.span.line, diag.span.col) == (2, 7)


def test_a_comprehension_cannot_modify_an_enclosing_variable():
    (diag,) = diagnostics("out = []\nys = [out.append(x) for x in [1, 2]]\n")
    assert (diag.code, diag.message) == ("E202", "cannot modify 'out' inside a comprehension")


def test_a_filtered_comprehension_cannot_pop_from_its_variable():
    (diag,) = diagnostics("rows = [[1]]\nys = [row.pop() for row in rows if row]\n")
    assert (diag.code, diag.message) == ("E202", "cannot modify 'row' inside a comprehension")


def test_the_first_iterable_belongs_to_the_enclosing_scope():
    assert diagnostics("stack = [[1], [2]]\nys = [x for x in stack.pop()]\n") == []


def test_the_first_iterable_of_a_comprehension_in_a_function_follows_function_rules():
    text = "stack = [[1]]\ndef f():\n    return [x for x in stack.pop()]\n"
    (diag,) = diagnostics(text)
    assert (diag.code, diag.message) == (
        "E202",
        "cannot modify 'stack' here: it belongs to an enclosing scope",
    )


def test_a_later_iterable_belongs_to_the_comprehension():
    (diag,) = diagnostics("rows = [[1]]\nys = [y for r in [1] for y in rows.pop()]\n")
    assert (diag.code, diag.message) == ("E202", "cannot modify 'rows' inside a comprehension")


def test_a_comprehension_variable_cannot_rebind_a_record():
    text = "record Email:\n    sender: str\n\nys = [Email for Email in [1]]\n"
    source = Source(text, path="t.portun")
    module = parse(source)
    diags = check_declarations(module, source).diagnostics
    assert [(d.code, d.message) for d in diags] == [
        ("E205", "'Email' is a record and cannot be redefined")
    ]
