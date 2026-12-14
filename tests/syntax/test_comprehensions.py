"""List and dict comprehensions: structure, spans and syntax errors (ADR-0062)."""

from __future__ import annotations

import pytest

from portun import ast as A
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.source import Source, Span


def value_of(text: str) -> A.Expr:
    (stmt,) = parse(Source(f"__x = {text}\n", path="t.portun")).body
    assert isinstance(stmt, A.Assign)
    return stmt.value


def test_list_comprehension_with_a_filter():
    comp = value_of("[x * 2 for x in xs if x > 1 if x < 9]")
    assert isinstance(comp, A.ListComp)
    assert isinstance(comp.elt, A.BinOp)
    (gen,) = comp.generators
    assert isinstance(gen.target, A.Name)
    assert gen.target.id == "x"
    assert isinstance(gen.iter, A.Name)
    assert gen.iter.id == "xs"
    assert [type(cond) for cond in gen.ifs] == [A.Compare, A.Compare]
    assert comp.span == Span(1, 7, 1, 44)
    assert gen.span == Span(1, 14, 1, 43)


def test_several_for_clauses_and_tuple_targets():
    comp = value_of("[(k, v) for k, v in pairs for w in v]")
    assert isinstance(comp, A.ListComp)
    first, second = comp.generators
    assert isinstance(first.target, A.TupleExpr)
    assert [elt.id for elt in first.target.elts if isinstance(elt, A.Name)] == ["k", "v"]
    assert isinstance(second.iter, A.Name)
    assert second.iter.id == "v"
    assert first.ifs == []
    assert second.ifs == []


def test_dict_comprehension():
    comp = value_of("{k: len(k) for k in names if k}")
    assert isinstance(comp, A.DictComp)
    assert isinstance(comp.key, A.Name)
    assert comp.key.id == "k"
    assert isinstance(comp.value, A.Call)
    (gen,) = comp.generators
    assert len(gen.ifs) == 1


def test_the_element_may_be_a_conditional_expression():
    comp = value_of("[a if a else b for a in xs]")
    assert isinstance(comp, A.ListComp)
    assert isinstance(comp.elt, A.IfExp)


def test_comprehensions_nest():
    comp = value_of("[[y for y in row] for row in rows]")
    assert isinstance(comp, A.ListComp)
    assert isinstance(comp.elt, A.ListComp)


def test_the_iterable_ends_at_if():
    comp = value_of("[x for x in a or b if x]")
    assert isinstance(comp, A.ListComp)
    (gen,) = comp.generators
    assert isinstance(gen.iter, A.BoolOp)
    assert len(gen.ifs) == 1


ERRORS = [
    # (source, code, message, line, col)
    ("g = (x for x in xs)\n", "E113", "generator expressions are not supported in Portun", 1, 8),
    ("t = sum(x for x in xs)\n", "E113", "generator expressions are not supported in Portun", 1, 11),
    ("s = {x for x in xs}\n", "E113", "set comprehensions are not supported in Portun", 1, 8),
    ("p = [x, y for x in xs]\n", "E111", "a tuple before 'for' needs parentheses", 1, 6),
    ("p = [x for f() in xs]\n", "E112", "a for loop variable must be a name or a tuple of names", 1, 12),
    ("p = [x for x xs]\n", "E110", "expected 'in' after for loop variable", 1, 14),
    ("p = [x for x in xs, ys]\n", "E110", "expected ']' after comprehension", 1, 19),
    ("p = {k: v for k in xs, ys}\n", "E110", "expected '}' after comprehension", 1, 22),
    ("[x for x in xs] = 3\n", "E112", "cannot assign to a comprehension", 1, 1),
    ("{k: 1 for k in xs} = 3\n", "E112", "cannot assign to a comprehension", 1, 1),
]  # fmt: skip


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), ERRORS)
def test_syntax_errors(text: str, code: str, message: str, line: int, col: int):
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source(text, path="t.portun"))
    diag = info.value.diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)


def test_generator_expression_suggests_a_list_comprehension():
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source("t = sum(x for x in xs)\n", path="t.portun"))
    assert info.value.diagnostic.help == ["use a list comprehension: [... for ...]"]


def test_set_comprehension_suggests_a_list_or_a_dict():
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source("s = {x for x in xs}\n", path="t.portun"))
    assert info.value.diagnostic.help == ["use a list comprehension, or a dict comprehension"]
