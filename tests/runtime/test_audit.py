"""The audit log (SPEC §10.3, invariant I5): the schema of every event, value previews,
LLM content, and failing closed when the log cannot be written."""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from portun.driver import run_source
from portun.runtime.approval import Scripted
from portun.runtime.audit import DECISIONS, EVENTS, PREVIEW_LENGTH, AuditLog
from portun.runtime.context import Services
from portun.source import Source
from portun.testing import FakeWorld, ScriptedLLM, run_program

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

"""
LINE = HEADER.count("\n")  # the body starts on line LINE + 1

TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
REQUIRED = {"time", "event", "decision", "function", "location", "labels"}
OPTIONAL = {"values", "code", "reason", "output_label", "model", "matched", "provider", "attempts"}
OPTIONAL |= {"duration_ms", "input_tokens", "output_tokens"}
OPTIONAL |= {"answer", "remembered_into"}
ANSWER_KEYS = {"answer", "by", "id", "seconds", "problem"}
"""Who answered an approval, and how (ADR-0089)."""


def clock() -> datetime:
    return datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=UTC)


def world(body: str = "Please pay") -> FakeWorld:
    return FakeWorld(
        inbox=[{"sender": "Bob@Example.com", "subject": "Invoice", "body": body}],
        contacts=["alice@example.com", "bob@example.com"],
    )


def run_logged(body: str, log: AuditLog, *, approvals=(), llm=None, fake=None):
    fake = fake if fake is not None else world()
    services = Services(
        externs=fake,
        llm=llm if llm is not None else ScriptedLLM([]),
        approvals=Scripted(approvals),
        audit=log,
    )
    out = io.StringIO()
    result = run_source(Source(HEADER + body, path="main.portun"), stdout=out, services=services)
    log.close()
    return result, fake


def entries(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def check_label(label: dict) -> None:
    # ``choice`` is written only for a value that depends on an allow list pick (ADR-0067).
    assert set(label) - {"choice"} == {"integrity", "confidentiality", "provenance"}
    assert label.get("choice", "picked") in ("picked", "derived", "assembled")
    assert label["integrity"] in ("trusted", "untrusted")
    assert label["confidentiality"] in ("public", "private")
    for ref in label["provenance"]:
        assert set(ref) == {"name", "file", "line"}
        assert isinstance(ref["name"], str)
        assert isinstance(ref["file"], str)
        assert isinstance(ref["line"], int)


def check_entry(entry: dict) -> None:
    assert REQUIRED <= set(entry) <= REQUIRED | OPTIONAL, set(entry)
    assert TIME.match(entry["time"])
    assert entry["event"] in EVENTS
    assert entry["decision"] in DECISIONS
    assert isinstance(entry["function"], str)
    location = entry["location"]
    assert set(location) == {"file", "line", "col"}
    assert location["line"] >= 1
    assert location["col"] >= 1
    for label in entry["labels"].values():
        check_label(label)
    if "output_label" in entry:
        check_label(entry["output_label"])
    for text in entry.get("values", {}).values():
        assert isinstance(text, str)
    if "answer" in entry:
        answer = entry["answer"]
        assert {"answer", "by"} <= set(answer) <= ANSWER_KEYS
        assert answer["answer"] in ("yes", "no", "always")
        assert (answer["answer"] != "no") is (entry["decision"] == "approved")
    if "remembered_into" in entry:
        assert entry["function"] == "human.approve"
        assert isinstance(entry["remembered_into"], str)


PROGRAM = """\
contacts = my_contacts()
email = read_inbox(1)[0]
to = allowlist.match(email.sender, contacts, ignore_case=True)
if to is not None:
    send_email(to, "Re: " + email.subject, email.body)
subject = human.approve(email.subject, reason="Use this subject?")
if human.confirm("Run the backup?", show=email.body):
    run("backup.sh")
