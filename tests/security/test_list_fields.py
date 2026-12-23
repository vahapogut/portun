"""Direct row authority and differential tests using only observable effects."""

from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from portun.driver import check_source, run_source
from portun.runtime.context import Services
from portun.source import Source
from portun.testing import check_plan, run_unchecked

HERE = Path(__file__).parent
GOOD = (HERE / "accept/fields/rows.portun").read_text()
BAD = (HERE / "reject/fields/rows.portun").read_text()
HEADER = GOOD.split("for t in tickets()")[0]


class Shop:
    def __init__(self, bodies):
        self.bodies = bodies
        self.calls = []

    def resolve(self, module, name):
        if name == "tickets":
            return lambda key: [{"order_id": str(i), "body": v} for i, v in enumerate(self.bodies)]
        if name == "receipt":
            return lambda order: order
        if name == "index":
            return lambda: 0
        return lambda **kwargs: self.calls.append((name, kwargs))


def run(text, runner, bodies=("B", "A")):
    shop = Shop(bodies)
    result = runner(Source(text), services=Services(externs=shop))
    return [d.code for d in result.diagnostics], shop.calls


@pytest.mark.parametrize("runner", [run_source, run_unchecked])
def test_direct(runner):
    for program in (GOOD, GOOD.replace("for t in tickets():", "rows = tickets()\nfor t in rows:")):
        assert run(program, runner) == (
            [],
            [("refund", {"order": "0"}), ("refund", {"order": "1"})],
        )
    assert run(BAD, runner) == (["S001"], [])
    codes, calls = run(
        HEADER.replace("untrusted, public", "untrusted, private").replace(
            "@sink(public)", "@sink(public, allow_untrusted_control=True)"
        )
        + "for t in tickets():\n    publish(t.order_id)",
        runner,
    )
    assert "S002" in codes
    assert not calls


@pytest.mark.parametrize(
    "body",
    [
        "for t in tickets():\n    if t.body:\n        refund(t.order_id)",
        'x = "ok"\nfor t in tickets():\n    x = t.order_id\n    if t.body:\n        break\nrefund(x)',
        "for t in tickets():\n    if not t.body:\n        continue\n    refund(t.order_id)",
        "for t in tickets():\n    t.order_id = t.body\n    refund(t.order_id)",
        "for t in tickets():\n    t.order_id = tickets()[1].body\n    refund(t.order_id)",
        "for t in tickets(tickets()[0].body):\n    refund(t.order_id)",
        "refund(tickets()[0].order_id)",
        "refund([t.order_id for t in tickets()][0])",
        "for t in tickets():\n    send(t.order_id)",
        "refund(tickets()[index()].order_id)",
        "refund([t.order_id for t in tickets() if t.body][0])",
        "refund([t for t in tickets()][0].order_id)",
        "for t in sorted(tickets(), key=str):\n    refund(t.order_id)",
        "for t in tickets()[:]:\n    refund(t.order_id)",
        "for i,t in enumerate(tickets()):\n    refund(t.order_id)",
        "for t,u in zip(tickets(),tickets()):\n    refund(t.order_id)",
        'for t in {"key":tickets()}["key"]:\n    refund(t.order_id)',
        "for t in [tickets()][0]:\n    refund(t.order_id)",
        "xs=tickets()\nxs.append(tickets()[0])\nfor t in xs:\n    refund(t.order_id)",
        "xs=tickets()\nxs[0]=tickets()[1]\nfor t in xs:\n    refund(t.order_id)",
    ],
)
def test_no_authority(body):
    for runner in (run_source, run_unchecked):
        codes, calls = run(HEADER + body, runner)
        assert set(codes) & {"S001", "S003"}
        assert not calls, (body, codes, calls)


def test_list_choice():
    body = 'for t in tickets():\n    a = allowlist.match(t.body, ["B"])\n    refund(f"{a}{a}")'
    for runner in (run_source, run_unchecked):
        codes, calls = run(HEADER + body, runner)
        assert "S016" in codes
        assert not calls


