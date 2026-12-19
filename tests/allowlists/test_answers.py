"""Who may answer "always" (ADR-0090): only a request that names a list offers it.

On the terminal the question is ``allow? [y/N/a]`` with a line that says what ``a`` does, and
only then; the approval command learns it from ``always`` in the request; a test script may
answer ``"always"`` from Python.
"""

from __future__ import annotations

import io

import pytest

from portun.labels import Label
from portun.runtime.approval import ApprovalRequest, Interactive, Scripted, Shown, ask


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def request(remember: str | None) -> ApprovalRequest:
    return ApprovalRequest(
        kind="approve",
        prompt="Pay this account?",
        location="main.portun:7",
        shown=(Shown("value", "'GB33BUKB20201555555555'", Label()),),
        function="human.approve",
        remember=remember,
    )


@pytest.mark.parametrize(
    ("typed", "answer"),
    [("a\n", "always"), ("always\n", "always"), ("A\n", "always"), ("y\n", "yes"), ("\n", "no")],
)
def test_the_terminal_offers_always_where_a_list_is_named(typed, answer):
    out = io.StringIO()
    decision = ask(Interactive(_Terminal(typed), out), request("payees"))
    assert (decision.answer, decision.by) == (answer, "terminal")
    lines = out.getvalue().splitlines()
    assert lines[-2:] == [
        "  a = allow, and add the value to payees for the runs after this one",
        "allow? [y/N/a] ",
    ]


def test_the_terminal_does_not_offer_always_otherwise():
    out = io.StringIO()
    decision = ask(Interactive(_Terminal("a\n"), out), request(None))
    assert decision.answer == "no"
    assert out.getvalue().splitlines()[-1] == "allow? [y/N] "
    assert "a = allow" not in out.getvalue()


def test_the_list_name_is_shown_escaped():
    out = io.StringIO()
    ask(Interactive(_Terminal("n\n"), out), request("pay\x1b[2Jees"))
    assert "\x1b" not in out.getvalue()


def test_without_a_terminal_nothing_is_offered():
    out = io.StringIO()
    decision = ask(Interactive(io.StringIO("a\n"), out), request("payees"))
    assert (decision.answer, decision.problem) == ("no", "there is no terminal to ask")
    assert "a = allow" not in out.getvalue()


def test_a_script_may_answer_always():
    scripted = Scripted(["always", True, False, "always"])
    answers = [ask(scripted, request("payees")).answer for _ in range(4)]
    assert answers == ["always", "yes", "no", "always"]
    assert ask(scripted, request("payees")).answer == "no"


def test_a_script_answering_always_where_it_is_not_offered_says_no():
    decision = ask(Scripted(["always"]), request(None))
    assert (decision.answer, decision.problem) == (
        "no",
        "the answer was always, which this request does not offer",
    )


def test_a_script_function_may_answer_always():
    scripted = Scripted(lambda request: "always" if request.remember else True)
    assert ask(scripted, request("payees")).answer == "always"
    assert ask(scripted, request(None)).answer == "yes"


def test_only_true_and_always_from_a_script_allow():
    scripted = Scripted(["yes", 1, None, "a"])
    assert [ask(scripted, request("payees")).answer for _ in range(4)] == ["no"] * 4
