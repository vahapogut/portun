import pytest

from portun.runtime.approval import Interactive
from portun.testing import FakeWorld, run_program

from .conftest import approver, received
from .test_choose import Terminal

PROGRAM = 'human.approve(vars.project_dir(), "Publish?", publish=flag)\n'


@pytest.mark.parametrize("flag", [True, False])
def test_policy(flag, tmp_path):
    program = f"flag = {flag}\n" + PROGRAM
    screen = Terminal()
    result = run_program(program, approvals=Interactive(Terminal("y\n"), screen))
    assert result.result.diagnostics == []
    assert ("This makes the value public" in screen.getvalue()) == flag
    [event] = result.audit
    assert event.get("made_public", False) is flag
    assert event["output_label"]["confidentiality"] == ("public" if flag else "private")
    run_program(program, approvals=approver(tmp_path, "yes"))
    [record] = received(tmp_path)
    assert record["request"]["publish"] is flag


@pytest.mark.parametrize(
    ("program", "code", "message", "check"),
    [
        (
            PROGRAM.replace("=flag", "=1"),
            "E224",
            "human.approve() needs a boolean publish flag",
            True,
        ),
        (
            "flag = 1\n" + PROGRAM,
            "R323",
            "invalid publish flag for human.approve() at run time",
            False,
        ),
        *(
            (
                "use demo.mail\nflag = bool(read_inbox(1))\n" + PROGRAM,
                "S025",
                "publication requires a trusted flag and trusted control",
                check,
            )
            for check in [True, False]
        ),
    ],
)
def test_invalid(program, code, message, check):
    result = run_program(program, check=check, world=FakeWorld())
    [d] = result.result.diagnostics
    assert (d.code, d.message) == (code, message)
    assert not result.approvals


def test_denial_does_not_publish():
    result = run_program("flag = True\n" + PROGRAM, approvals=[False])
    assert result.result.diagnostics[0].code == "R314"
    assert "made_public" not in result.audit[0]


@pytest.mark.parametrize("check", [True, False])
def test_assert_cannot_enable_publication(check):
    program = 'use demo.mail\nassert bool(read_inbox(1))\nhuman.approve("draft", "Publish?", publish=True)\n'
    run = run_program(
        program, check=check, world=FakeWorld(inbox=[{"sender": "x", "body": "x", "subject": "x"}])
    )
    [diag] = run.result.diagnostics
    assert (diag.code, diag.message) == (
        "S025",
        "publication requires a trusted flag and trusted control",
    )
    assert not run.approvals


def test_confirmation_returns_only_the_personal_answer():
    run = run_program('human.confirm("Continue?", show=vars.project_dir())\n', approvals=[True])
    assert run.audit[0]["output_label"]["confidentiality"] == "public"