def test_plan():
    result = check_plan(
        "for t in tickets():\n    send(t.order_id)", "send the tickets", tools=HEADER
    )
    assert "S022" in [d.code for d in result.errors]


@settings(max_examples=200, deadline=None)
@given(
    st.lists(
        st.sampled_from(
            [
                "x = t.order_id",
                "x = t.body",
                'x = "left" if t.body else "right"',
                'if t.body:\n    refund("fixed")',
                'if t.body:\n    send("fixed")',
                "t.order_id = x",
                "t.body = x",
                "if t.body:\n    x = t.order_id",
                "if t.body:\n    break",
                "if t.body:\n    continue",
                "if t.order_id:\n    refund(t.order_id)",
                "refund(x)",
                "refund(t.order_id)",
                "x += t.order_id",
            ]
        ),
        min_size=1,
        max_size=7,
    ),
    st.booleans(),
    st.lists(st.sampled_from(["", "ATTACK-A", "ATTACK-B"]), min_size=3, max_size=3),
)
@example(['x = "left" if t.body else "right"', "refund(x)"], False, ["", "ATTACK-A", ""])
def test_observable_calls(statements, after, bodies):
    # Literal markers record the loop turn and static site independently of labels.
    text = (
        HEADER
        + """    @sink(local)
    def turn() -> None
    @sink(local)
    def site(tag: str) -> None
x = "start"
send(x)
for t in tickets():
    turn()
"""
    )
    for i, statement in enumerate(statements):
        for line in statement.splitlines():
            if "refund(" in line:
                indent = line[: len(line) - len(line.lstrip())]
                text += f'    {indent}site("{i}")\n'
            text += "    " + line + "\n"
    text += "send(x)\n" if after else 'send("end")\n'
    if check_source(Source(text)).errors:
        return

    def trace(inputs):
        codes, calls = run(text, run_unchecked, inputs)
        assert not codes, text
        strict = []
        allowed = {}
        turn = 0
        site = None
        for name, args in calls:
            if name == "turn":
                turn += 1
            elif name == "site":
                site = args["tag"]
            else:
                assert "ATTACK" not in str(args), text
                if name == "send":
                    strict.append((name, args))
                else:
                    assert name == "refund"
                    assert site is not None
                    assert (turn, site) not in allowed
                    allowed[turn, site] = args
                    site = None
        return strict, allowed

    strict_a, a = trace(bodies)
    strict_b, b = trace(["" if value else "ATTACK-C" for value in bodies])
    assert strict_a == strict_b, text
    for key in a.keys() & b.keys():
        assert a[key] == b[key], text


@pytest.mark.parametrize(
    "body",
    [
        'x = "start"\nfor t in tickets():\n    if not t.body:\n        break\n    refund(x)',
        'for t in tickets():\n    if t.body:\n        refund("fixed")',
    ],
)
def test_permitted_constant(body):
    for runner in (run_source, run_unchecked):
        codes, calls = run(HEADER + body, runner)
        assert not codes
        assert len(calls) == 2


def test_conditional_id():
    text = HEADER + "for t in tickets():\n    if t.body:\n        refund(t.order_id)"
    for runner in (run_source, run_unchecked):
        assert run(text, runner) == (["S001"], [])


@pytest.mark.parametrize(
    "body",
    [
        'for t in tickets():\n    if "refund" in t.body:\n        note(t.body)',
        'for t in tickets():\n    if t.body == "":\n        continue\n    note(f"ticket {t.order_id}: {t.body}")',
        'n = 0\nfor t in tickets():\n    if "refund" in t.body:\n        n += 1\nif n > 0:\n    note(f"{n} refund requests")',
    ],
)
def test_permitted_notes(body):
    text = HEADER + "    @sink(local)\n    def note(s: str) -> None\n" + body
    for runner in (run_source, run_unchecked):
        codes, calls = run(text, runner, ("refund", ""))
        assert not codes
        assert len(calls) == 1
        strict = text.replace("@sink(local)", "@sink(local, allow_untrusted_control=False)")
        assert "S003" in run(strict, runner, ("refund", ""))[0]
