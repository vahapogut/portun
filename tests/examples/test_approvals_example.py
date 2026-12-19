"""``examples/approvals``: approvals answered through a folder by the example's command.

The claim under test: a payment goes out only to an account that a person's answer allowed,
and a no stops the payments. The approval command is the example's own
(``approver/queue_approver.py``), started with the Python that runs the tests; a thread in the
test plays the person with ``approver/review.py``. Nothing reaches the network.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main

EXAMPLE = Path(__file__).parents[2] / "examples" / "approvals"
COMMAND = 'command = "python"\n'


def load(name: str) -> ModuleType:
    path = EXAMPLE / "approver" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"approvals_example_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


review = load("review")
queue_approver = load("queue_approver")


@pytest.fixture
def copy(tmp_path: Path) -> Iterator[Path]:
    """The example in a folder of its own, with the Python that runs the tests. Its module
    ``payments`` is imported from that folder, so no copy of an earlier test is used."""
    folder = tmp_path / "approvals"
    ignored = shutil.ignore_patterns("*.jsonl", "__pycache__", "queue")
    shutil.copytree(EXAMPLE, folder, ignore=ignored)
    config = folder / "portun.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace(COMMAND, f"command = '{sys.executable}'\n"), encoding="utf-8")
    sys.modules.pop("payments", None)
    yield folder
    sys.modules.pop("payments", None)


class Person(threading.Thread):
    """Answers the requests that appear in the queue, in order, and keeps what it saw."""

    def __init__(self, queue: Path, answers: list[str]) -> None:
        super().__init__(daemon=True)
        self.queue = queue
        self.answers = list(answers)
        self.seen: list[dict[str, Any]] = []
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.is_set():
            for request_id, request in review.waiting(self.queue):
                if any(seen["id"] == request_id for seen in self.seen):
                    continue
                self.seen.append(request)
                answer = self.answers.pop(0) if self.answers else "no"
                review.write_answer(self.queue, request_id, answer)
            time.sleep(0.05)


@contextmanager
def person(queue: Path, answers: list[str]) -> Iterator[Person]:
    someone = Person(queue, answers)
    someone.start()
    try:
        yield someone
    finally:
        someone.done.set()
        someone.join(5)


def payments(folder: Path) -> list[dict]:
    path = folder / "payments.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def audit(folder: Path) -> list[dict]:
    lines = (folder / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def run(folder: Path) -> int:
    return main(["run", "--approvals", "command", str(folder / "main.portun")])


def test_the_example_starts_the_python_on_path():
    assert COMMAND in (EXAMPLE / "portun.toml").read_text(encoding="utf-8")


def test_the_program_is_accepted_by_the_checker(capsys):
    assert main(["check", str(EXAMPLE / "main.portun")]) == EXIT_OK


def test_the_payments_go_to_the_accounts_a_person_allowed(copy, capsys):
    with person(copy / "queue", ["yes", "yes"]) as someone:
        assert run(copy) == EXIT_OK
    assert capsys.readouterr().out == ("Paid 120.0 to Acme Hosting\nPaid 4800.0 to Acme Hosting\n")
    assert payments(copy) == [
        {"iban": "DE89370400440532013000", "amount": 120.0},
        {"iban": "GB33BUKB20201555555555", "amount": 4800.0},
    ]
    texts = [request["shown"][0]["text"] for request in someone.seen]
    assert texts == ["'DE89370400440532013000'", "'GB33BUKB20201555555555'"]
    label = someone.seen[1]["shown"][0]["label"]
    assert label == {"integrity": "untrusted", "confidentiality": "private"}
    answers = [e["answer"] for e in audit(copy) if e["function"] == "human.approve"]
    assert [(a["answer"], a["by"]) for a in answers] == [
        ("yes", f"command {sys.executable}"),
        ("yes", f"command {sys.executable}"),
    ]
    assert not list((copy / "queue" / "requests").iterdir())


def test_a_no_stops_the_payment_to_the_new_account(copy, capsys):
    with person(copy / "queue", ["yes", "no"]):
        assert run(copy) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == "Paid 120.0 to Acme Hosting\n"
    assert "error[R314]: approval denied" in captured.err
    assert payments(copy) == [{"iban": "DE89370400440532013000", "amount": 120.0}]


REQUEST = {
    "version": 1,
    "id": "0123456789abcdef0123456789abcdef",
    "kind": "approve",
    "function": "human.approve",
    "location": "main.portun:22",
    "prompt": "Pay this account?",
    "program": {"path": "main.portun", "sha256": "ab" * 32},
    "shown": [
        {
            "name": "value",
            "text": "'GB33BUKB2020155555555\u0405\x1b[2J'",
            "label": {"integrity": "untrusted", "confidentiality": "private"},
            "provenance": [{"name": "read_invoices()", "file": "main.portun", "line": 21}],
        }
    ],
    "always": False,
    "remember": None,
}


def test_review_marks_untrusted_values_and_escapes_them():
    assert review.describe(REQUEST) == [
        "approval needed by human.approve at main.portun:22",
        "  Pay this account?",
        "  value [UNTRUSTED, private]: 'GB33BUKB2020155555555\u0405\\u001b[2J'",
        "    characters outside ASCII, which can look like other letters:",
        "      U+0405 CYRILLIC CAPITAL LETTER DZE",
        "    from read_invoices() (main.portun:21)",
        f"  program main.portun, SHA-256 {'ab' * 32}",
    ]


def test_review_offers_always_only_where_the_request_does():
    offered = {**REQUEST, "always": True, "remember": "payees"}
    assert review.describe(offered)[-2] == (
        "  a = allow, and add the value to payees for the runs after this one"
    )
    assert [review.choose(typed, True) for typed in ("y", "YES", "a", "always", "", "n")] == [
        "yes",
        "yes",
        "always",
        "always",
        "no",
        "no",
    ]
    assert review.choose("a", False) == "no"


@pytest.mark.parametrize(
    ("text", "offered", "answer"),
    [
        ('{"answer": "yes"}', False, "yes"),
        ('{"answer": "always"}', True, "always"),
        ('{"answer": "always"}', False, "no"),
        ('{"answer": "maybe"}', True, "no"),
        ('["yes"]', True, "no"),
        ("yes", True, "no"),
    ],
)
def test_the_command_takes_an_answer_it_cannot_use_as_a_no(tmp_path, text, offered, answer):
    path = tmp_path / "answer.json"
    path.write_text(text, encoding="utf-8")
    assert queue_approver.read_answer(path, offered) == answer


def test_the_command_refuses_a_request_id_that_is_not_plain_hex(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"id": "../../escape"})))
    assert queue_approver.main(["queue_approver.py", str(tmp_path / "queue")]) == 1
    assert not (tmp_path / "queue").exists()
    assert capsys.readouterr().out == ""
