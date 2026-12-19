"""``examples/plans``: `portun plan` with the fake provider as the planner (ADR-0084).

The plan in ``planner.json`` replies only to the senders on the named list ``contacts``;
the inbox of ``portun_demo.mail`` has a mail from an attacker, who gets no reply."""

from __future__ import annotations

import io
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from portun.cli import EXIT_FAILURE, EXIT_OK, main
from portun_demo import mail

EXAMPLE = Path(__file__).parents[2] / "examples" / "plans"
REQUEST = "Reply to every email from my contacts with a thank-you note."


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def copy(tmp_path: Path) -> Iterator[Path]:
    folder = tmp_path / "plans"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns("*.jsonl"))
    mail.reset()
    yield folder
    mail.reset()


def plan(folder: Path, *extra: str) -> int:
    return main(
        [
            "plan",
            "--tools",
            str(folder / "tools.portun"),
            "--llm-fixture",
            str(folder / "planner.json"),
            *extra,
            REQUEST,
        ]
    )


def test_the_readme_gives_the_request_of_the_test():
    assert REQUEST in (EXAMPLE / "README.md").read_text(encoding="utf-8")


def test_print_only_shows_the_plan_and_sends_nothing(copy, capsys):
    assert plan(copy, "--print-only") == EXIT_OK
    out = capsys.readouterr().out
    assert "The plan (plan.portun):\n" in out
    assert "  send_email (external): line 6\n" in out
    assert "Limits: 5 sink calls, 25 model calls, 1000 steps ([plan] in portun.toml)\n" in out
    assert mail.MAILBOX.outbox == []


def test_approved_it_replies_to_the_contacts_only(copy, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", Terminal("y\n"))
    assert plan(copy, "--approvals", "interactive") == EXIT_OK
    assert capsys.readouterr().out == (
        "Replied to alice@example.com\n"
        "Not a contact, no reply: mallory@evil.example\n"
        "Replied to bob@example.com\n"
    )
    assert [m["to"] for m in mail.MAILBOX.outbox] == ["alice@example.com", "bob@example.com"]


def test_without_an_answer_nothing_is_sent(copy, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert plan(copy) == EXIT_FAILURE
    assert mail.MAILBOX.outbox == []
