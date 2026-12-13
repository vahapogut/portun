"""Deeply nested programs end with an E111 syntax error, never a Python RecursionError.

The parser stops at 100 nested levels (brackets, calls, unary operators, ``not``, ``**``,
blocks), and a parsed program may be at most 200 nodes deep (long operator chains build deep
trees). Every later stage walks the tree recursively, so these limits keep them all safe.
"""

from __future__ import annotations

import io

import pytest

from portun.driver import check_source, run_source
from portun.errors import PortunSyntaxError
from portun.parser import MAX_NESTING, MAX_TREE_DEPTH, parse
from portun.source import Source

NESTED = "expression is nested too deeply (more than 100 levels)"
NESTED_HELP = ["store parts of it in variables first"]
BLOCKS = "blocks are nested too deeply (more than 100 levels)"
BLOCKS_HELP = ["move the inner code into a function"]
DEEP = "the program is nested too deeply (more than 200 levels)"
DEEP_HELP = ["split long expressions into several assignments"]


def syntax_error(text: str) -> tuple[str, str, list[str], int, int]:
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source(text))
    diag = info.value.diagnostic
    return diag.code, diag.message, diag.help, diag.span.line, diag.span.col


def test_the_limits():
    assert (MAX_NESTING, MAX_TREE_DEPTH) == (100, 200)


@pytest.mark.parametrize(
    ("opener", "closer", "col"),
    [
        ("(", ")", 105),  # the 101st bracket
        ("[", "]", 105),
        ("f(", ")", 205),
        ("x[", "]", 205),
        ("{1: ", "}", 402),  # the key inside the 100th bracket
        ("(1, ", ")", 402),
    ],
)
def test_deep_brackets(opener: str, closer: str, col: int):
    text = "y = " + opener * 5000 + "1" + closer * 5000 + "\n"
    assert syntax_error(text) == ("E111", NESTED, NESTED_HELP, 1, col)


@pytest.mark.parametrize("prefix", ["-", "+", "not ", "2 ** "])
def test_deep_unary_and_power_chains(prefix: str):
    text = "y = " + prefix * 5000 + "1\n"
    code, message, help, line, col = syntax_error(text)
    assert (code, message, help, line) == ("E111", NESTED, NESTED_HELP, 1)
    assert col == 5 + 100 * len(prefix)


def test_deep_conditional_expressions():
    text = "y = " + "1 if x else " * 5000 + "1\n"
    code, message, *_ = syntax_error(text)
    assert (code, message) == ("E111", NESTED)


def test_deep_blocks():
    lines = ["    " * depth + "if x:" for depth in range(150)]
    text = "\n".join([*lines, "    " * 150 + "pass", ""])
    assert syntax_error(text) == ("E111", BLOCKS, BLOCKS_HELP, 101, 401)


def test_deep_blocks_inside_functions_count_too():
    lines = ["def f():"] + ["    " * depth + "while x:" for depth in range(1, 120)]
    text = "\n".join([*lines, "    " * 120 + "pass", ""])
    code, message, *_ = syntax_error(text)
    assert (code, message) == ("E111", BLOCKS)


def test_a_long_operator_chain_builds_a_deep_tree():
    text = "y = 1" + " + 1" * 5000 + "\n"
    code, message, help, line, _ = syntax_error(text)
    assert (code, message, help, line) == ("E111", DEEP, DEEP_HELP, 1)


def test_a_long_attribute_chain_builds_a_deep_tree():
    text = "y = a" + ".b" * 5000 + "\n"
    code, message, *_ = syntax_error(text)
    assert (code, message) == ("E111", DEEP)


def test_programs_at_the_limits_check_and_run():
    """Nesting just under the limits passes every stage: parse, check and run."""
    nested = "[" * 99 + "1" + "]" * 99
    negated = "-" * 99 + "1"
    chain = "1" + " + 1" * 180
    body = [f"a = {nested}", f"b = {negated}", f"c = {chain}"]
    blocks = ["    " * depth + "if True:" for depth in range(99)]
    blocks.append("    " * 99 + "print(b, c)")
    text = "\n".join([*body, *blocks, ""])
    assert check_source(Source(text)).diagnostics == []
    out = io.StringIO()
    result = run_source(Source(text), stdout=out)
    assert result.error is None
    assert out.getvalue() == "-1 181\n"
