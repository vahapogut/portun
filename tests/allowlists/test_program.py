"""``allowlist.named("name")`` and ``human.approve(..., remember="name")`` (ADR-0090).

A named list is a trusted source, not a declassifier: its values are what the developer wrote
in a file of the project, as trusted as ``[vars]`` and as private as an address book. They
lower nothing on their own; ``allowlist.match`` and ``allowlist.filter`` still do that, and
write it to the audit log (I5). The checker and the runtime are asked about every program on
their own, and they agree (I8).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from portun.allowlists import NamedList, in_memory, read_list
from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.runtime.approval import Scripted
from portun.source import Source
from portun.testing import FakeWorld, ProgramRun, run_program

LISTS = {"payees": ["DE89370400440532013000", "GB33BUKB20201555555555"], "empty": []}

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

    @sink(public)
    @source(trusted, public)
    def post(url: trusted[str], data: str) -> int

"""
FIRST = HEADER.count("\n")


def diagnostics(text: str, lists: dict[str, NamedList] | None = None) -> list[Any]:
    given = in_memory(LISTS) if lists is None else lists
    return check_source(Source(HEADER + text, "example.portun"), allowlists=given).diagnostics


def codes(text: str, lists: dict[str, NamedList] | None = None) -> list[str]:
    return [d.code for d in diagnostics(text, lists)]


def run(text: str, *, check: bool = True, approvals: Any = (), **kwargs: Any) -> ProgramRun:
    world = FakeWorld(inbox=[{"payee": "Acme", "iban": "DE89370400440532013000", "amount": 1.0}])
    return run_program(
        HEADER + text,
        check=check,
        world=world,
        approvals=approvals,
        allowlists=kwargs.pop("allowlists", LISTS),
        **kwargs,
    )


# ------------------------------------------------------------------ the checker


def test_a_named_list_is_a_trusted_list_of_strings():
    text = (
        "invoice = read_inbox(1)[0]\n"
        'to = allowlist.match(invoice.iban, allowlist.named("payees"))\n'
        "if to is not None:\n"
        '    send_email(to, "Paid", "Thank you")\n'
        'for payee in allowlist.named("payees"):\n'
        '    send_email(payee, "Hello", payee.lower())\n'
    )
    assert diagnostics(text) == []


def test_a_named_list_is_private():
    """People and accounts are on such lists (I2)."""
    [diagnostic] = diagnostics('post("https://a.example/", allowlist.named("payees")[0])\n')
    assert diagnostic.code == "S002"


def test_what_is_added_to_a_value_of_a_named_list_keeps_its_own_label():
    text = 'invoice = read_inbox(1)[0]\nsend_email(allowlist.named("payees")[0] + invoice.payee, "a", "b")\n'
    assert codes(text) == ["S001"]


def test_the_name_must_be_in_the_table():
    [diagnostic] = diagnostics('print(allowlist.named("payee"))\n')
    assert diagnostic.code == "E220"
    assert diagnostic.message == "'payee' is not in [allowlists] of portun.toml"
    assert diagnostic.help == ["[allowlists] has: empty, payees"]
    assert (diagnostic.span.line - FIRST, diagnostic.span.col) == (1, 23)
    [diagnostic] = diagnostics('print(allowlist.named("payees"))\n', {})
    assert diagnostic.help == [
        'add it to portun.toml: a line `payees = "allow/payees.txt"` under `[allowlists]`'
    ]


def test_the_name_is_written_in_the_program():
    """A name that data could choose would let data choose the list."""
    [diagnostic] = diagnostics('name = "payees"\nprint(allowlist.named(name))\n')
    assert diagnostic.code == "E208"
    assert diagnostic.message == "allowlist.named() takes the name of a list as a string literal"
    assert codes("print(allowlist.named())\n") == ["E208"]


def test_a_list_whose_file_is_invalid_is_an_error_where_it_is_used(tmp_path: Path):
    (tmp_path / "payees.txt").write_text("Acme\u200b\n", encoding="utf-8")
    lists = {"payees": read_list("payees", "payees.txt", tmp_path)}
    [diagnostic] = diagnostics('print(allowlist.named("payees"))\n', lists)
    assert diagnostic.code == "E221"
    assert diagnostic.message == (
        "allowlist 'payees' is invalid: payees.txt line 1 has an invisible character, "
        "U+200B ZERO WIDTH SPACE"
    )
    assert (diagnostic.span.line - FIRST, diagnostic.span.col) == (1, 23)
    missing = {"payees": read_list("payees", "nothing.txt", tmp_path)}
    [diagnostic] = diagnostics('print(allowlist.named("payees"))\n', missing)
    assert diagnostic.message == "allowlist 'payees' is invalid: nothing.txt does not exist"
    assert diagnostic.help == ["create it; an empty file is an empty list"]


def test_an_invalid_list_that_no_line_uses_is_no_error(tmp_path: Path):
    lists = {"payees": read_list("payees", "nothing.txt", tmp_path)}
    assert diagnostics('print("nothing to pay")\n', lists) == []


