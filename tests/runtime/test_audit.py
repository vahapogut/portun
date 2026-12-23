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
    assert (
        REQUIRED
        <= set(entry)
        <= REQUIRED
        | OPTIONAL
        | {"effects", "run_id", "schema_version", "portun_version", "call_id"}
    ), set(entry)
    if "effects" in entry:
        assert entry["event"] == "result"
        assert entry["effects"] == sorted(set(entry["effects"]))
        assert set(entry["effects"]) <= {"files", "network", "process"}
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
        assert {"run_id", "schema_version", "portun_version"} <= set(entry)
        check_entry(entry)
    assert [(e["event"], e["function"], e["decision"]) for e in log] == [
        ("declassify", "allowlist.match", "allowed"),
        ("sink", "send_email", "allowed"),
        ("result", "send_email", "succeeded"),
        ("declassify", "human.approve", "approved"),
        ("declassify", "human.confirm", "approved"),
        ("approval", "run", "approved"),
        ("sink", "run", "allowed"),
        ("result", "run", "succeeded"),
        ("llm", "llm.ask", "allowed"),
    ]
    assert all(e["time"] == "2026-01-02T03:04:05.678Z" for e in log)


def test_entries_record_labels_with_provenance(tmp_path):
    path = tmp_path / "audit.jsonl"
    run_logged(PROGRAM, AuditLog(path), approvals=[True, True, True], llm=ScriptedLLM(["Hi"]))
    match, send, _, approve, confirm, _, _, _, llm = entries(path)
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
    assert approve["output_label"]["confidentiality"] == "private"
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
    [preview, _] = entries(short)
    [complete, _] = entries(full)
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
    assert len(entries(path)) == 4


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


def test_file_events_correlate_decisions_and_results_per_run(tmp_path):
    path = tmp_path / "audit.jsonl"
    for _ in range(2):
        result, _ = run_logged('send_email("x", "hi", "text")', AuditLog(path))
        assert result.ok
    events = entries(path)
    assert len(events) == 4
    assert len({e["run_id"] for e in events}) == 2
    for decision, result in (events[:2], events[2:]):
        assert result["event"] == "result"
        assert result["decision"] == "succeeded"
        assert result["call_id"] == decision["call_id"]
        assert result["run_id"] == decision["run_id"]
        assert result["schema_version"] == 2
        assert "values" not in result


def test_local_failure_and_success_in_one_log(tmp_path, monkeypatch):
    from portun.cli import EXIT_FAILURE, EXIT_OK, main

    monkeypatch.chdir(tmp_path)
    program = tmp_path / "main.portun"
    program.write_text('use std.files\nwrite_text("missing/out.txt", "demo")\n', encoding="utf-8")
    assert main(["run", str(program)]) == EXIT_FAILURE
    (tmp_path / "missing").mkdir()
    assert main(["run", str(program)]) == EXIT_OK
    assert (tmp_path / "missing/out.txt").read_bytes() == b"demo"
    events = entries(tmp_path / "audit.jsonl")
    assert [e["decision"] for e in events] == ["allowed", "failed", "allowed", "succeeded"]
    assert events[1]["code"] == "R317"
    assert events[0]["run_id"] != events[2]["run_id"]
    for start, end in (events[:2], events[2:]):
        assert (start["run_id"], start["call_id"]) == (end["run_id"], end["call_id"])


def test_a_remote_failure_leaves_the_outcome_unknown(tmp_path):
    from portun.runtime.values import Fault

    class Timeout(FakeWorld):
        def send_email(self, **kwargs):
            raise Fault("R317", "response lost")

    path = tmp_path / "audit.jsonl"
    result, _ = run_logged('send_email("x", "hi", "text")', AuditLog(path), fake=Timeout())
    assert not result.ok
    decision, outcome = entries(path)
    assert decision["decision"] == "allowed"
    assert outcome["decision"] == "unknown"
    assert outcome["code"] == "R317"
    assert "values" not in outcome


def test_result_logging_failure_does_not_claim_the_effect_was_prevented(tmp_path, monkeypatch):
    import builtins

    actual = builtins.open

    class FailSecond:
        def __init__(self, *args, **kwargs):
            self.stream = actual(*args, **kwargs)
            self.flush = self.stream.flush
            self.close = self.stream.close

        def write(self, line):
            if json.loads(line)["event"] == "result":
                raise OSError("disk full")
            self.stream.write(line)

    monkeypatch.setattr("portun.runtime.audit.open", FailSecond, raising=False)
    path = tmp_path / "audit.jsonl"
    result, fake = run_logged('send_email("x", "hi", "text")', AuditLog(path))
    assert len(fake.outbox) == 1
    [decision] = entries(path)
    assert decision["decision"] == "allowed"
    [diag] = result.diagnostics
    assert diag.code == "R315"
    assert "may have taken effect" in diag.help[-1]


def test_summary_keeps_correlation_and_excludes_sensitive_text(tmp_path, monkeypatch, capsys):
    from portun.audit_summary import main

    path = tmp_path / "audit.jsonl"
    run_logged('send_email("private", "private", "private")', AuditLog(path, content=True))
    injected = {
        "event": "plan",
        "step": "attempt",
        "decision": "accepted",
        "answer": "private",
        "code": "private",
        "input_tokens": 12,
        "output_tokens": "private",
        "run_id": "private",
    }
    monkeypatch.setattr(
        "sys.stdin", io.StringIO(path.read_text(encoding="utf-8") + json.dumps(injected) + "\n")
    )
    assert main() == 0
    out = capsys.readouterr().out
    assert "private" not in out
    start, end, attempt = [json.loads(line) for line in out.splitlines()]
    assert start["run_id"] == end["run_id"]
    assert start["call_id"] == end["call_id"]
    assert end["decision"] == "succeeded"
    assert attempt == {
        "event": "plan",
        "decision": "accepted",
        "step": "attempt",
        "input_tokens": 12,
    }
    monkeypatch.setattr("sys.stdin", io.StringIO("private\n"))
    assert main() == 1
    assert capsys.readouterr().err == "Invalid audit record on line 1\n"


def test_a_local_sink_that_returns_a_wrong_value_leaves_the_outcome_unknown(tmp_path):
    # The function returned, so whatever it does has been done: only the value it gave back
    # is not the declared one. The result must not say that the call failed.
    class WrongReturn(FakeWorld):
        def write_text(self, path: str, text: str) -> str:  # type: ignore[override]
            super().write_text(path, text)
            return "written"

    body = (
        'extern python "notes":\n'
        "    @source(trusted, public)\n"
        "    @sink(local)\n"
        "    def write_text(path: trusted[str], text: str) -> int\n\n"
        'write_text("notes.txt", "hello")\n'
    )
    path = tmp_path / "audit.jsonl"
    result, fake = run_logged(body, AuditLog(path), fake=WrongReturn())
    assert not result.ok
    assert fake.files == {"notes.txt": "hello"}
    decision, outcome = entries(path)
    assert (decision["decision"], outcome["decision"]) == ("allowed", "unknown")
    assert outcome["code"] == "R303"
    assert outcome["call_id"] == decision["call_id"]
