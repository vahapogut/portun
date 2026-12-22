"""Field authority, selection, conservative fallback and checker/runtime parity."""

from pathlib import Path
import pytest
from hypothesis import given, settings, strategies as st
from portun.driver import check_source, run_source
from portun.runtime.context import Services
from portun.runtime.approval import Scripted
from portun.runtime.llm import ScriptedLLM
from portun.source import Source
from portun.testing import check_plan, run_unchecked

HERE = Path(__file__).parent
GOOD = (HERE / "accept/fields/ticket.portun").read_text()
BAD = (HERE / "reject/fields/body.portun").read_text()
HEADER = GOOD.split("t = ticket()")[0]
START = HEADER + "t = ticket()\n"


class Shop:
    def resolve(self, module, name):
        if name == "ticket":
            return lambda key: {"order_id": "A", "body": "B", "secret": "C"}
        if name == "index":
            return lambda: 0
        return lambda **kwargs: None


def services():
    return Services(
        externs=Shop(), approvals=Scripted(lambda _: True), llm=ScriptedLLM(lambda _: "B")
    )


def check_both(program, code=None):
    for run in (run_source, run_unchecked):
        result = run(Source(program), services=services())
        assert [d.code for d in result.diagnostics] == ([code] if code else []), (
            program,
            result.diagnostics,
        )
        if code and run == run_source:
            assert not result.executed


def test_programs():
    check_both(GOOD)
    check_both(BAD, "S001")
    check_both(START.replace("untrusted, public", "untrusted, private") + "refund(t.order_id)")
    check_both(
        START.replace("untrusted, public", "untrusted, private") + "publish(t.order_id)", "S002"
    )


@pytest.mark.parametrize(
    "body",
    [
        "t.order_id = t.body\nrefund(t.order_id)",
        "t.order_id += t.body\nsend(t.order_id)",
        'if t.body:\n    t.order_id = "A"\nsend(t.order_id)',
        'if not t.body:\n    t.order_id = "A"\nsend(t.order_id)',
        "if t.body:\n    t = ticket()\nsend(t.order_id)",
        "v = t if t.body else ticket()\nsend(v.order_id)",
        "send(ticket(t.body).order_id)",
        "send([t][index()].order_id)",
        'send({"a":t}["a"].order_id)',
        "send([x for x in [t]][0].order_id)",
        "v = t\nv.order_id = t.body\nsend(v.order_id)",
        "a = b = t\na.order_id = a.body\nsend(a.order_id)",
        "def bad(x):\n    x.order_id = x.body\n    return x\nsend(bad(t).order_id)",
        "for i in range(2):\n    t.order_id = t.body\nsend(t.order_id)",
        'for i in [t.body]:\n    t.order_id = "A"\nsend(t.order_id)',
        'send(Ticket(order_id=t.body,body="ok",secret="s").order_id)',
        "send(str(t))",
        'send(f"{t}")',
        "send(llm.ask(str(t)))",
        "send(str(t == ticket()))",
        "send(llm.ask(t.body))",
        "send(t)",
    ],
)
def test_untrusted(body):
    check_both(START + body, "S001")


@pytest.mark.parametrize(
    "body",
    [
        "publish(t.secret)",
        "publish(str(t))",
        "publish(t)",
        "t.order_id = t.secret\npublish(t.order_id)",
        'publish(human.approve(t, "Check").secret)',
        "publish(ticket(t.secret).order_id)",
        't = human.approve(t, "Release", publish=True)\nt.secret = "new"\npublish(t.secret)',
    ],
)
def test_private(body):
    check_both(START + body, "S002")


@pytest.mark.parametrize(
    "body",
    [
        "t.body = t.body\nrefund(t.order_id)",
        'if t.body:\n    t.body = "changed"\nrefund(t.order_id)',
        "for i in [t.body]:\n    t.body = i\nrefund(t.order_id)",
        "v = t\nv.order_id = v.body\nrefund(t.order_id)",
        "def identity(x):\n    return x\nrefund(identity(t).order_id)",
        "def get(x):\n    return x.order_id\nsend(get(t))",
        't.order_id = t.body\nt.order_id = "ok"\nrefund(t.order_id)',
        't = human.approve(t, "Check")\nsend(t.body)\npublish(t.body)',
        't = human.approve(t, "Release", publish=True)\npublish(t.secret)\npublish(str(t))',
    ],
)
def test_precision(body):
    check_both(START + body)


def test_nested():
    check_both(
        "record Box:\n    item: Ticket\n"
        + START
        + "b = Box(item=t)\nb.item.order_id = t.body\nsend(b.item.order_id)",
        "S001",
    )


def test_choice_and_plan():
    check_both(
        START + 'a = allowlist.match(t.body, ["B"])\nt.order_id = f"{a}{a}"\nsend(t.order_id)',
        "S016",
    )
    result = check_plan("send(ticket().order_id)", "send the ticket", tools=HEADER)
    assert [d.code for d in result.errors] == ["S022"]


@pytest.mark.parametrize("target", ["Ticket", "Wrapper"])
def test_model_schema(target):
    text = (
        HEADER
        + "record Wrapper:\n    tickets: list[Ticket]\n"
        + f'x = llm.extract("data", {target})'
    )
    for run, code in [(run_source, "E226"), (run_unchecked, "R325")]:
        s = services()
        result = run(Source(text), services=s)
        assert [(d.code, d.message) for d in result.diagnostics] == [
            (code, "llm.extract() cannot fill a record with trusted fields")
        ]
        assert not s.llm.requests


def test_direct_private():
    header = "record Note:\n    title: str\n    secret: private[str]\n"
    body = header + HEADER + 'n = Note(title="title",secret="private")\n'
    check_both(body + "publish(n.title)")
    check_both(body + "publish(n.secret)", "S002")


@settings(max_examples=140, deadline=None)
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["order_id", "body", "secret"]),
            st.sampled_from(["literal", "order_id", "body", "secret"]),
            st.sampled_from(["straight", "branch", "loop", "copy", "approve"]),
        ),
        min_size=1,
        max_size=7,
    ),
    st.sampled_from(["order_id", "body", "secret"]),
)
def test_reference(steps, field):
    # Separate two-bit reference. The branch is always taken for the fake input.
    # No imports from either implementation of the label rules.
    labels = {"order_id": 0, "body": 1, "secret": 3}
    program = START
    for name, rhs, form in steps:
        expr = '"ok"' if rhs == "literal" else f"t.{rhs}"
        bits = labels.get(rhs, 0)
        if form == "approve":
            program += 't = human.approve(t, "Check")\n'
            labels = {key: value & 2 for key, value in labels.items()}
            continue
        if form == "copy":
            program += "v = t\nt = v\n"
        if form == "branch":
            program += "if ticket().body:\n    "
            bits |= 1
        if form == "loop":
            program += "for i in range(1):\n    "
        program += f"t.{name} = {expr}\n"
        labels[name] = bits | (2 if name == "secret" else 0)
    for sink, bit, code in [("send", 1, "S001"), ("publish", 2, "S002")]:
        source = Source(program + f"{sink}(t.{field})")
        errors = check_source(source).errors
        dynamic = run_unchecked(source, services=services())
        if labels[field] & bit:
            assert code in [d.code for d in errors]
            assert code in [d.code for d in dynamic.diagnostics]
        if not errors:
            assert dynamic.ok, (source.text, dynamic.diagnostics)
            assert run_source(source, services=services()).ok