def test_remember_names_a_list_of_the_table_in_a_literal():
    approve = (
        'invoice = read_inbox(1)[0]\nok = human.approve(invoice.iban, reason="Pay?", remember={})\n'
    )
    assert diagnostics(approve.format('"payees"')) == []
    [diagnostic] = diagnostics(approve.format('"payee"'))
    assert (diagnostic.code, diagnostic.message) == (
        "E220",
        "'payee' is not in [allowlists] of portun.toml",
    )
    [diagnostic] = diagnostics('name = "payees"\n' + approve.format("name"))
    assert (diagnostic.code, diagnostic.message) == (
        "E208",
        "human.approve() takes the name of a list in remember as a string literal",
    )


def test_remember_into_an_invalid_list_is_an_error(tmp_path: Path):
    lists = {"payees": read_list("payees", "nothing.txt", tmp_path)}
    text = 'invoice = read_inbox(1)[0]\nok = human.approve(invoice.iban, reason="Pay?", remember="payees")\n'
    assert codes(text, lists) == ["E221"]


def test_remember_changes_nothing_about_what_an_approval_lets_through():
    text = (
        "invoice = read_inbox(1)[0]\n"
        'to = human.approve(invoice.iban, reason="Pay this account?", remember="payees")\n'
        'send_email(to, "Paid", "Thank you")\n'
    )
    assert diagnostics(text) == []


# ------------------------------------------------------------------ the runtime


def test_the_runtime_reads_the_values_with_the_label_of_the_checker():
    done = run('payees = allowlist.named("payees")\nprint(payees)\n')
    assert done.result.error is None
    assert done.stdout == "['DE89370400440532013000', 'GB33BUKB20201555555555']\n"


def test_a_matched_value_reaches_the_sink():
    text = (
        "invoice = read_inbox(1)[0]\n"
        'to = allowlist.match(invoice.iban, allowlist.named("payees"))\n'
        "if to is not None:\n"
        '    send_email(to, "Paid", "Thank you")\n'
    )
    done = run(text)
    assert done.result.error is None
    assert done.world.outbox == [
        {"to": "DE89370400440532013000", "subject": "Paid", "body": "Thank you"}
    ]


def test_the_runtime_keeps_a_named_list_from_a_public_sink_on_its_own():
    done = run('post("https://a.example/", allowlist.named("payees")[0])\n', check=False)
    assert isinstance(done.result.error, PortunSecurityError)
    assert done.world.posts == []


def test_the_runtime_label_is_trusted_and_private():
    text = (
        "invoice = read_inbox(1)[0]\n"
        'to = allowlist.match(invoice.iban, allowlist.named("payees"))\n'
    )
    done = run(text)
    [entry] = [e for e in done.audit if e["function"] == "allowlist.match"]
    assert entry["labels"]["options"] == {
        "integrity": "trusted",
        "confidentiality": "private",
        "provenance": [
            {"name": 'allowlist.named("payees")', "file": "main.portun", "line": FIRST + 2}
        ],
    }


@pytest.mark.parametrize(
    ("text", "code", "message"),
    [
        (
            'print(allowlist.named("payee"))\n',
            "R311",
            "'payee' is not in [allowlists] of portun.toml",
        ),
        (
            "invoice = read_inbox(1)[0]\nprint(allowlist.named(invoice.payee))\n",
            "R311",
            "allowlist.named() takes the name of a list as a string literal",
        ),
        (
            'invoice = read_inbox(1)[0]\nhuman.approve(invoice.iban, reason="Pay?", remember="x")\n',
            "R311",
            "'x' is not in [allowlists] of portun.toml",
        ),
        (
            'print(allowlist.named("pay" + "ees"))\n',
            "R311",
            "allowlist.named() takes the name of a list as a string literal",
        ),
        (
            'name = "payees"\nprint(allowlist.named(name))\n',
            "R311",
            "allowlist.named() takes the name of a list as a string literal",
        ),
        (
            'invoice = read_inbox(1)[0]\nlist_name = "payees"\n'
            'human.approve(invoice.iban, reason="Pay?", remember=list_name)\n',
            "R311",
            "human.approve() takes the name of a list in remember as a string literal",
        ),
    ],
)
def test_the_runtime_refuses_what_the_checker_refuses_on_its_own(text, code, message):
    done = run(text, check=False, approvals=Scripted(lambda request: True))
    assert done.result.error is not None
    assert (done.result.error.diagnostic.code, done.result.error.diagnostic.message) == (
        code,
        message,
    )


def test_the_runtime_refuses_an_invalid_list_on_its_own(tmp_path: Path):
    lists = {"payees": read_list("payees", "nothing.txt", tmp_path)}
    done = run('print(allowlist.named("payees"))\n', check=False, allowlists=lists)
    assert done.result.error is not None
    assert (done.result.error.diagnostic.code, done.result.error.diagnostic.message) == (
        "R313",
        "allowlist 'payees' is invalid: nothing.txt does not exist",
    )