summary = llm.ask("Write a subject line")
"""


def test_every_event_follows_the_schema(tmp_path):
    path = tmp_path / "audit.jsonl"
    llm = ScriptedLLM(["Weekly digest"])
    result, fake = run_logged(
        PROGRAM, AuditLog(path, clock=clock), approvals=[True, True, True], llm=llm
    )
    assert result.diagnostics == []
    assert fake.commands == ["backup.sh"]
    log = entries(path)
    for entry in log:
        check_entry(entry)
    assert [(e["event"], e["function"], e["decision"]) for e in log] == [
        ("declassify", "allowlist.match", "allowed"),
        ("sink", "send_email", "allowed"),
        ("declassify", "human.approve", "approved"),
        ("declassify", "human.confirm", "approved"),
        ("approval", "run", "approved"),
        ("sink", "run", "allowed"),
        ("llm", "llm.ask", "allowed"),
    ]
    assert all(e["time"] == "2026-01-02T03:04:05.678Z" for e in log)


def test_entries_record_labels_with_provenance(tmp_path):
    path = tmp_path / "audit.jsonl"
    run_logged(PROGRAM, AuditLog(path), approvals=[True, True, True], llm=ScriptedLLM(["Hi"]))
    match, send, approve, confirm, _, _, llm = entries(path)
    assert match["matched"] is True
    assert match["output_label"] == {
        "integrity": "trusted",
        "confidentiality": "private",
        "provenance": [
            {"name": "my_contacts()", "file": "main.portun", "line": LINE + 1},
            {"name": "read_inbox()", "file": "main.portun", "line": LINE + 2},
        ],
        "choice": "picked",
    }
    assert "choice" not in llm["output_label"]
    assert send["location"] == {"file": "main.portun", "line": LINE + 5, "col": 5}
    assert send["labels"]["to"]["integrity"] == "trusted"
    assert send["labels"]["body"]["integrity"] == "untrusted"
    assert send["labels"]["body"]["provenance"] == [
        {"name": "read_inbox()", "file": "main.portun", "line": LINE + 2}
    ]
    assert send["values"] == {
        "to": "'bob@example.com'",
        "subject": "'Re: Invoice'",
        "body": "'Please pay'",
    }
    assert approve["reason"] == "Use this subject?"
    assert approve["labels"]["value"]["integrity"] == "untrusted"
    assert approve["output_label"]["integrity"] == "trusted"
    assert approve["output_label"]["confidentiality"] == "public"
    assert confirm["labels"]["show"]["integrity"] == "untrusted"
    assert llm["model"] is None
    assert llm["output_label"]["integrity"] == "trusted"
    assert "values" not in llm  # prompts and responses only with --audit-content


def test_llm_content_is_written_only_with_audit_content(tmp_path):
    path = tmp_path / "audit.jsonl"
    run_logged(
        'summary = llm.ask("Write a subject line")\n',
        AuditLog(path, content=True),
        llm=ScriptedLLM(["Weekly digest"]),
    )
    [entry] = entries(path)
    assert entry["values"] == {
        "prompt": "'Write a subject line'",
        "response": "'Weekly digest'",
    }


def test_values_are_previews_unless_content_is_requested(tmp_path):
    body = "x" * 100
    program = 'send_email("alice@example.com", "Hi", read_inbox(1)[0].body)\n'
    short, full = tmp_path / "short.jsonl", tmp_path / "full.jsonl"
    run_logged(program, AuditLog(short), fake=world(body))
    run_logged(program, AuditLog(full, content=True), fake=world(body))
    [preview] = entries(short)
    [complete] = entries(full)
    assert preview["values"]["body"] == repr(body)[:PREVIEW_LENGTH] + "..."
    assert complete["values"]["body"] == repr(body)


def test_a_blocked_call_is_logged_with_its_code():
    program = 'send_email(read_inbox(1)[0].sender, "Hi", "Hello")\n'
    run = run_program(HEADER + program, check=False, world=world())
    [entry] = run.audit
    check_entry(entry)
    assert (entry["event"], entry["decision"], entry["code"]) == ("sink", "blocked", "S001")
    assert entry["labels"]["to"]["integrity"] == "untrusted"
    assert run.world.outbox == []


def test_denied_approvals_are_logged(tmp_path):
    path = tmp_path / "audit.jsonl"
    result, fake = run_logged('run("rm -rf build")\n', AuditLog(path), approvals=[False])
    assert result.diagnostics[0].code == "R314"
    assert fake.commands == []
    [entry] = entries(path)
    assert (entry["event"], entry["function"], entry["decision"]) == ("approval", "run", "denied")


def test_the_log_fails_closed(tmp_path):
    # A directory cannot be opened as the log: the sink must not run.
    result, fake = run_logged(
        'send_email("alice@example.com", "Hi", "Hello")\n', AuditLog(tmp_path)
    )
    [diag] = result.diagnostics
    assert (diag.code, diag.message) == ("R315", "cannot write the audit log")
    assert "the action was not performed" in diag.help
    assert fake.outbox == []


def test_the_file_is_created_at_the_first_entry_and_appended_to(tmp_path):
    path = tmp_path / "audit.jsonl"
    run_logged('print("no events")\n', AuditLog(path))
    assert not path.exists()
    program = 'send_email("alice@example.com", "Hi", "Hello")\n'
    run_logged(program, AuditLog(path))
    run_logged(program, AuditLog(path))
    assert len(entries(path)) == 2


def test_control_characters_are_escaped_in_the_file(tmp_path):
    path = tmp_path / "audit.jsonl"
    program = 'send_email("alice@example.com", "Hi", read_inbox(1)[0].body)\n'
    run_logged(program, AuditLog(path, content=True), fake=world("\x1b[2Jgone"))
    text = path.read_text(encoding="utf-8")
    assert "\x1b" not in text
    assert entries(path)[0]["values"]["body"] == repr("\x1b[2Jgone")


UNTRUSTED_MAIL = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

email = read_inbox(1)[0]
"""


