"""``human.approve(value, reason=..., remember="payees")`` answered "always" (ADR-0090).

"Always" is a yes for this run that also adds the value to the list, so that later runs find
it with ``allowlist.match`` and need not ask. The list is read once, when the run starts: what
is added counts from the next run. A value that would not read back as itself (a line break,
a control or invisible character, a space at either end, a leading ``#``) is never added, and
then "always" is a no. Whatever goes wrong while the file is written, the answer is a no.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from portun.allowlists import LIMIT, read_list
from portun.runtime.approval import Scripted
from portun.testing import FakeWorld, ProgramRun, run_program

HEADER = """\
record Invoice:
    payee: str
    iban: str
    amount: float

extern python "world":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Invoice]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

"""
APPROVE = """\
invoice = read_inbox(1)[0]
to = human.approve(invoice.iban, reason="Pay this account?", remember="payees")
send_email(to, "Paid", "Thank you")
print(allowlist.named("payees"))
"""
IBAN = "GB33BUKB20201555555555"


def project(tmp_path: Path, text: str = "DE89370400440532013000\n") -> Path:
    path = tmp_path / "allow" / "payees.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def run(
    tmp_path: Path, answers: list[Any], *, iban: Any = IBAN, program: str = APPROVE
) -> ProgramRun:
    world = FakeWorld(inbox=[{"payee": "Acme", "iban": iban, "amount": 1.0}])
    lists = {"payees": read_list("payees", "allow/payees.txt", tmp_path)}
    return run_program(HEADER + program, world=world, approvals=Scripted(answers), allowlists=lists)


def approvals(done: ProgramRun) -> list[dict[str, Any]]:
    return [e for e in done.audit if e["function"] == "human.approve"]


def test_always_adds_the_value_and_lets_it_through(tmp_path):
    path = project(tmp_path)
    done = run(tmp_path, ["always"])
    assert done.result.error is None
    assert path.read_bytes() == f"DE89370400440532013000\n{IBAN}\n".encode()
    assert done.world.outbox == [{"to": IBAN, "subject": "Paid", "body": "Thank you"}]
    [entry] = approvals(done)
    assert (entry["decision"], entry["answer"]["answer"], entry["remembered_into"]) == (
        "approved",
        "always",
        "payees",
    )


def test_what_is_added_counts_from_the_next_run(tmp_path):
    project(tmp_path)
    done = run(tmp_path, ["always"])
    assert done.stdout == "['DE89370400440532013000']\n"
    again = run(tmp_path, [], program='print(allowlist.named("payees"))\n')
    assert again.stdout == f"['DE89370400440532013000', '{IBAN}']\n"


def test_the_request_offers_always_and_names_the_list(tmp_path):
    project(tmp_path)
    done = run(tmp_path, [True])
    [request] = done.approvals
    assert request.remember == "payees"
    assert "remembered_into" not in approvals(done)[0]


def test_yes_adds_nothing(tmp_path):
    path = project(tmp_path)
    assert run(tmp_path, [True]).result.error is None
    assert path.read_text(encoding="utf-8") == "DE89370400440532013000\n"


def test_a_file_without_a_final_line_break_gets_one_first(tmp_path):
    path = project(tmp_path, "# known\r\nDE89370400440532013000")
    assert run(tmp_path, ["always"]).result.error is None
    assert path.read_bytes() == f"# known\r\nDE89370400440532013000\n{IBAN}\n".encode()


def test_a_value_already_on_the_list_is_not_added_twice(tmp_path):
    path = project(tmp_path, f"{IBAN}\n")
    done = run(tmp_path, ["always"])
    assert done.result.error is None
    assert path.read_text(encoding="utf-8") == f"{IBAN}\n"
    assert approvals(done)[0]["remembered_into"] == "payees"


def test_an_added_value_is_read_back_as_itself(tmp_path):
    project(tmp_path, "")
    assert run(tmp_path, ["always"], iban="Müller GmbH #2").result.error is None
    assert read_list("payees", "allow/payees.txt", tmp_path).values == ("Müller GmbH #2",)


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("DE89\nGB33", "the value has a line break, so it cannot be added to payees"),
        ("DE89\u2028GB33", "the value has a line break, so it cannot be added to payees"),
        (
            "DE89\x1b[2J",
            "the value has a control character, U+001B, so it cannot be added to payees",
        ),
        (
            "DE89\u200b",
            "the value has an invisible character, U+200B ZERO WIDTH SPACE, "
            "so it cannot be added to payees",
        ),
        (
            "Acme\u00a0Ltd",
            "the value has a character that looks like a space, U+00A0 NO-BREAK SPACE, "
            "so it cannot be added to payees",
        ),
        (" DE89", "the value starts or ends with a space, so it cannot be added to payees"),
        ("DE89 ", "the value starts or ends with a space, so it cannot be added to payees"),
        (
            "#DE89",
            "the value starts with #, which marks a comment, so it cannot be added to payees",
        ),
        ("", "the value is empty, so it cannot be added to payees"),
    ],
)
def test_a_value_that_cannot_be_remembered_makes_always_a_no(tmp_path, value, problem):
    path = project(tmp_path)
    done = run(tmp_path, ["always"], iban=value)
    error = done.result.error
    assert error is not None
    assert error.diagnostic.code == "R314"
    assert error.diagnostic.help == [f"denied because {problem}"]
    assert path.read_text(encoding="utf-8") == "DE89370400440532013000\n"
    assert done.world.outbox == []
    [entry] = approvals(done)
    assert entry["decision"] == "denied"
    assert entry["answer"] == {"answer": "no", "by": "script", "problem": problem}
    assert "remembered_into" not in entry


def test_only_a_string_can_be_remembered(tmp_path):
    project(tmp_path)
    program = (
        "invoice = read_inbox(1)[0]\n"
        'amount = human.approve(invoice.amount, reason="Pay this amount?", remember="payees")\n'
        "print(amount)\n"
    )
    done = run(tmp_path, ["always"], program=program)
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the value is not a string, so it cannot be added to payees"
    ]


def test_a_list_that_became_invalid_since_the_start_is_not_written(tmp_path):
    path = project(tmp_path)
    lists = {"payees": read_list("payees", "allow/payees.txt", tmp_path)}
    path.write_text("DE89370400440532013000\nAc\u200bme\n", encoding="utf-8")
    world = FakeWorld(inbox=[{"payee": "Acme", "iban": IBAN, "amount": 1.0}])
    done = run_program(
        HEADER + APPROVE, world=world, approvals=Scripted(["always"]), allowlists=lists
    )
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the value could not be added to payees: allow/payees.txt line 2 has "
        "an invisible character, U+200B ZERO WIDTH SPACE"
    ]
    assert path.read_text(encoding="utf-8") == "DE89370400440532013000\nAc\u200bme\n"


def test_a_list_removed_since_the_start_is_not_made_again(tmp_path):
    path = project(tmp_path)
    lists = {"payees": read_list("payees", "allow/payees.txt", tmp_path)}
    path.unlink()
    world = FakeWorld(inbox=[{"payee": "Acme", "iban": IBAN, "amount": 1.0}])
    done = run_program(
        HEADER + APPROVE, world=world, approvals=Scripted(["always"]), allowlists=lists
    )
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the value could not be added to payees: allow/payees.txt does not exist"
    ]
    assert not path.exists()


def test_a_list_does_not_grow_past_the_limit(tmp_path):
    path = project(tmp_path, "a" * (LIMIT - 10) + "\n")
    done = run(tmp_path, ["always"])
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the value would make payees larger than 1 MiB"
    ]
    assert path.stat().st_size == LIMIT - 9


def test_a_write_that_fails_is_a_no_and_the_audit_log_says_so(tmp_path, monkeypatch):
    path = project(tmp_path)

    def refuse(source: str, target: str) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("portun.allowlists.os.replace", refuse)
    done = run(tmp_path, ["always"])
    assert done.result.error is not None
    problem = "the value could not be added to payees: Permission denied"
    assert done.result.error.diagnostic.help == [f"denied because {problem}"]
    assert path.read_text(encoding="utf-8") == "DE89370400440532013000\n"
    assert set(path.parent.iterdir()) == {path, path.with_name(f".{path.name}.portun.lock")}
    assert done.world.outbox == []
    first, second = approvals(done)
    assert (first["decision"], first["answer"]["answer"], first["remembered_into"]) == (
        "approved",
        "always",
        "payees",
    )
    assert (second["decision"], second["answer"], second["remembered_into"]) == (
        "failed",
        {"answer": "no", "by": "script", "problem": problem},
        "payees",
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_file_keeps_its_mode(tmp_path):
    path = project(tmp_path)
    os.chmod(path, 0o600)
    assert run(tmp_path, ["always"]).result.error is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_list_without_a_file_cannot_be_added_to(tmp_path):
    world = FakeWorld(inbox=[{"payee": "Acme", "iban": IBAN, "amount": 1.0}])
    done = run_program(
        HEADER + APPROVE,
        world=world,
        approvals=Scripted(["always"]),
        allowlists={"payees": ["DE89370400440532013000"]},
    )
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the value could not be added to payees: the list has no file"
    ]


def test_always_where_nothing_names_a_list_is_a_no(tmp_path):
    project(tmp_path)
    program = APPROVE.replace(', remember="payees"', "")
    done = run(tmp_path, ["always"], program=program)
    assert done.result.error is not None
    assert done.result.error.diagnostic.help == [
        "denied because the answer was always, which this request does not offer"
    ]
    [request] = done.approvals
    assert request.remember is None


def test_simultaneous_writers_merge_refresh_and_deduplicate(tmp_path):
    path = tmp_path / "payees.txt"
    path.write_bytes(b"# trusted\n")
    writer = """
import sys, pathlib
from portun.allowlists import read_list, remember
named = read_list("payees", "payees.txt", pathlib.Path(sys.argv[1]))
print("ready", flush=True)
input()
problem = remember(named, sys.argv[2])
if problem:
    raise SystemExit(problem)
"""
    children = [
        subprocess.Popen(
            [sys.executable, "-c", writer, str(tmp_path), value],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for value in ("alice", "bob", "alice")
    ]
    try:
        for child in children:
            assert child.stdout.readline().strip() == "ready"
        for child in children:
            child.stdin.write("go\n")
            child.stdin.flush()
        for child in children:
            assert child.wait(timeout=20) == 0
    finally:
        for child in children:
            child.kill()
            child.communicate()
    assert sorted(path.read_text(encoding="utf-8").splitlines()) == ["# trusted", "alice", "bob"]
