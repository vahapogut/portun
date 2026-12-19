"""Approval answers in a running program (ADR-0089): who answered goes into the audit log,
and a request denied without a valid answer says why."""

from __future__ import annotations

import io
from dataclasses import dataclass

from portun.runtime.approval import (
    ApprovalRequest,
    Decision,
    DenyAll,
    Interactive,
    Scripted,
    ask,
)
from portun.testing import run_program

from .conftest import REQUEST_ID, approver, request

APPROVE = """\
target = human.approve("alice@example.com", reason="Send the report to this address?")
print(f"approved {target}")
"""

CONFIRM = 'print(human.confirm("Go on?"))\n'


def entry(run, function: str) -> dict:
    [found] = [e for e in run.audit if e.get("function") == function]
    return found


def test_an_approval_by_the_command_is_logged_with_its_id_and_time(tmp_path):
    run = run_program(APPROVE, approvals=approver(tmp_path, "yes"))
    assert run.result.error is None
    assert run.stdout == "approved alice@example.com\n"
    logged = entry(run, "human.approve")
    assert logged["decision"] == "approved"
    answer = logged["answer"]
    assert (answer["answer"], answer["by"], answer["id"]) == ("yes", "command fake", REQUEST_ID)
    assert isinstance(answer["seconds"], float)
    assert "problem" not in answer


def test_a_request_without_a_valid_answer_is_denied_and_says_why(tmp_path):
    run = run_program(APPROVE, approvals=approver(tmp_path, "bad-json"))
    assert run.stdout == ""
    assert run.result.error is not None
    diagnostic = run.result.error.diagnostic
    assert diagnostic.code == "R314"
    assert diagnostic.label == "no valid answer came for this request"
    assert diagnostic.help == ["denied because the approval command's answer is not valid JSON"]
    logged = entry(run, "human.approve")
    assert logged["decision"] == "denied"
    assert logged["answer"]["problem"] == "the approval command's answer is not valid JSON"
    assert set(logged["answer"]) == {"answer", "by", "id", "seconds", "problem"}


def test_a_person_who_says_no_is_still_a_person_who_denied(tmp_path):
    run = run_program(APPROVE, approvals=approver(tmp_path, "no"))
    assert run.result.error is not None
    assert run.result.error.diagnostic.label == "a person denied this request"
    assert run.result.error.diagnostic.help == []
    assert entry(run, "human.approve")["answer"]["answer"] == "no"


def test_the_command_answers_a_confirmation(tmp_path):
    yes = run_program(CONFIRM, approvals=approver(tmp_path, "yes"))
    no = run_program(CONFIRM, approvals=approver(tmp_path, "no"))
    assert (yes.stdout, no.stdout) == ("True\n", "False\n")
    assert entry(yes, "human.confirm")["answer"]["by"] == "command fake"


def test_every_handler_says_who_answered():
    denied = run_program(APPROVE, approvals=DenyAll())
    assert entry(denied, "human.approve")["answer"] == {"answer": "no", "by": "deny"}
    scripted = run_program(APPROVE, approvals=Scripted([True]))
    assert entry(scripted, "human.approve")["answer"] == {"answer": "yes", "by": "script"}


def test_without_a_terminal_the_reason_is_logged_and_shown():
    run = run_program(APPROVE, approvals=Interactive(io.StringIO("y\n"), io.StringIO()))
    assert entry(run, "human.approve")["answer"] == {
        "answer": "no",
        "by": "terminal",
        "problem": "there is no terminal to ask",
    }
    assert run.result.error is not None
    assert run.result.error.diagnostic.help == ["denied because there is no terminal to ask"]


@dataclass
class Answers:
    """A handler with ``answer``: whatever it is given to return."""

    value: object

    def decide(self, request: ApprovalRequest) -> bool:
        return True

    def answer(self, request: ApprovalRequest) -> object:
        return self.value


def test_always_without_a_list_to_remember_into_is_a_no():
    decision = ask(Answers(Decision("always", "phone")), request())
    assert (decision.answer, decision.by, decision.problem) == (
        "no",
        "phone",
        "the answer was always, which this request does not offer",
    )


def test_a_handler_that_returns_something_else_is_a_no():
    for value in (True, "yes", None, Decision("maybe", "phone")):
        decision = ask(Answers(value), request())
        assert (decision.answer, decision.problem) == (
            "no",
            "the approval handler gave no valid answer",
        )


def test_a_handler_with_only_decide_still_works():
    assert ask(Scripted([True]), request()) == Decision("yes", "script")
    assert ask(Scripted([]), request()) == Decision("no", "script")
