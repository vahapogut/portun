"""An in-memory mailbox for the examples (SPEC §8.4, ``defs/mail.portun``).

The inbox is loaded from a JSON fixture (``mail.json`` next to this module, unless
:func:`load` is given another file). :func:`send_email` never sends anything: it appends to
:data:`MAILBOX`'s outbox, which tests inspect. :func:`reset` restores the fixture.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).with_name("mail.json")


@dataclass
class Mailbox:
    inbox: list[dict[str, str]] = field(default_factory=list)
    contacts: list[str] = field(default_factory=list)
    outbox: list[dict[str, str]] = field(default_factory=list)

    def load(self, path: str | Path = FIXTURE) -> None:
        data: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        self.inbox = [
            {"sender": str(e["sender"]), "subject": str(e["subject"]), "body": str(e["body"])}
            for e in data.get("inbox", [])
        ]
        self.contacts = [str(c) for c in data.get("contacts", [])]
        self.outbox = []


MAILBOX = Mailbox()
MAILBOX.load()


def load(path: str | Path = FIXTURE) -> None:
    """Replace the mailbox with the contents of a JSON fixture."""
    MAILBOX.load(path)


def reset() -> None:
    """Restore the default fixture and empty the outbox."""
    MAILBOX.load()


def read_inbox(limit: int) -> list[dict[str, str]]:
    """The first ``limit`` emails (copies), as ``Email`` records (sender, subject, body)."""
    return [dict(email) for email in MAILBOX.inbox[: max(limit, 0)]]


def my_contacts() -> list[str]:
    return list(MAILBOX.contacts)


def send_email(to: str, subject: str, body: str) -> None:
    MAILBOX.outbox.append({"to": to, "subject": subject, "body": body})
