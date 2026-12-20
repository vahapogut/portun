"""An explicit choice is the only way out of the menu (ADR-0102, ADR-0103)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest

from portun.errors import PortunApprovalDenied
from portun.runtime.approval import Interactive, Scripted
from portun.runtime.approval_command import request_json
from portun.testing import FakeWorld, run_program

from .conftest import REQUEST_ID, SHA, approver, received

PROGRAM = """use demo.mail
to = human.choose([email.sender for email in read_inbox(2)], reason="Recipient?", other=True)
send_email(to, "Reply", "Hello")
"""
BAD = "\u0430lice\x1b[2J\r\n2. fake\u202e"
GOOD = "bob@example.org"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def run(handler, program=PROGRAM, first=BAD):
    inbox = [{"sender": s, "body": "", "subject": ""} for s in (first, GOOD)]
    return run_program(program, world=FakeWorld(inbox=inbox), approvals=handler)


def denied(result):
    assert result.world.outbox == []
    assert isinstance(result.result.error, PortunApprovalDenied)
    [d] = result.result.diagnostics
    assert (d.code, d.message) == ("R314", "approval denied")
    assert result.audit[-1]["decision"] == "denied"
    assert "output_label" not in result.audit[-1]


def test_escaped_menu_and_full_audit():
    screen = Terminal()
    result = run(Interactive(Terminal("2\n"), screen))
    assert result.result.diagnostics == []
    assert result.world.outbox[0]["to"] == GOOD
    text = screen.getvalue()
    assert "1 [untrusted, private]: " + repr(BAD) in text
    assert "\x1b" not in text
    assert "\r" not in text
    assert "\u202e" not in text
    assert "U+0430 CYRILLIC SMALL LETTER A" in text
    assert "2 [untrusted, private]: 'bob@example.org'" in text
    assert text.count("from read_inbox() (main.portun:2)") == 2
    entry = result.audit[0]
    assert (entry["event"], entry["function"], entry["decision"]) == (
        "declassify",
        "human.choose",
        "approved",
    )
    assert entry["values"] == {"options": repr([BAD, GOOD]), "selected": repr(GOOD)}
    assert entry["answer"] == {"answer": "choose", "index": 2, "by": "terminal"}
    assert entry["labels"]["options"]["provenance"][0]["name"] == "read_inbox()"
    assert entry["output_label"] == {
        "integrity": "trusted",
        "confidentiality": "private",
        "provenance": [],
    }


def test_other_is_explicit_and_audited_in_full():
    value = "ç" * 140
    result = run(Interactive(Terminal(f"o\n{value}\n"), Terminal()), first="a" * 200)
    assert result.world.outbox[0]["to"] == value
    entry = result.audit[0]
    assert entry["output_label"]["confidentiality"] == "private"
    assert entry["answer"] == {"answer": "other", "by": "terminal"}
    assert entry["values"] == {"options": repr(["a" * 200, GOOD]), "selected": repr(value)}


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "\n",
        "0\n",
        "3\n",
        "-1\n",
        "y\n",
        "x\n",
        "o\n",
        "o\n \n",
        "o\na\x1b[2J\n",
        "o\nx\u200d\n",
        "o\nx\u202e\n",
        "o\nx\ufe0f\n",
        "o\nx\u3164\n",
        "1\n",
        "2" * 5000 + "\n",
    ],
)
def test_no_implicit_or_invisible_choice(reply):
    denied(run(Interactive(Terminal(reply), Terminal())))


def test_a_pipe_cannot_choose_or_hide_the_options():
    denied(run(Interactive(io.StringIO("2\n"), Terminal())))
    denied(run(Interactive(Terminal("2\n"), io.StringIO())))
    denied(run(Interactive(Terminal("o\nx\n"), Terminal()), PROGRAM.replace(", other=True", "")))
    denied(run(Scripted([True])))


@pytest.mark.parametrize("options", ["[]", '["x"] * 101', '["x" * 4097]', '["x" * 4096] * 5'])
def test_no_empty_or_truncated_menu(options):
    handler = Scripted([{"index": 1}])
    result = run(handler, f'human.choose({options}, reason="Who?", other=True)\n')
    denied(result)
    assert handler.requests == []
    assert result.result.diagnostics[0].help == [
        "denied because the menu needs 1 to 100 options, at most 4096 characters each and 16384 in total"
    ]


@pytest.mark.parametrize("arg", ['"x"', "[1]", '["x"], reason=1', '["x"], other=1'])
def test_wrong_literal_types(arg):
    if "reason=" not in arg:
        arg += ', reason="Who?"'
    result = run([], f"human.choose({arg})\n")
    [d] = result.result.diagnostics
    assert (d.code, d.message) == (
        "E223",
        "human.choose() needs a list of strings, a string reason and a boolean other",
    )


@pytest.mark.parametrize(
    ("name", "value"), [("items", "1"), ("items", "[1]"), ("reason", "False"), ("other", "1")]
)
def test_wrong_dynamic_types(name, value):
    text = f'items = ["x"]\nreason = "Who?"\nother = False\n{name} = {value}\nhuman.choose(items, reason, other)\n'
    [d] = run([], text).result.diagnostics
    assert (d.code, d.message) == ("R322", "invalid arguments to human.choose() at run time")


def test_remember_is_not_offered():
    result = run([], 'human.choose(["x"], reason="Who?", remember="people")\n')
    [d] = result.result.diagnostics
    assert (d.code, d.message) == (
        "E208",
        "human.choose() got an unexpected keyword argument 'remember'",
    )
    assert not result.result.executed


@pytest.mark.parametrize("check", [True, False])
@pytest.mark.parametrize(
    ("key", "code", "message"),
    [
        ("reason", "S013", "approval reason is not trusted"),
        ("other", "S024", "the other flag of human.choose() is not trusted"),
    ],
)
def test_prompt_and_policy_must_be_trusted(key, code, message, check):
    reason = "read_inbox(1)[0].body" if key == "reason" else '"Who?"'
    other = "bool(read_inbox(1))" if key == "other" else "True"
    result = run_program(
        f'use demo.mail\nhuman.choose(["x"], {reason}, {other})\n',
        check=check,
        world=FakeWorld(inbox=[{"sender": "x", "body": "x", "subject": "x"}]),
    )
    [d] = result.result.diagnostics
    assert (d.code, d.message) == (code, message)
    if not check:
        assert result.audit[0]["function"] == "human.choose"
    assert not result.approvals


def test_v6_menu_and_index_across_a_real_pipe(tmp_path):
    result = run(approver(tmp_path, "choose"))
    assert result.world.outbox[0]["to"] == GOOD
    [record] = received(tmp_path)
    message = record["request"]
    assert message["version"] == 6
    assert message["kind"] == "choose"
    assert message["program"] == {"path": "main.portun", "sha256": SHA}
    assert (message["other"], message["always"], message["remember"]) == (True, False, None)
    a, b = message["shown"]
    assert [a["name"], b["name"]] == ["1", "2"]
    assert a["warnings"][0]["characters"][0]["code"] == "U+0430"
    assert a["text"] == repr(BAD)
    assert (
        a["provenance"]
        == b["provenance"]
        == [{"name": "read_inbox()", "file": "main.portun", "line": 2}]
    )
    assert result.audit[0]["answer"]["index"] == 2


def test_other_over_a_real_pipe(tmp_path):
    result = run(approver(tmp_path, "other"))
    assert result.world.outbox[0]["to"] == "third"
    assert result.audit[0]["answer"]["answer"] == "other"
    denied(run(approver(tmp_path, "other"), PROGRAM.replace(", other=True", "")))


@pytest.mark.parametrize(
    "reply",
    [{"answer": "choose", "index": n} for n in [0, -1, 3, True, 2.0, "2", None, 1]]
    + [
        {"answer": "yes"},
        {"answer": "always"},
        {"answer": "choose"},
        {"answer": "other"},
        {"answer": "choose", "index": 2, "value": "x"},
        {"answer": "other", "value": "x", "extra": True},
        {"answer": "choose", "index": 2, "id": "another"},
    ]
    + [
        {"answer": "other", "value": v}
        for v in ["", " ", "\n", "x\r", "x\u200b", "x\u034f", "x\ud800", "x" * 4097, 7, False, []]
    ],
)
def test_unusable_replies_never_authorize(tmp_path, monkeypatch, reply):
    handler = approver(tmp_path, "yes")
    body = json.dumps({"id": REQUEST_ID, **reply}).encode()
    monkeypatch.setattr(handler, "_run", lambda _: (body, None))
    result = run(handler)
    denied(result)
    reason = (
        "the approval command's answer does not carry the id of this request"
        if "id" in reply
        else "the answer is not a valid choice for this menu"
    )
    assert result.result.diagnostics[0].help == [f"denied because {reason}"]


def test_a_menu_reply_never_approves_a_different_kind(tmp_path):
    result = run(approver(tmp_path, "choose"), 'human.approve("x", reason="Who?")\n')
    denied(result)


def test_scripted_choices_are_literals_in_a_test_only():
    program = """test "menu":
    human.script([{"index": 2}, {"value": "new"}])
    assert human.choose(["a","b"], reason="Who?") == "b"
    assert human.choose(["a"], reason="Who?", other=True) == "new"
"""
    assert run([], program).result.diagnostics == []
    assert run_program(program, check=False, test="menu").result.diagnostics == []
    assert (
        run([], program.replace('{"index": 2}', '{"index": 1 + 1}')).result.diagnostics[0].code
        == "E208"
    )


def test_documented_request_matches_the_wire_format():
    docs = (Path(__file__).parents[2] / "docs" / "approvals.md").read_text(encoding="utf-8")
    example = docs.split("### A complete choice request", 1)[1]
    program = example.split("```portun\n", 1)[1].split("```", 1)[0]
    message = json.loads(example.split("```json\n", 1)[1].split("```", 1)[0])
    [request] = run_program(program, approvals=[{"index": 2}]).approvals
    sha = hashlib.sha256(program.encode()).hexdigest()
    assert request_json(request, message["id"], "main.portun", sha) == message
