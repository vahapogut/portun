"""Records at run time, and the placeholders for extern and LLM calls (ADR-0033, ADR-0042)."""

from __future__ import annotations

import io

import pytest

from portun.driver import run_source
from portun.source import Source

ROUTE = """record Route:
    to: str
    subject: str

"""


def run(text: str) -> tuple[str, list[tuple[str, str]]]:
    out = io.StringIO()
    result = run_source(Source(text, path="t.portun"), stdout=out)
    assert result.executed, [d.message for d in result.diagnostics]
    return out.getvalue(), [(d.code, d.message) for d in result.diagnostics]


def output(text: str) -> str:
    out, diagnostics = run(text)
    assert diagnostics == []
    return out


def test_construct_print_and_read_fields():
    assert output(
        ROUTE + 'r = Route(to="a@example.com", subject="Hi")\nprint(r)\nprint(r.to, r.subject)\n'
    ) == ("Route(to='a@example.com', subject='Hi')\na@example.com Hi\n")


def test_fields_are_kept_in_declaration_order():
    assert output(ROUTE + 'print(Route(subject="s", to="t"))\n') == "Route(to='t', subject='s')\n"


def test_assign_and_augment_fields():
    text = ROUTE + 'r = Route(to="a", subject="Hi")\nr.to = "b"\nr.subject += "!"\nprint(r)\n'
    assert output(text) == "Route(to='b', subject='Hi!')\n"


def test_records_have_value_semantics():
    text = ROUTE + (
        'a = Route(to="a", subject="s")\n'
        "b = a\n"
        'b.to = "changed"\n'
        "items = [a]\n"
        'items[0].subject = "other"\n'
        "def touch(route):\n"
        '    route.to = "inside"\n'
        "    return route\n"
        "c = touch(a)\n"
        "print(a.to, a.subject, b.to, items[0].subject, c.to)\n"
    )
    assert output(text) == "a s changed other inside\n"


def test_records_compare_by_value_and_nest():
    text = (
        ROUTE
        + "record Letter:\n    route: Route\n    lines: list[str]\n\n"
        + 'x = Letter(route=Route(to="a", subject="s"), lines=["hi"])\n'
        + "y = x\n"
        + 'y.lines.append("bye")\n'
        + 'print(x == Letter(route=Route(to="a", subject="s"), lines=["hi"]), x == y)\n'
        + "print(y)\n"
    )
    assert output(text) == (
        "True False\nLetter(route=Route(to='a', subject='s'), lines=['hi', 'bye'])\n"
    )


def test_records_cannot_be_dictionary_keys():
    _, diagnostics = run(ROUTE + 'd = {Route(to="a", subject="s"): 1}\n')
    assert diagnostics == [("R303", "a Route cannot be used as a dictionary key")]


def test_records_have_no_methods_or_items():
    _, diagnostics = run(ROUTE + 'r = Route(to="a", subject="s")\nprint(r[0])\n')
    assert diagnostics[0][0] == "R303"


EXTERN = """extern python "office.mail":
    @source(trusted, public)
    def count_unread() -> int

"""


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            EXTERN + "print(count_unread())\n",
            "calling extern function 'count_unread' is not supported yet",
        ),
        (
            'print(llm.ask("hi"))\n',
            "calling `llm.ask` needs an LLM, and none is configured for this run",
        ),
        (
            'print(llm.extract("hi", Route))\n',
            "calling `llm.extract` needs an LLM, and none is configured for this run",
        ),
    ],
)
def test_extern_and_llm_calls_stop_the_program(text, message):
    out, diagnostics = run(ROUTE + 'print("before")\n' + text)
    assert out == "before\n"
    assert diagnostics == [("R313", message)]


def test_declassifiers_run_and_approvals_are_denied_by_default():
    text = 'print(allowlist.match("a", ["b", "a"]))\nx = human.approve("a", reason="r")\n'
    out, diagnostics = run(text)
    assert out == "a\n"
    assert diagnostics == [("R314", "approval denied")]
