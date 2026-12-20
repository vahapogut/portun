"""The approval command (ADR-0089): one process per request, one JSON object in and one out.

Every answer that is not a valid ``yes`` or ``always`` for this very request is a ``no``: a
wrong id, output that is not JSON, an unknown answer, a time-out, a crash, a non-zero exit
code or more than 64 KiB of output. Nothing the command writes is repeated in a reason.
"""

from __future__ import annotations

import gc
import os
import re
import signal
import sys
import threading
import time

import pytest

from portun.runtime.approval import Decision
from portun.runtime.approval_command import MAX_ANSWER, CommandApprover
from portun.runtime.commands import BASE_ENVIRONMENT

from .conftest import FAKE, REQUEST_ID, SHA, UNLISTED, approver, received, request


def test_the_command_reads_the_request_as_one_line_of_json(tmp_path):
    decision = approver(tmp_path, "yes").answer(request())
    assert decision.answer == "yes"
    [record] = received(tmp_path)
    assert record["request"] == {
        "version": 6,
        "publish": False,
        "id": REQUEST_ID,
        "kind": "approve",
        "function": "human.approve",
        "location": "main.portun:7",
        "prompt": "Pay this account?",
        "program": {"path": "main.portun", "sha256": SHA},
        "shown": [
            {
                "name": "value",
                "text": "'DE89 3704'",
                "label": {"integrity": "untrusted", "confidentiality": "private"},
                "provenance": [{"name": "read_inbox()", "file": "main.portun", "line": 3}],
                "warnings": [],
            }
        ],
        "always": False,
        "remember": None,
        "plan": None,
    }
    raw = record["raw"]
    assert raw.endswith("\n")
    assert raw.count("\n") == 1
    assert raw.isascii()


def test_text_outside_ascii_is_sent_escaped(tmp_path):
    """Control and look-alike characters reach the command as JSON escapes, never raw."""
    approver(tmp_path, "yes").answer(request(text="'\u0430lice\x1b[2J\u202e'"))
    [record] = received(tmp_path)
    assert "\\u0430lice\\u001b[2J\\u202e" in record["raw"]
    assert record["request"]["shown"][0]["text"] == "'\u0430lice\x1b[2J\u202e'"


def test_always_is_offered_only_when_the_call_names_a_list(tmp_path):
    approver(tmp_path, "yes").answer(request(remember="payees"))
    [record] = received(tmp_path)
    assert (record["request"]["always"], record["request"]["remember"]) == (True, "payees")


@pytest.mark.parametrize(
    ("mode", "remember", "answer"),
    [
        ("yes", None, "yes"),
        ("no", None, "no"),
        ("always", "payees", "always"),
        ("pretty", None, "yes"),
    ],
)
def test_the_answer_of_the_command(tmp_path, mode, remember, answer):
    decision = approver(tmp_path, mode).answer(request(remember=remember))
    assert (decision.answer, decision.problem) == (answer, None)
    assert decision.approved is (answer != "no")
    assert (decision.by, decision.request_id) == ("command fake", REQUEST_ID)
    assert decision.seconds is not None
    assert decision.seconds >= 0


NOT_JSON = "the approval command's answer is not valid JSON"
WRONG_ID = "the approval command's answer does not carry the id of this request"
UNKNOWN = "the approval command's answer is not yes, no or always"
TOO_LONG = "the approval command wrote more than 64 KiB"


@pytest.mark.parametrize(
    ("mode", "problem"),
    [
        ("bad-json", NOT_JSON),
        ("two-answers", NOT_JSON),
        ("wrong-id", WRONG_ID),
        ("no-id", WRONG_ID),
        ("not-object", "the approval command's answer is not a JSON object"),
        ("extra-key", "the approval command's answer has a key other than id and answer"),
        ("duplicate-key", "the approval command's answer has a key twice"),
        ("unknown-answer", UNKNOWN),
        ("answer-not-text", UNKNOWN),
        ("empty", "the approval command wrote no answer"),
        ("not-utf8", "the approval command's answer is not UTF-8 text"),
        ("exit-3", "the approval command exited with code 3"),
        ("crash", "the approval command exited with code 1"),
        ("huge", TOO_LONG),
        ("endless", TOO_LONG),
    ],
)
def test_an_answer_that_cannot_be_used_is_a_no(tmp_path, mode, problem):
    decision = approver(tmp_path, mode).answer(request(remember="payees"))
    assert (decision.answer, decision.problem) == ("no", problem)
    assert decision.approved is False
    assert (decision.by, decision.request_id) == ("command fake", REQUEST_ID)


def test_always_is_a_no_when_the_request_does_not_offer_it(tmp_path):
    decision = approver(tmp_path, "always").answer(request())
    assert (decision.answer, decision.problem) == (
        "no",
        "the approval command answered always, which this request does not offer",
    )


def test_a_command_stopped_by_a_signal_is_a_no(tmp_path):
    decision = approver(tmp_path, "killed").answer(request())
    assert decision.answer == "no"
    if sys.platform == "win32":
        assert decision.problem == "the approval command exited with code 15"
    else:
        assert decision.problem == "the approval command was stopped by signal 15"


def test_a_command_that_does_not_answer_in_time_is_stopped(tmp_path):
    start = time.monotonic()
    decision = approver(tmp_path, "sleep", timeout=0.5).answer(request())
    assert (decision.answer, decision.problem) == (
        "no",
        "the approval command did not answer within 0.5 seconds",
    )
    assert time.monotonic() - start < 15


