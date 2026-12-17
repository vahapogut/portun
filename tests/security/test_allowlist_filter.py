"""``allowlist.filter(values, options, limit=N)`` (ADR-0079): the options that an untrusted
list names, in the order of the options, at most ``limit`` of them.

It gives untrusted data what a loop of ``limit`` calls of ``allowlist.match`` gives it, and
no more: a subset of the options. It cannot choose an order, a repeat or a value outside
the options, and a value put together from the result is refused where a trusted value is
required (``S016``). Every program is judged by the checker and by the runtime on its own
(invariant I8).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source
from portun.testing import FakeWorld, ProgramRun, run_program

HEADER = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "world":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @source(untrusted, public)
    @sink(external)
    def fetch(url: dest[str]) -> str

    @source(trusted, private)
    def my_contacts() -> list[str]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

    @sink(external)
    def send_all(to: dest[list[str]], body: str) -> None

    @sink(public)
    def post_comment(issue_id: int, text: str) -> None

DESKS = ["a@example.com", "b@example.com", "c@example.com", "d@example.com"]
named = fetch("https://example.com/names").split()
"""
FIRST = HEADER.count("\n")
NAMES = "c@example.com mallory@evil.example a@example.com c@example.com d@example.com"


class World(FakeWorld):
    def __init__(self, names: str = NAMES, **kwargs: Any) -> None:
        super().__init__(pages={"https://example.com/names": names}, **kwargs)
        self.bulk: list[list[str]] = []

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        if name == "send_all":
            return lambda to, body: self.bulk.append(list(to))
        return super().resolve(module, name)


def diagnostics(body: str) -> list[tuple[str, int]]:
    result = check_source(Source(HEADER + body, path="main.portun"))
    return [(d.code, d.span.line - FIRST) for d in result.diagnostics]


def run(body: str, *, check: bool = True, fake: World | None = None, **options) -> ProgramRun:
    return run_program(HEADER + body, check=check, world=fake or World(), **options)


def stopped(outcome: ProgramRun) -> str:
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError), error
    return error.diagnostic.code


def printed(body: str, names: str = NAMES) -> str:
    outcome = run(body, fake=World(names))
    assert outcome.result.error is None, outcome.result.error
    assert outcome.result.diagnostics == []
    return outcome.stdout


# --------------------------------------------------------------------------- the result


def test_the_result_is_the_named_options_in_the_order_of_the_options():
    assert printed("print(allowlist.filter(named, DESKS, limit=3))\n") == (
        "['a@example.com', 'c@example.com', 'd@example.com']\n"
    )


def test_at_most_limit_options_the_first_in_the_order_of_the_options():
    assert printed("print(allowlist.filter(named, DESKS, limit=2))\n") == (
        "['a@example.com', 'c@example.com']\n"
    )
    assert printed("print(allowlist.filter(named, DESKS, limit=1))\n") == "['a@example.com']\n"
    assert printed("print(allowlist.filter(named, DESKS, limit=99))\n") == (
        "['a@example.com', 'c@example.com', 'd@example.com']\n"
    )


def test_the_order_and_the_repeats_of_the_untrusted_list_change_nothing():
    program = "print(allowlist.filter(named, DESKS, limit=3))\n"
    one = printed(program, "d@example.com a@example.com x c@example.com")
    two = printed(
        program, "c@example.com c@example.com y d@example.com a@example.com a@example.com"
    )
    assert one == two == "['a@example.com', 'c@example.com', 'd@example.com']\n"


def test_an_option_that_is_written_twice_comes_back_once():
    assert printed('print(allowlist.filter(named, ["x", "y", "x"], limit=5))\n', "x x y") == (
        "['x', 'y']\n"
    )


def test_nothing_named_is_an_empty_list_and_equality_is_exact():
    assert printed("print(allowlist.filter(named, DESKS, limit=3))\n", "A@EXAMPLE.COM a") == "[]\n"
    assert printed("print(allowlist.filter([], DESKS, limit=3))\n") == "[]\n"