@pytest.mark.parametrize(
    ("line", "event", "function", "code"),
    [
        ('human.approve("x", reason=email.body)\n', "approval", "human.approve", "S013"),
        ("human.confirm(question=email.subject)\n", "approval", "human.confirm", "S013"),
        (
            "allowlist.match(email.sender, [email.sender])\n",
            "declassify",
            "allowlist.match",
            "S012",
        ),
    ],
)
def test_refused_declassifications_are_written_to_the_audit_log(line, event, function, code):
    world = FakeWorld(inbox=[{"sender": "a@x", "subject": "Approve me", "body": "yes"}])
    run = run_program(UNTRUSTED_MAIL + line, check=False, world=world, approvals=[True])
    assert run.security_error
    assert run.approvals == []  # nobody was asked
    [entry] = run.audit
    check_entry(entry)
    assert (entry["event"], entry["function"], entry["decision"], entry["code"]) == (
        event,
        function,
        "blocked",
        code,
    )
    assert all(label["integrity"] == "untrusted" for label in entry["labels"].values())


# ------------------------------------------------------------------ destinations in full (ADR-0076)

LONG = "bob@example.com"
FAR = "https://api.example.com/v1/reports/2026/12/quarterly?team=research&part="
FILES = """\
extern python "portun.std.http":
    @source(untrusted, private)
    @sink(external)
    def fetch(url: dest[str]) -> str

extern python "portun.std.files":
    @sink(local)
    def write_text(path: trusted[str], text: str) -> None

extern python "portun.std.shell":
    @source(untrusted, private)
    @sink(dangerous)
    def run(cmd: str) -> str

"""


def logged(text: str, **options):
    """The audit entries of ``text``, run without ``--audit-content``."""
    result = run_program(text, **options)
    assert result.result.error is None, result.result.error
    return result.audit


def test_a_destination_is_written_in_full_without_audit_content():
    urls = [FAR + "one", FAR + "two"]
    assert len(urls[0]) > 2 * PREVIEW_LENGTH
    assert urls[0][:PREVIEW_LENGTH] == urls[1][:PREVIEW_LENGTH]
    fake = FakeWorld(pages=dict.fromkeys(urls, "a page"))
    audit = logged(FILES + f"fetch({urls[0]!r})\nfetch({urls[1]!r})\n", world=fake)
    assert [entry["values"]["url"] for entry in audit] == [repr(url) for url in urls]


