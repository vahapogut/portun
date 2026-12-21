"""Declassifiers at run time (§6.4, I5), approvals for dangerous sinks, the approval handlers,
and escaping of untrusted text on the terminal (§6.5)."""

from __future__ import annotations

import io

import pytest

from portun.labels import UNTRUSTED, Label
from portun.runtime.approval import ApprovalRequest, DenyAll, Interactive, Scripted, Shown
from portun.runtime.terminal import escape
from portun.testing import FakeWorld, run_program

HEADER = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @source(trusted, private)
    def my_contacts() -> list[str]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

extern python "portun.std.shell":
    @source(untrusted, private)
    @sink(dangerous)
    def run(cmd: str) -> str

extern python "portun_demo.issues":
    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

extern python "pager":
    @sink(external, require_approval=True)
    def notify(to: dest[str], text: str) -> None

"""


def world(sender: str = "Bob@Example.com", body: str = "Hi") -> FakeWorld:
    return FakeWorld(
        inbox=[{"sender": sender, "subject": "Invoice", "body": body}],
        contacts=["alice@example.com", "bob@example.com"],
    )


def run(body: str, *, approvals=(), fake: FakeWorld | None = None, check: bool = True):
    fake = fake if fake is not None else world()
    return run_program(HEADER + body, check=check, world=fake, approvals=approvals), fake


# ---------------------------------------------------------------------- human.approve


def test_explicit_publication_makes_an_approved_value_trusted_and_public():
    body = (
        "email = read_inbox(1)[0]\n"
        'to = human.approve(email.sender, reason="Reply and publish this address?", publish=True)\n'
        'send_email(to, "Re", "Thanks")\n'
        "post_comment(1, to)\n"
    )
    result, fake = run(body, approvals=[True])
    assert result.result.diagnostics == []
    assert fake.outbox == [{"to": "Bob@Example.com", "subject": "Re", "body": "Thanks"}]
    [request] = result.approvals
    assert (request.kind, request.prompt) == ("approve", "Reply and publish this address?")
    [shown] = request.shown
    assert shown.name == "value"
    assert shown.text == "'Bob@Example.com'"
    assert shown.label.untrusted
    assert shown.label.private


def test_a_denied_approval_stops_the_program():
    body = (
        "email = read_inbox(1)[0]\n"
        'to = human.approve(email.sender, reason="Reply to this sender?")\n'
        'print("not reached")\n'
    )
    result, _ = run(body, approvals=[False])
    [diag] = result.result.diagnostics
    assert (diag.code, diag.message) == ("R314", "approval denied")
    assert diag.label == "a person denied this request"
    assert result.stdout == ""
    assert not result.security_error


def test_without_answers_approval_is_denied():
    body = 'email = read_inbox(1)[0]\nto = human.approve(email.sender, reason="Reply?")\n'
    result, _ = run(body, approvals=[])
    assert result.result.diagnostics[0].code == "R314"


# ---------------------------------------------------------------------- human.confirm


@pytest.mark.parametrize(("answer", "expected"), [(True, "sent\n"), (False, "skipped\n")])
def test_a_confirmation_is_a_trusted_answer(answer, expected):
    body = (
        "email = read_inbox(1)[0]\n"
        'if human.confirm("Send the weekly report?", show=email.subject):\n'
        '    send_email("alice@example.com", "Report", "attached")\n'
        '    print("sent")\n'
        "else:\n"
        '    print("skipped")\n'
    )
    result, fake = run(body, approvals=[answer])
    assert result.result.diagnostics == []
    assert result.stdout == expected
    assert len(fake.outbox) == (1 if answer else 0)
    [request] = result.approvals
    assert request.kind == "confirm"
    assert request.shown[0].label.untrusted


# ---------------------------------------------------------------------- allowlist.match


@pytest.mark.parametrize(
    ("sender", "ignore_case", "expected"),
    [
        ("bob@example.com", "False", "bob@example.com"),
        ("Bob@Example.com", "True", "bob@example.com"),
        ("Bob@Example.com", "False", "None"),
        ("mallory@evil.com", "True", "None"),
    ],
)
def test_allowlist_match_returns_one_of_the_options(sender, ignore_case, expected):
    body = (
        "contacts = my_contacts()\n"
        "email = read_inbox(1)[0]\n"
        f"to = allowlist.match(email.sender, contacts, ignore_case={ignore_case})\n"
        "print(to)\n"
        "if to is not None:\n"
        '    send_email(to, "Re", "ok")\n'
    )
    result, fake = run(body, fake=world(sender))
    assert result.result.diagnostics == []
    assert result.stdout == expected + "\n"
    assert [m["to"] for m in fake.outbox] == ([] if expected == "None" else [expected])


def test_matching_a_private_value_keeps_it_private():
    body = (
        'options = ["bob@example.com"]\n'
        "match = allowlist.match(read_inbox(1)[0].sender, options, ignore_case=True)\n"
        "post_comment(1, match)\n"
    )
    result, fake = run(body, check=False)
    assert result.result.diagnostics[0].code == "S002"
    assert fake.comments == []


# ---------------------------------------------------------------------- sinks that need approval


def test_a_dangerous_sink_asks_first_and_runs_when_approved():
    result, fake = run('run("ls -l")\n', approvals=[True])
    assert result.result.diagnostics == []
    assert fake.commands == ["ls -l"]
    [request] = result.approvals
    assert request.kind == "sink"
    assert request.prompt == "allow this call to run?"
    assert [(s.name, s.text) for s in request.shown] == [("cmd", "'ls -l'")]


def test_a_dangerous_sink_does_not_run_when_denied():
    result, fake = run('run("rm -rf build")\nprint("after")\n', approvals=[False])
    assert result.result.diagnostics[0].code == "R314"
    assert fake.commands == []
    assert result.stdout == ""


def test_require_approval_asks_before_an_external_sink():
    result, fake = run('notify("alice@example.com", "done")\n', approvals=[False])
    assert result.result.diagnostics[0].code == "R314"
    assert fake.notifications == []


# ---------------------------------------------------------------------- approval handlers


def _request() -> ApprovalRequest:
    hostile = "evil\x1b[2J\rApproved by admin‮"
    return ApprovalRequest(
        kind="approve",
        prompt="Send to this address?",
        location="main.portun:4",
        shown=(Shown("value", repr(hostile), Label(UNTRUSTED.integrity)),),
    )


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_deny_all_denies():
    assert DenyAll().decide(_request()) is False


def test_scripted_answers_in_order_then_denies():
    scripted = Scripted([True, False])
    assert [scripted.decide(_request()) for _ in range(3)] == [True, False, False]
    assert len(scripted.requests) == 3


def test_interactive_denies_without_a_terminal():
    out = io.StringIO()
    assert Interactive(io.StringIO("y\n"), out).decide(_request()) is False
    assert "no terminal" in out.getvalue()


@pytest.mark.parametrize(
    ("typed", "expected"), [("y\n", True), ("yes\n", True), ("\n", False), ("", False)]
)
def test_interactive_reads_the_answer(typed, expected):
    out = io.StringIO()
    assert Interactive(_Terminal(typed), out).decide(_request()) is expected


def test_interactive_escapes_and_marks_untrusted_text():
    out = io.StringIO()
    Interactive(_Terminal("n\n"), out).decide(_request())
    text = out.getvalue()
    assert "\x1b" not in text
    assert "\r" not in text
    assert "‮" not in text
    assert "\\x1b[2J\\rApproved by admin\\u202e" in text
    assert "[untrusted, public]" in text
    assert "Send to this address?" in text
    assert "main.portun:4" in text


# ------------------------------------------------- look-alike characters (ADR-0069)


def _ask(*values: str) -> str:
    """What a person sees when asked about ``values``."""
    request = ApprovalRequest(
        kind="approve",
        prompt="Send to this address?",
        location="main.portun:4",
        shown=tuple(
            Shown(f"v{n}", repr(value), Label(UNTRUSTED.integrity))
            for n, value in enumerate(values)
        ),
    )
    out = io.StringIO()
    Interactive(_Terminal("n\n"), out).decide(request)
    return out.getvalue()


def test_interactive_warns_about_a_cyrillic_letter_that_looks_latin():
    text = _ask("\u0430lice@example.com")
    assert text == (
        "\n"
        "approval needed at main.portun:4\n"
        "  Send to this address?\n"
        "  v0 [untrusted, public]: '\u0430lice@example.com'\n"
        "    warning: characters outside ASCII, which can look like other letters:\n"
        "      U+0430 CYRILLIC SMALL LETTER A\n"
        "    in ASCII: '\\u0430lice@example.com'\n"
        "allow? [y/N] "
    )


def test_interactive_does_not_warn_about_ascii_text():
    text = _ask("alice@example.com")
    assert text == (
        "\n"
        "approval needed at main.portun:4\n"
        "  Send to this address?\n"
        "  v0 [untrusted, public]: 'alice@example.com'\n"
        "allow? [y/N] "
    )


def test_interactive_names_a_turkish_letter_as_latin():
    text = _ask("ay\u015fe@example.com")
    assert "  v0 [untrusted, public]: 'ay\u015fe@example.com'\n" in text
    assert "      U+015F LATIN SMALL LETTER S WITH CEDILLA\n" in text
    assert "    in ASCII: 'ay\\u015fe@example.com'\n" in text


def test_interactive_lists_each_character_once_in_the_order_it_appears():
    text = _ask("\u00e7a\u011f\u0131 \u00e7\u0131\u011f")
    listed = [line.strip() for line in text.splitlines() if line.startswith("      U+")]
    assert listed == [
        "U+00E7 LATIN SMALL LETTER C WITH CEDILLA",
        "U+011F LATIN SMALL LETTER G WITH BREVE",
        "U+0131 LATIN SMALL LETTER DOTLESS I",
    ]
    assert "    in ASCII: '\\xe7a\\u011f\\u0131 \\xe7\\u0131\\u011f'\n" in text


def test_interactive_warns_only_under_the_value_that_needs_it():
    text = _ask("alice@example.com", "p\u0430ypal.com", "Thanks")
    lines = text.splitlines()
    assert lines[3:8] == [
        "  v0 [untrusted, public]: 'alice@example.com'",
        "  v1 [untrusted, public]: 'p\u0430ypal.com'",
        "    warning: characters outside ASCII, which can look like other letters:",
        "      U+0430 CYRILLIC SMALL LETTER A",
        "    in ASCII: 'p\\u0430ypal.com'",
    ]
    assert lines[8] == "  v2 [untrusted, public]: 'Thanks'"
    assert text.count("warning:") == 1


def test_interactive_shows_only_the_code_point_of_a_character_without_a_name():
    # A private-use character has no Unicode name; it is not printable either, so the value
    # itself shows it escaped.
    request = ApprovalRequest(
        kind="approve",
        prompt="Send?",
        location="main.portun:4",
        shown=(Shown("value", "a\ue000b \U0001f600", Label(UNTRUSTED.integrity)),),
    )
    out = io.StringIO()
    Interactive(_Terminal("n\n"), out).decide(request)
    lines = out.getvalue().splitlines()
    assert lines[3:8] == [
        "  value [untrusted, public]: a\\ue000b \U0001f600",
        "    warning: characters outside ASCII, which can look like other letters:",
        "      U+E000",
        "      U+1F600 GRINNING FACE",
        "    in ASCII: a\\ue000b \\U0001f600",
    ]


def test_the_warning_comes_before_where_the_value_is_from():
    out = io.StringIO()
    handler = Interactive(_Terminal("n\n"), out)
    body = (
        "email = read_inbox(1)[0]\n"
        'to = human.approve(email.sender, reason="Reply to this sender?")\n'
        'send_email(to, "Re", "Thanks")\n'
    )
    result, fake = run(body, approvals=handler, fake=world(sender="\u0430lice@example.com"))
    assert result.result.error.diagnostic.code == "R314"
    assert fake.outbox == []
    lines = out.getvalue().splitlines()
    start = lines.index("  value [untrusted, private]: '\u0430lice@example.com'")
    assert lines[start + 1 : start + 4] == [
        "    warning: characters outside ASCII, which can look like other letters:",
        "      U+0430 CYRILLIC SMALL LETTER A",
        "    in ASCII: '\\u0430lice@example.com'",
    ]
    assert lines[start + 4].startswith("    from read_inbox() (")


def test_a_sink_that_asks_for_approval_warns_about_its_arguments_too():
    out = io.StringIO()
    handler = Interactive(_Terminal("n\n"), out)
    body = 'notify("alice@example.com", read_inbox(1)[0].body)\n'
    _, fake = run(body, approvals=handler, fake=world(body="Pay \u0440aypal"))
    assert fake.notifications == []
    text = out.getvalue()
    assert "approval needed before calling a sink by notify" in text
    assert "      U+0440 CYRILLIC SMALL LETTER ER\n" in text
    assert "    in ASCII: 'Pay \\u0440aypal'\n" in text
    assert text.count("warning:") == 1


# ---------------------------------------------------------------------- print


def test_print_keeps_text_outside_ascii_as_it_is():
    fake = world(body="Merhaba Ay\u015fe, \u0430lice")
    result, _ = run("print(read_inbox(1)[0].body)\n", fake=fake)
    assert result.stdout == "Merhaba Ay\u015fe, \u0430lice\n"


def test_escape_leaves_printable_text_outside_ascii_alone():
    assert escape("Ay\u015fe \u0430lice \U0001f600") == "Ay\u015fe \u0430lice \U0001f600"
    assert escape("a\x1bb\u202ec\n") == "a\\x1bb\\u202ec\n"
    assert escape("a\nb", keep="") == "a\\nb"


def test_print_escapes_control_characters_in_untrusted_values():
    fake = world(body="red\x1b[31m alert\r\nnext\tline‮")
    result, _ = run("print(read_inbox(1)[0].body)\n", fake=fake)
    assert result.stdout == "red\\x1b[31m alert\\r\nnext\tline\\u202e\n"


def test_print_keeps_trusted_text_as_written():
    result, _ = run('print("\\x1b[1mbold\\x1b[0m")\n')
    assert result.stdout == "\x1b[1mbold\x1b[0m\n"


def test_untrusted_assert_messages_are_escaped():
    fake = world(body="\x1b[2Jgone")
    result, _ = run('email = read_inbox(1)[0]\nassert email.body == "", email.body\n', fake=fake)
    [diag] = result.result.diagnostics
    assert diag.message == "assertion failed: \\x1b[2Jgone"