def test_output_that_keeps_trickling_in_does_not_extend_the_time_limit(tmp_path):
    start = time.monotonic()
    decision = approver(tmp_path, "trickle", timeout=1).answer(request())
    assert (decision.answer, decision.problem) == (
        "no",
        "the approval command did not answer within 1 second",
    )
    assert time.monotonic() - start < 15


def test_a_slow_answer_within_the_time_limit_counts(tmp_path):
    assert approver(tmp_path, "slow-answer").answer(request()).answer == "yes"


def test_a_child_that_keeps_the_output_open_does_not_hold_up_the_answer(tmp_path):
    start = time.monotonic()
    decision = approver(tmp_path, "grandchild").answer(request())
    assert (decision.answer, decision.problem) == ("yes", None)
    assert time.monotonic() - start < 30


@pytest.mark.skipif(sys.platform == "win32", reason="a job object holds every child")
def test_output_held_open_by_a_child_out_of_reach_is_a_no(tmp_path):
    start = time.monotonic()
    try:
        decision = approver(tmp_path, "escaped-grandchild").answer(request())
    finally:
        os.kill(int((tmp_path / "escaped.pid").read_text(encoding="utf-8")), signal.SIGKILL)
    assert (decision.answer, decision.problem) == (
        "no",
        "the approval command left its output open",
    )
    assert time.monotonic() - start < 20


@pytest.mark.skipif(sys.platform == "win32", reason="a job object holds every child")
def test_a_pipe_held_open_by_a_child_out_of_reach_is_closed_once_it_lets_go(tmp_path):
    """The reader keeps the pipe until the child that escaped lets go, then closes it: a pipe
    left to the garbage collector would surface later as a warning in another test."""
    before = set(threading.enumerate())
    approver(tmp_path, "escaped-grandchild").answer(request())
    readers = [t for t in threading.enumerate() if t not in before]
    os.kill(int((tmp_path / "escaped.pid").read_text(encoding="utf-8")), signal.SIGKILL)
    for reader in readers:
        reader.join(10)
    assert not any(reader.is_alive() for reader in readers)
    gc.collect()


def test_what_the_command_writes_to_stderr_is_never_shown(tmp_path, capfd):
    decision = approver(tmp_path, "stderr-flood").answer(request())
    assert decision.answer == "yes"
    captured = capfd.readouterr()
    assert "yyyy" not in captured.err
    assert "yyyy" not in captured.out


def test_a_large_request_is_written_while_the_command_reads_it(tmp_path):
    big = "'" + "z" * (4 * 1024 * 1024) + "'"
    assert approver(tmp_path, "yes").answer(request(text=big)).answer == "yes"


def test_the_answer_may_be_64_kib_but_no_more():
    assert MAX_ANSWER == 64 * 1024


def test_a_command_that_cannot_be_started_is_a_no(tmp_path):
    missing = str(tmp_path / "no-such-approver")
    command = CommandApprover(
        "missing",
        [missing],
        {},
        folder=tmp_path,
        program="main.portun",
        program_sha256=SHA,
        timeout=5,
    )
    decision = command.answer(request())
    assert decision.answer == "no"
    assert decision.problem is not None
    assert decision.problem.startswith("the approval command could not be started: ")
    assert missing not in decision.problem


def test_the_command_gets_a_clean_environment_and_the_project_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(UNLISTED, "not for the approver")
    approver(tmp_path, "yes").answer(request())
    [record] = received(tmp_path)
    assert UNLISTED not in record["env"]
    assert "FAKE_APPROVER_LOG" in record["env"]
    # The Python that runs the fake adds LC_CTYPE (PEP 538) or, behind the Windows venv
    # launcher, __PYVENV_LAUNCHER__ to its own environment.
    allowed = {*BASE_ENVIRONMENT, "FAKE_APPROVER_LOG", "__PYVENV_LAUNCHER__", "LC_CTYPE"}
    assert set(record["env"]) <= allowed
    assert os.path.samefile(record["cwd"], tmp_path)


def test_every_request_starts_the_command_again_with_a_new_random_id(tmp_path):
    command = CommandApprover(
        "fake",
        [sys.executable, str(FAKE), "yes"],
        approver(tmp_path, "yes").env,
        folder=tmp_path,
        program="main.portun",
        program_sha256=SHA,
        timeout=20,
    )
    first, second = command.answer(request()), command.answer(request())
    assert (first.answer, second.answer) == ("yes", "yes")
    assert first.request_id is not None
    assert second.request_id is not None
    assert re.fullmatch(r"[0-9a-f]{32}", first.request_id)
    assert first.request_id != second.request_id
    assert [r["request"]["id"] for r in received(tmp_path)] == [first.request_id, second.request_id]


def test_decide_is_the_answer_as_a_bool(tmp_path):
    assert approver(tmp_path, "yes").decide(request()) is True
    assert approver(tmp_path, "bad-json").decide(request()) is False


def test_what_the_audit_log_gets_from_a_decision():
    assert Decision("yes", "command fake", REQUEST_ID, 1.23456).audit() == {
        "answer": "yes",
        "by": "command fake",
        "id": REQUEST_ID,
        "seconds": 1.235,
    }
    refused = Decision("no", "command fake", REQUEST_ID, 300.0, problem=NOT_JSON)
    assert refused.audit() == {
        "answer": "no",
        "by": "command fake",
        "id": REQUEST_ID,
        "seconds": 300.0,
        "problem": NOT_JSON,
    }
    assert Decision("no", "deny").audit() == {"answer": "no", "by": "deny"}
