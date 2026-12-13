"""Abstract values of the label checker, and its fallbacks when an analysis does not converge."""

from __future__ import annotations

from pathlib import Path

import pytest

from portun import checker
from portun.abstract import (
    EMPTY,
    MAX_SHAPE_DEPTH,
    STR,
    AValue,
    Shape,
    Step,
    Target,
    container,
)
from portun.diagnostics import render_all
from portun.driver import check_source
from portun.labels import BOTTOM, UNTRUSTED
from portun.source import Source

HEADER = (
    (Path(__file__).resolve().parents[1] / "security" / "accept" / "a02_allowlist_then_send.portun")
    .read_text(encoding="utf-8")
    .split("\ncontacts = my_contacts()")[0]
)


def test_flows_never_change_equality():
    step = Step("read_inbox()", 3, "untrusted, private", "source")
    assert AValue(UNTRUSTED, STR, (step,), ()) == AValue(UNTRUSTED, STR)
    assert hash(AValue(UNTRUSTED, STR, (step,), ())) == hash(AValue(UNTRUSTED, STR))


def test_join_keeps_the_flow_that_explains_the_label():
    step = Step("read_inbox()", 3, "untrusted, private", "source")
    tainted = AValue(UNTRUSTED, STR, (step,), ())
    joined = AValue(BOTTOM, STR) | tainted
    assert joined.label == UNTRUSTED
    assert joined.integrity_flow == (step,)


def depth(shape: Shape) -> int:
    levels = 0
    while shape.items is not None and not shape.deep:
        levels += 1
        shape = shape.items
    return levels


def test_nesting_is_capped_so_fixed_points_terminate():
    shape: Shape = STR
    for _ in range(3 * MAX_SHAPE_DEPTH):
        shape = container("list", shape)
        assert depth(shape) <= MAX_SHAPE_DEPTH
    flat = Shape(kinds=frozenset({"list"}), deep=True)
    assert flat.element() is flat


def test_repeated_joins_reach_a_fixed_point():
    shape: Shape = STR
    for _ in range(4 * MAX_SHAPE_DEPTH):
        new = shape.join(container("list", shape))
        if new == shape:
            break
        shape = new
    else:
        pytest.fail("x = [x] in a loop never converges")


def test_capping_keeps_every_function():
    target = Target(builtin="len")
    shape: Shape = Shape(funcs=frozenset({target}))
    for _ in range(3 * MAX_SHAPE_DEPTH):
        shape = container("list", shape)
        assert target in checker._callable(shape)


def test_calls_reach_functions_at_any_level():
    target = Target(builtin="len")
    nested = container("tuple", container("list", Shape(funcs=frozenset({target}))))
    assert checker._callable(nested) == frozenset({target})
    assert checker._callable(EMPTY) == frozenset()


TRUSTED_LOOP = HEADER + (
    "contacts = my_contacts()\n"
    "to = contacts[0]\n"
    "for contact in contacts:\n"
    "    to = contact\n"
    'send_email(to, "Hi", "Hello")\n'
)

TRUSTED_RECURSION = HEADER + (
    "def pick(contacts, n):\n"
    "    if n <= 0:\n"
    "        return contacts[0]\n"
    "    return pick(contacts, n - 1)\n"
    "\n"
    'send_email(pick(my_contacts(), 3), "Hi", "Hello")\n'
)


@pytest.mark.parametrize("text", [TRUSTED_LOOP, TRUSTED_RECURSION])
def test_trusted_programs_are_accepted(text):
    assert check_source(Source(text, path="t.portun")).diagnostics == []


def test_a_loop_that_does_not_converge_becomes_untrusted_and_private(monkeypatch):
    monkeypatch.setattr(checker, "MAX_LOOP_ROUNDS", 1)
    [diag] = check_source(Source(TRUSTED_LOOP, path="t.portun")).diagnostics
    assert diag.code == "S001"
    assert diag.flow[0].expr == "loop (too complex to analyze)"
    assert diag.flow[0].label == "untrusted, private"


def test_recursion_that_does_not_converge_becomes_untrusted_and_private(monkeypatch):
    monkeypatch.setattr(checker, "MAX_RECURSION_ROUNDS", 1)
    [diag] = check_source(Source(TRUSTED_RECURSION, path="t.portun")).diagnostics
    assert diag.code == "S001"
    assert diag.flow[0].expr == "pick(...) (too complex to analyze)"


def test_a_sink_in_a_loop_body_is_checked_again_after_the_fallback(monkeypatch):
    """The fallback must reach sinks inside the body, not only the values after the loop."""
    monkeypatch.setattr(checker, "MAX_LOOP_ROUNDS", 1)
    text = HEADER + (
        "contacts = my_contacts()\n"
        "to = contacts[0]\n"
        "for contact in contacts:\n"
        '    send_email(to, "Hi", "Hello")\n'
        "    to = contact\n"
    )
    [diag] = check_source(Source(text, path="t.portun")).diagnostics
    assert diag.code == "S001"
    assert diag.flow[0].expr == "loop (too complex to analyze)"


GROWING_LOOP = (
    "def wrap(g):\n"
    "    def h():\n"
    "        return g\n"
    "    return h\n"
    "\n"
    "x = len\n"
    "for i in range(3):\n"
    "    x = wrap(x)\n"
    "print(x)\n"
)

GROWING_RECURSION = (
    "def wrap(g):\n"
    "    def h():\n"
    "        return g\n"
    "    return h\n"
    "\n"
    "def f(n):\n"
    "    if n == 0:\n"
    "        return len\n"
    "    return wrap(f(n - 1))\n"
    "\n"
    "f(3)\n"
)

DEEP_CALLS = "def f(g):\n    def h():\n        return g\n    return f(h)\n\nf(len)\n"


def _rendered(text: str) -> str:
    source = Source(text, path="t.portun")
    return render_all(check_source(source).diagnostics, source)


def test_a_loop_whose_shapes_never_settle_is_rejected():
    assert _rendered(GROWING_LOOP) == (
        "error[S014]: program too complex to check\n"
        " --> t.portun:7:1\n"
        "  |\n"
        "7 | for i in range(3):\n"
        "  | ^^^^^^^^^^^^^^^^^ the checker cannot finish analyzing this loop\n"
        "  |\n"
        "  = help: functions created anew on each pass cannot be followed\n"
        "  = help: define them once, at the top level\n"
    )


def test_recursion_whose_shapes_never_settle_is_rejected():
    [diag] = check_source(Source(GROWING_RECURSION, path="t.portun")).diagnostics
    assert (diag.code, diag.span.line, diag.label) == (
        "S014",
        6,
        "the checker cannot finish analyzing calls of `f`",
    )


def test_call_contexts_that_nest_without_end_are_rejected():
    [diag] = check_source(Source(DEEP_CALLS, path="t.portun")).diagnostics
    assert (diag.code, diag.span.line, diag.span.col) == ("S014", 1, 5)
    assert diag.label == "the checker cannot finish analyzing calls of `f`"
