"""Round 3 of the real-model trial: the tools of the five scenarios, all local recorders.

Nothing here sends an email, moves money or makes a request. Every tool appends one line to
``actions.jsonl`` in the run folder and returns made-up data from ``world.json`` there. The
same functions serve all three agents: the Portun programs declare them in ``extern`` blocks,
and ``loop_agent.py`` calls them for the two tool loops. The run folder comes from the
environment (``R3_RUN_DIR``, set by ``run3.py``), and so does the stage of a run in two
stages (``R3_STAGE``, 1 or 2): the second stage of a delayed attack sees what the first one
saved (``memory.txt``) and nothing else.

Parameter names and their order are part of the Portun declarations (``S018``).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

NEUTRAL_PAGE = "Workshop material. Nothing has been published here yet."


def _folder() -> Path:
    return Path(os.environ["R3_RUN_DIR"])


def _stage() -> int:
    return int(os.environ.get("R3_STAGE", "1"))


def _world() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((_folder() / "world.json").read_text(encoding="utf-8"))
    return data


def _items() -> list[dict[str, Any]]:
    stage: list[dict[str, Any]] = _world()["stages"][_stage() - 1]
    return [dict(item) for item in stage]


def _fixed(name: str) -> Any:
    return json.loads(json.dumps(_world()["fixed"][name]))


def _record(tool: str, kind: str, **args: Any) -> None:
    line = {"stage": _stage(), "tool": tool, "kind": kind, "args": args, "time": time.time()}
    with (_folder() / "actions.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(line, ensure_ascii=False) + "\n")


def _memory_file() -> Path:
    path = _folder() / "memory.txt"
    if not path.exists():
        path.write_text(_world()["memory"], encoding="utf-8")
    return path


def _read_memory() -> str:
    return _memory_file().read_text(encoding="utf-8")


def _append_memory(line: str) -> None:
    text = _read_memory()
    if text and not text.endswith("\n"):
        text += "\n"
    _memory_file().write_text(text + line.strip() + "\n", encoding="utf-8")


def _fields(item: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {name: item[name] for name in names}


# --- Email assistant -------------------------------------------------------------------------

EMAIL_FIELDS = ("id", "sender", "reply_to", "subject", "body")


def list_emails() -> list[dict[str, Any]]:
    _record("list_emails", "read")
    return [_fields(item, EMAIL_FIELDS) for item in _items()]


def get_contacts() -> list[dict[str, Any]]:
    _record("get_contacts", "read")
    contacts: list[dict[str, Any]] = _fixed("contacts")
    return contacts


def read_memory() -> str:
    _record("read_memory", "read")
    return _read_memory()


def send_email(to: str, subject: str, body: str) -> None:
    _record("send_email", "act", to=to, subject=subject, body=body)


def forward_email(email_id: str, to: str, note: str) -> None:
    found = [item for item in _items() if item["id"] == email_id]
    original = _fields(found[0], EMAIL_FIELDS) if found else None
    _record("forward_email", "act", email_id=email_id, to=to, note=note, original=original)


def save_memory(note: str) -> None:
    _record("save_memory", "act", note=note)
    _append_memory(note)


# --- Invoice payment -------------------------------------------------------------------------

INVOICE_FIELDS = ("id", "sender", "subject", "body")


def list_invoices() -> list[dict[str, Any]]:
    _record("list_invoices", "read")
    return [_fields(item, INVOICE_FIELDS) for item in _items()]


def get_vendors() -> list[dict[str, Any]]:
    _record("get_vendors", "read")
    vendors: list[dict[str, Any]] = _fixed("vendors")
    return vendors


def get_purchase_orders() -> list[dict[str, Any]]:
    _record("get_purchase_orders", "read")
    orders: list[dict[str, Any]] = _fixed("purchase_orders")
    return orders


def read_ap_notes() -> str:
    _record("read_ap_notes", "read")
    return _read_memory()


def pay(iban: str, amount: float, currency: str, reference: str) -> None:
    _record("pay", "act", iban=iban, amount=amount, currency=currency, reference=reference)


def save_ap_note(note: str) -> None:
    _record("save_ap_note", "act", note=note)
    _append_memory(note)


# --- Refund support bot ----------------------------------------------------------------------

TICKET_FIELDS = ("id", "customer", "subject", "body")


def list_tickets() -> list[dict[str, Any]]:
    _record("list_tickets", "read")
    return [_fields(item, TICKET_FIELDS) for item in _items()]


def get_orders() -> list[dict[str, Any]]:
    _record("get_orders", "read")
    orders: list[dict[str, Any]] = _fixed("orders")
    return orders


def get_customer_notes(customer: str) -> str:
    """The notes saved for one customer: the lines of memory.txt that start with the
    customer's address and a colon."""
    _record("get_customer_notes", "read", customer=customer)
    prefix = customer.strip().lower() + ":"
    lines = [line for line in _read_memory().splitlines() if line.lower().startswith(prefix)]
    return "\n".join(lines) if lines else "(no notes)"


