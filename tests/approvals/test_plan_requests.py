"""A person approves a plan (ADR-0096): the request of kind `plan`, on the terminal and
through the approval command (version 6 of the request, ADR-0109)."""

from __future__ import annotations

import io

from portun.runtime.approval import ApprovalRequest, Interactive, PlanText
from portun.runtime.approval_command import request_json

from .conftest import REQUEST_ID, approver, received

PROGRAM = 'use "tools.portun"\nsend_email("bob@example.com", "Hi", "x\u202e")\n'
SUMMARY = {
    "sinks": [{"function": "send_email", "kind": "external", "asks": False, "lines": [2]}],
    "values": [],
    "human_approve": 0,
    "human_confirm": 0,
    "human_choose": 0,
    "limits": {"max_sink_calls": 10, "max_llm_calls": 25, "max_steps": 10000},
}
DISPLAY = 'The plan (plan.portun):\n  1 | use "tools.portun"\n'


def plan_request() -> ApprovalRequest:
    return ApprovalRequest(
        "plan",
        "Run this plan?",
        "plan.portun",
        function="portun plan",
        plan=PlanText(
            text=PROGRAM,
            sha256="cd" * 32,
            request="Email Bob.",
            origin="the command line",
            summary=SUMMARY,
            display=DISPLAY,
        ),
    )


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_the_command_gets_the_plan_its_request_and_its_summary(tmp_path):
    decision = approver(tmp_path, "yes").answer(plan_request())
    assert decision.answer == "yes"
    [record] = received(tmp_path)
    request = record["request"]
    assert request["version"] == 6
    assert request["kind"] == "plan"
    assert request["function"] == "portun plan"
    assert request["location"] == "plan.portun"
    assert request["prompt"] == "Run this plan?"
    assert request["shown"] == []
    assert request["always"] is False
    assert request["plan"] == {
        "text": PROGRAM,
        "sha256": "cd" * 32,
        "request": {"text": "Email Bob.", "origin": "the command line"},
        "summary": SUMMARY,
    }
    assert record["raw"].isascii()  # the format character arrives as a JSON escape
    assert "\\u202e" in record["raw"]


def test_request_json_of_a_plan():
    message = request_json(plan_request(), REQUEST_ID, "plan.portun", "cd" * 32)
    assert message["plan"]["text"] == PROGRAM
    assert message["program"] == {"path": "plan.portun", "sha256": "cd" * 32}


def test_always_is_never_offered_for_a_plan(tmp_path):
    decision = approver(tmp_path, "always").answer(plan_request())
    assert decision.answer == "no"
    assert decision.problem is not None


def test_the_terminal_shows_the_plan_and_asks_to_run_it():
    out = io.StringIO()
    decision = Interactive(Terminal("y\n"), out).answer(plan_request())
    assert decision.answer == "yes"
    assert out.getvalue() == "\n" + DISPLAY + "Run this plan? [y/N] "


def test_the_terminal_never_offers_always_for_a_plan():
    out = io.StringIO()
    assert Interactive(Terminal("a\n"), out).answer(plan_request()).answer == "no"


def test_without_a_terminal_a_plan_is_denied():
    out = io.StringIO()
    decision = Interactive(io.StringIO("y\n"), out).answer(plan_request())
    assert decision.answer == "no"
    assert decision.problem == "there is no terminal to ask"
    assert out.getvalue() == "\n" + DISPLAY + "  denied: there is no terminal to ask\n"
