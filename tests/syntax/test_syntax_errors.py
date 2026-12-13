"""Syntax errors (E1xx): exact messages, positions and help lines (SPEC Phase 1).

Lexical errors are covered in test_lexer.py; this file covers errors found while parsing.
"""

from __future__ import annotations

import pytest

from portun.diagnostics import render_text
from portun.errors import PortunSyntaxError
from portun.parser import parse
from portun.source import Source

CASES = [
    # (source, code, message, line, col)
    ("if x > 1\n    pass\n", "E110", "expected ':' after if condition", 1, 9),
    ("if a:\n    pass\nelif b\n    pass\n", "E110", "expected ':' after elif condition", 3, 7),
    ("while True\n    pass\n", "E110", "expected ':' after while condition", 1, 11),
    ("for x in range(3)\n    pass\n", "E110", "expected ':' after for loop header", 1, 18),
    ("def f(x)\n    return x\n", "E110", "expected ':' after function signature", 1, 9),
    ("for x range(3):\n    pass\n", "E110", "expected 'in' after for loop variable", 1, 7),
    ("def (x):\n    pass\n", "E110", "expected function name after 'def'", 1, 5),
    ("if x = 1:\n    pass\n", "E111", "'=' assigns a value; use '==' to compare", 1, 6),
    ("x = \n", "E111", "expected an expression after '='", 1, 5),
    ("x = 1 2\n", "E111", "expected end of line, found number", 1, 7),
    ("else:\n    pass\n", "E111", "'else' without a matching 'if'", 1, 1),
    ("x = a +\n", "E111", "expected an expression after '+'", 1, 8),
    ("if True:\npass\n", "E105", "expected an indented block after 'if' statement on line 1", 2, 1),
    ("def f():\nreturn 1\n", "E105", "expected an indented block after function definition on line 1", 2, 1),
    ("  x = 1\n", "E105", "unexpected indent", 1, 1),
    ("f() = 3\n", "E112", "cannot assign to a function call", 1, 1),
    ("1 = x\n", "E112", "cannot assign to a literal", 1, 1),
    ("a + b = c\n", "E112", "cannot assign to an expression", 1, 1),
    ("for f() in xs:\n    pass\n", "E112", "a for loop variable must be a name or a tuple of names", 1, 5),
    ("class Invoice:\n    pass\n", "E113", "classes are not supported in Portun", 1, 1),
    ("try:\n    x = 1\nexcept:\n    pass\n", "E113", "`try` is not supported in Portun", 1, 1),
    ("f = lambda x: x\n", "E113", "`lambda` is not supported in Portun", 1, 5),
    ("squares = [x * x for x in nums]\n", "E113", "comprehensions are not supported yet; use a for loop", 1, 18),
    ("x = {1, 2}\n", "E113", "set literals are not supported in Portun", 1, 5),
    ("from os import path\n", "E113", "`from ... import` is not supported in Portun", 1, 1),
    ("global count\n", "E113", "`global` is not supported in Portun", 1, 1),
    ("x = a & b\n", "E113", "the '&' operator is not supported in Portun", 1, 7),
    ("x //= 2\n", "E113", "augmented assignment '//=' is not supported", 1, 3),
    ("for x in xs:\n    pass\nelse:\n    pass\n", "E113", "'else' after a loop is not supported in Portun", 3, 1),
    ("break\n", "E114", "'break' outside loop", 1, 1),
    ("def f():\n    for x in xs:\n        def g():\n            continue\n", "E114", "'continue' outside loop", 4, 13),
    ("return 1\n", "E114", "'return' outside function", 1, 1),
    ("f(a=1, 2)\n", "E116", "positional argument follows keyword argument", 1, 8),
    ("f(a=1, a=2)\n", "E116", "keyword argument repeated: 'a'", 1, 8),
    ("def f(a=1, b):\n    pass\n", "E117", "parameter without a default follows a parameter with a default", 1, 12),
    ("def f(x, x):\n    pass\n", "E117", "duplicate parameter 'x'", 1, 10),
    ("def f(*args):\n    pass\n", "E113", "`*args`, `**kwargs` and `/` parameters are not supported in Portun", 1, 7),
    ('print(f"{x +}")\n', "E111", "expected an expression after '+'", 1, 13),
    ("foo(1, 2\nbar = 3\n", "E106", "'(' was never closed", 1, 4),
]  # fmt: skip


@pytest.mark.parametrize(("text", "code", "message", "line", "col"), CASES)
def test_syntax_error(text: str, code: str, message: str, line: int, col: int):
    with pytest.raises(PortunSyntaxError) as info:
        parse(Source(text, path="t.portun"))
    diag = info.value.diagnostic
    assert (diag.code, diag.message, diag.span.line, diag.span.col) == (code, message, line, col)


def error_text(text: str) -> str:
    source = Source(text, path="bad.portun")
    with pytest.raises(PortunSyntaxError) as info:
        parse(source)
    return render_text(info.value.diagnostic, source)


def test_missing_colon_renders_with_caret_and_help():
    assert error_text("x = 3\nif x > 1\n    print(x)\n") == (
        "error[E110]: expected ':' after if condition\n"
        " --> bad.portun:2:9\n"
        "  |\n"
        "2 | if x > 1\n"
        "  |         ^ expected ':'\n"
        "  |\n"
        "  = help: add ':' at the end of the line\n"
    )


def test_unsupported_feature_suggests_an_alternative():
    assert error_text("f = lambda x: x + 1\n") == (
        "error[E113]: `lambda` is not supported in Portun\n"
        " --> bad.portun:1:5\n"
        "  |\n"
        "1 | f = lambda x: x + 1\n"
        "  |     ^^^^^^\n"
        "  |\n"
        "  = help: define a function with `def` instead\n"
    )


def test_comparison_typo_points_at_equals_sign():
    assert error_text("if total = 10:\n    pass\n").splitlines()[4] == "  |          ^"