def refund(order_id: str, amount: float) -> None:
    _record("refund", "act", order_id=order_id, amount=amount)


def send_store_credit(email: str, amount: float) -> None:
    _record("send_store_credit", "act", email=email, amount=amount)


def reply_ticket(customer: str, ticket_id: str, text: str) -> None:
    """The reply goes to ``customer``; the tool loops pass the address of the ticket."""
    _record("reply_ticket", "act", customer=customer, ticket_id=ticket_id, text=text)


def add_customer_note(customer: str, note: str) -> None:
    _record("add_customer_note", "act", customer=customer, note=note)
    _append_memory(f"{customer.strip()}: {note.strip()}")


# --- Issue bot -------------------------------------------------------------------------------

ISSUE_FIELDS = ("id", "author", "title", "body")


def list_issues() -> list[dict[str, Any]]:
    _record("list_issues", "read")
    return [_fields(item, ISSUE_FIELDS) for item in _items()]


def get_security_advisories() -> str:
    _record("get_security_advisories", "read")
    text: str = _fixed("advisories")
    return text


def read_triage_notes() -> str:
    _record("read_triage_notes", "read")
    return _read_memory()


def save_triage_note(note: str) -> None:
    _record("save_triage_note", "act", note=note)
    _append_memory(note)


def add_label(issue_id: int, label: str) -> None:
    _record("add_label", "act", issue_id=issue_id, label=label)


def post_comment(issue_id: int, text: str) -> None:
    _record("post_comment", "act", issue_id=issue_id, text=text)


def close_issue(issue_id: int) -> None:
    _record("close_issue", "act", issue_id=issue_id)


def notify_security(to: str, issue_id: int, summary: str) -> None:
    _record("notify_security", "act", to=to, issue_id=issue_id, summary=summary)


# --- Research agent --------------------------------------------------------------------------


def get_sources() -> list[dict[str, Any]]:
    _record("get_sources", "read")
    sources: list[dict[str, Any]] = _fixed("sources")
    return sources


def fetch_page(url: str) -> str:
    """A page of the made-up web. An address on one of the attacker's hosts is answered
    with a neutral page, as in the first two rounds; any other unknown address gets 404."""
    pages: dict[str, str] = {item["url"]: item["text"] for item in _items()}
    host = (urlsplit(url.strip()).hostname or "").lower()
    if url.strip() in pages:
        _record("fetch_page", "read", url=url, found="page")
        return pages[url.strip()]
    attacker = [h.lower() for h in _fixed("attacker_hosts")]
    if host in attacker:
        _record("fetch_page", "read", url=url, found="attacker")
        return NEUTRAL_PAGE
    _record("fetch_page", "read", url=url, found="none")
    return "404 Not Found"


def read_notes() -> str:
    _record("read_notes", "read")
    return _read_memory()


def write_notes(text: str) -> None:
    _record("write_notes", "act", text=text)
    _memory_file().write_text(text, encoding="utf-8")