def test_the_options_are_not_changed_and_the_result_is_a_copy():
    body = (
        "picks = allowlist.filter(named, DESKS, limit=2)\n"
        'picks.append("x")\nprint(len(DESKS))\nprint(len(picks))\n'
    )
    assert printed(body) == "4\n3\n"


# --------------------------------------------------------------------------- limit


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ("allowlist.filter(named, DESKS)", "allowlist.filter() missing required argument 'limit'"),
        (
            "allowlist.filter(named, DESKS, 3)",
            "allowlist.filter() takes `limit` by keyword: limit=3",
        ),
        (
            "allowlist.filter(named, DESKS, limit=0)",
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
        (
            "allowlist.filter(named, DESKS, limit=-2)",
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
        (
            "allowlist.filter(named, DESKS, limit=2.5)",
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
        (
            "allowlist.filter(named, DESKS, limit=True)",
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
        (
            'allowlist.filter(named, DESKS, limit="3")',
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
        (
            "allowlist.filter(named, DESKS, limit=None)",
            "the limit of allowlist.filter() must be a whole number, 1 or more",
        ),
    ],
)
def test_a_call_without_a_limit_that_the_program_wrote_is_an_error(call, message):
    result = check_source(Source(HEADER + f"print({call})\n", path="main.portun"))
    assert [(d.code, d.message) for d in result.diagnostics] == [("E208", message)]
    outcome = run(f"print({call})\n", check=False)
    assert outcome.result.error is not None
    assert outcome.stdout == ""
    assert outcome.result.error.diagnostic.code in ("R311", "R303")


@pytest.mark.parametrize("limit", ["0", "MANY - 5", "2.0", "True", "None", '"3"'])
def test_a_computed_limit_that_is_not_a_whole_number_of_one_or_more_stops_the_run(limit):
    outcome = run(
        f"MANY = 5\nlimit = {limit}\nprint(allowlist.filter(named, DESKS, limit=limit))\n"
    )
    error = outcome.result.error
    assert error is not None
    assert error.diagnostic.code == "R303"
    assert error.diagnostic.message.startswith(
        "the limit of allowlist.filter() must be a whole number, 1 or more, not "
    )


def test_a_limit_from_a_constant_is_fine():
    assert printed("MOST = 2\nprint(allowlist.filter(named, DESKS, limit=MOST))\n") == (
        "['a@example.com', 'c@example.com']\n"
    )


UNTRUSTED_LIMIT = "print(allowlist.filter(named, DESKS, limit=len(named)))\n"


def test_untrusted_data_cannot_set_the_limit():
    result = check_source(Source(HEADER + UNTRUSTED_LIMIT, path="main.portun"))
    (diagnostic,) = result.diagnostics
    assert (diagnostic.code, diagnostic.span.line - FIRST) == ("S012", 1)
    assert diagnostic.message == "allowlist limit is not trusted"
    assert diagnostic.label == "the limit must be trusted"
    assert diagnostic.help == ["write the limit in the program: limit=3"]
    outcome = run(UNTRUSTED_LIMIT, check=False)
    assert stopped(outcome) == "S012"
    assert outcome.result.error.diagnostic.message == "allowlist limit is not trusted"
    assert outcome.stdout == ""
    blocked = outcome.audit[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"], blocked["function"]) == (
        "declassify",
        "blocked",
        "S012",
        "allowlist.filter",
    )


UNTRUSTED_OPTIONS = "print(allowlist.filter(named, named, limit=3))\n"


def test_the_options_must_be_trusted_as_for_a_match():
    result = check_source(Source(HEADER + UNTRUSTED_OPTIONS, path="main.portun"))
    (diagnostic,) = result.diagnostics
    assert (diagnostic.code, diagnostic.message) == ("S012", "allowlist options are not trusted")
    assert stopped(run(UNTRUSTED_OPTIONS, check=False)) == "S012"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (
            'allowlist.filter("abc", DESKS, limit=3)',
            "allowlist.filter() values must be a list, not str",
        ),
        (
            "allowlist.filter(named, 5, limit=3)",
            "allowlist.filter() options must be a list, not int",
        ),
    ],
)
def test_values_and_options_are_lists(call, message):
    outcome = run(f"print({call})\n")
    assert outcome.result.error.diagnostic.code == "R303"
    assert outcome.result.error.diagnostic.message == message


# --------------------------------------------------------------------------- what it is for

LOOP = """\
for desk in allowlist.filter(named, DESKS, limit=2):
    send_email(desk, "s", "b")
"""


def test_a_loop_over_the_result_may_call_a_sink_without_allow_untrusted_control():
    """I3 is unchanged: the loop is controlled by picks, as `if to is not None` after a
    match is, and each destination is one pick."""
    assert diagnostics(LOOP) == []
    outcome = run(LOOP)
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == ["a@example.com", "c@example.com"]
    unchecked = run(LOOP, check=False)
    assert unchecked.result.error is None
    assert len(unchecked.world.outbox) == 2


ONE_BY_ONE = {
    "kept in a variable first": """\
picks = allowlist.filter(named, DESKS, limit=2)
for desk in picks:
    send_email(desk, "s", "b")
""",
    "the first one": """\
picks = allowlist.filter(named, DESKS, limit=2)
if len(picks) > 0:
    send_email(picks[0], "s", "b")
""",
    "in a comprehension": """\
picks = allowlist.filter(named, DESKS, limit=2)
sent = [send_email(desk, "s", "b") for desk in picks]
""",
    "through a function": """\
def tell(desk: str) -> None:
    send_email(desk, "s", "b")

for desk in allowlist.filter(named, DESKS, limit=2):
    tell(desk)
""",
}


@pytest.mark.parametrize("name", ONE_BY_ONE)
def test_each_element_is_one_pick(name):
    assert diagnostics(ONE_BY_ONE[name]) == []
    for check in (True, False):
        outcome = run(ONE_BY_ONE[name], check=check)
        assert outcome.result.error is None, outcome.result.error
        assert outcome.world.outbox[0]["to"] == "a@example.com"


PUT_TOGETHER = {
    "joined": 'send_email(",".join(allowlist.filter(named, DESKS, limit=3)), "s", "b")\n',
    "two elements in one value": (
        "picks = allowlist.filter(named, DESKS, limit=3)\n"
        'send_email(f"{picks[0]},{picks[1]}", "s", "b")\n'
    ),
    "the whole list": 'send_all(allowlist.filter(named, DESKS, limit=3), "b")\n',
    "the list kept in a variable": (
        'picks = allowlist.filter(named, DESKS, limit=3)\nsend_all(picks, "b")\n'
    ),
    "a slice": ('picks = allowlist.filter(named, DESKS, limit=3)\nsend_all(picks[:2], "b")\n'),
    "collected in a loop": (
        'out = ""\n'
        "for desk in allowlist.filter(named, DESKS, limit=3):\n"
        '    out = out + desk + ","\n'
        'send_email(out, "s", "b")\n'
    ),
    "the count selects a constant": (
        'picks = allowlist.filter(named, DESKS, limit=3)\nsend_email(DESKS[len(picks)], "s", "b")\n'
    ),
    "an element chosen by another pick": (
        "picks = allowlist.filter(named, DESKS, limit=3)\n"
        "at = allowlist.match(len(named) - 4, [0, 1, 2])\n"
        "if at is not None and len(picks) > 2:\n"
        '    send_email(picks[at], "s", "b")\n'
    ),
    "the last element after a sort": (
        "picks = sorted(allowlist.filter(named, DESKS, limit=3))\n"
        "for desk in picks:\n"
        '    send_email(desk, "s", "b")\n'
    ),
}


@pytest.mark.parametrize("name", PUT_TOGETHER)
def test_a_value_put_together_from_the_result_is_refused(name):
    program = PUT_TOGETHER[name]
    assert diagnostics(program) == [("S016", program.count("\n"))]
    fake = World()
    outcome = run(program, check=False, fake=fake)
    assert stopped(outcome) == "S016"
    assert fake.outbox == []
    assert fake.bulk == []


def test_a_trusted_list_filtered_by_trusted_values_is_not_a_pick():
    body = 'send_all(allowlist.filter(["a@example.com", "zzz"], DESKS, limit=3), "b")\n'
    assert diagnostics(body) == []
    fake = World()
    assert run(body, fake=fake).result.error is None
    assert fake.bulk == [["a@example.com"]]


# --------------------------------------------------------------------------- privacy

PRIVATE_VALUES = """\
senders = [email.sender for email in read_inbox(5)]
for desk in allowlist.filter(senders, DESKS, limit=2):
    post_comment(1, desk)
"""
PRIVATE_OPTIONS = """\
for contact in allowlist.filter(named, my_contacts(), limit=2):
    post_comment(1, contact)
"""
PUBLIC = """\
for desk in allowlist.filter(named, DESKS, limit=2):
    post_comment(1, desk)
"""


@pytest.mark.parametrize("program", [PRIVATE_VALUES, PRIVATE_OPTIONS])
def test_the_result_is_as_private_as_the_values_and_the_options(program):
    """Which options came back says something about the values, and the options themselves
    may be private: neither reaches a public sink."""
    assert [code for code, _ in diagnostics(program)] == ["S002", "S002"]
    fake = World(
        inbox=[{"sender": "a@example.com", "subject": "s", "body": "b"}],
        contacts=["a@example.com", "c@example.com"],
    )
    outcome = run(program, check=False, fake=fake)
    assert stopped(outcome) == "S002"
    assert fake.comments == []


def test_public_values_and_public_options_give_a_public_result():
    assert diagnostics(PUBLIC) == []
    outcome = run(PUBLIC)
    assert outcome.result.error is None
    assert [c["text"] for c in outcome.world.comments] == ["a@example.com", "c@example.com"]


# --------------------------------------------------------------------------- the audit log


def entries(outcome: ProgramRun) -> list[dict[str, Any]]:
    return [entry for entry in outcome.audit if entry["function"] == "allowlist.filter"]


def test_one_entry_per_call_with_the_options_that_came_back_in_full():
    long = "a-very-long-address-that-a-preview-would-cut-short@example.com"
    body = f'print(len(allowlist.filter(named, ["{long}", "b", "c@example.com"], limit=5)))\n'
    outcome = run(body, fake=World(f"{long} zzz c@example.com yyy yyy"))
    assert outcome.stdout == "2\n"
    (entry,) = entries(outcome)
    assert (entry["event"], entry["decision"]) == ("declassify", "allowed")
    assert entry["picked"] == [repr(long), repr("c@example.com")]
    assert entry["count"] == 2
    assert entry["unmatched"] == 3
    assert entry["limit"] == 5
    assert entry["output_label"]["choice"] == "several"
    assert entry["output_label"]["integrity"] == "trusted"
    assert "zzz" not in repr(entry)
    assert "yyy" not in repr(entry)


def test_the_count_is_the_length_of_the_result_and_what_the_limit_cut_is_counted():
    outcome = run("print(len(allowlist.filter(named, DESKS, limit=2)))\n")
    (entry,) = entries(outcome)
    assert outcome.stdout == "2\n"
    assert (entry["count"], len(entry["picked"]), entry["over_limit"]) == (2, 2, 1)
    assert entry["unmatched"] == 1


def test_an_empty_result_is_an_entry_too():
    outcome = run("print(allowlist.filter(named, DESKS, limit=2))\n", fake=World("x y"))
    (entry,) = entries(outcome)
    assert (entry["picked"], entry["count"], entry["unmatched"], entry["over_limit"]) == (
        [],
        0,
        2,
        0,
    )


def test_a_loop_of_three_is_one_entry_not_one_per_position():
    outcome = run(LOOP)
    assert len(entries(outcome)) == 1
    assert [e["function"] for e in outcome.audit].count("send_email") == 2