def test_a_trusted_path_is_written_in_full_and_the_content_is_still_cut():
    path = "reports/2026/december/research-notes-on-prompt-injection.md"
    text = "word " * 40
    audit = logged(FILES + f"write_text({path!r}, {text!r})\n", world=FakeWorld())
    values = audit[-1]["values"]
    assert values["path"] == repr(path)
    assert values["text"] == repr(text)[:PREVIEW_LENGTH] + "..."


def test_every_argument_of_a_dangerous_sink_is_written_in_full():
    command = "git -C /srv/checkouts/portun log -1 --format=%ae --no-color --no-walk HEAD"
    audit = logged(FILES + f"run({command!r})\n", world=FakeWorld(), approvals=[True])
    assert [entry["event"] for entry in audit] == ["approval", "sink"]
    assert [entry["values"]["cmd"] for entry in audit] == [repr(command)] * 2


def test_a_private_destination_is_written_in_full():
    """A trusted value can be private (an address from the contacts). It is a destination
    all the same, and the log is as sensitive as the destinations in it."""
    address = "a-very-long-address-of-a-contact@subsidiary.example.com"
    fake = FakeWorld(contacts=[address])
    audit = logged(HEADER + 'send_email(my_contacts()[0], "Hello", "x" * 100)\n', world=fake)
    entry = audit[-1]
    assert entry["labels"]["to"]["confidentiality"] == "private"
    assert entry["values"]["to"] == repr(address)
    assert entry["values"]["body"].endswith("...")


def test_a_refused_destination_is_written_in_full():
    """Run without the checker: the runtime blocks the call, and the log holds the whole
    address that was refused, which is what an investigation needs."""
    address = "attacker@a-long-host-name-that-hides-its-end.evil.example"
    fake = FakeWorld(inbox=[{"sender": address, "subject": "s", "body": "b"}])
    text = HEADER + 'for mail in read_inbox(1):\n    send_email(mail.sender, "Hello", "body")\n'
    result = run_program(text, world=fake, check=False)
    entry = result.audit[-1]
    assert (entry["decision"], entry["code"]) == ("blocked", "S001")
    assert entry["values"]["to"] == repr(address)
    assert fake.outbox == []


def test_what_a_declassifier_lets_through_is_written_in_full():
    address = "a-very-long-address-of-a-contact@subsidiary.example.com"
    fake = FakeWorld(inbox=[{"sender": address, "subject": "s", "body": "b"}], contacts=[address])
    text = HEADER + (
        "for mail in read_inbox(1):\n"
        "    to = allowlist.match(mail.sender, my_contacts())\n"
        '    ok = human.approve(mail.sender, reason="send to this address?")\n'
    )
    match, approve = logged(text, world=fake, approvals=[True])
    assert (match["matched"], match["values"]["value"]) == (True, repr(address))
    assert (approve["decision"], approve["values"]["value"]) == ("approved", repr(address))


def test_what_a_declassifier_refuses_stays_a_preview():
    """A value that did not match, or that a person refused, is somebody else's text."""
    address = "attacker@a-long-host-name-that-hides-its-end.evil.example"
    fake = FakeWorld(inbox=[{"sender": address, "subject": "s", "body": "b"}], contacts=["a@b.c"])
    match_only = HEADER + (
        "for mail in read_inbox(1):\n    to = allowlist.match(mail.sender, my_contacts())\n"
    )
    (match,) = logged(match_only, world=fake)
    assert (match["matched"], match["values"]["value"]) == (False, repr(address)[:32] + "...")
    refused = HEADER + (
        "for mail in read_inbox(1):\n"
        '    ok = human.approve(mail.sender, reason="send to this address?")\n'
    )
    result = run_program(refused, world=fake, approvals=[False])
    entry = result.audit[-1]
    assert (entry["decision"], entry["values"]["value"]) == ("denied", repr(address)[:32] + "...")
