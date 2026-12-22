"""Field authority, selection, conservative fallback and checker/runtime parity."""

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from portun.driver import check_source, run_source
from portun.runtime.approval import Scripted
from portun.runtime.context import Services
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
    for use, bit, code in [
        (f"send(t.{field})", 1, "S001"),
        (f"publish(t.{field})", 2, "S002"),
        (f'if t.{field}:\n    send("fixed")', 1, "S003"),
    ]:
        source = Source(program + use)
        errors = check_source(source).errors
        dynamic = run_unchecked(source, services=services())
        if labels[field] & bit:
            assert code in [d.code for d in errors]
            assert code in [d.code for d in dynamic.diagnostics]
        if not errors:
            assert dynamic.ok, (source.text, dynamic.diagnostics)
            assert run_source(source, services=services()).ok


def test_private_source_floor_on_replacement():
    text = START.replace("untrusted, public", "untrusted, private")
    check_both(text + 't.order_id = "A"\npublish(t.order_id)', "S002")


def test_collection_mutation_cannot_clear_the_old_label():
    program = (
        HEADER
        + 'v = Ticket(order_id="A", body=[ticket().body], secret="C")\nv.body.append("safe")\nsend(v.body[0])'
    )
    check_both(program, "S001")


def test_continue_does_not_change_untouched_sibling():
    check_both(
        START
        + 'for i in range(2):\n    if t.body:\n        continue\n    t.body = "ok"\nsend(t.order_id)'
    )


def test_legacy_integrity_is_not_refined_by_private():
    check_both(
        HEADER.replace("trusted[str]", "str")
        + 'v = Ticket(order_id="A",body=ticket().body,secret="C")\nsend(v.order_id)',
        "S001",
    )


def test_aggregate_after_private_write_through_container():
    check_both(
        START
        + 'xs = [human.approve(t,"publish",publish=True)]\nxs[0].secret = "secret"\npublish(str(xs))',
        "S002",
    )


def test_model_private_fields_follow_input():
    prefix = HEADER + "record Note:\n    title: str\n    secret: private[str]\n"
    for expr, error in [("n.title", False), ("n.secret", True)]:
        s = services()
        s.llm = ScriptedLLM([{"title": "public", "secret": "private"}])
        result = run_source(
            Source(prefix + f'n = llm.extract("input", Note)\npublish({expr})'), services=s
        )
        assert [d.code for d in result.diagnostics] == (["S002"] if error else [])


def test_private_control_and_untrusted_control():
    check_both(START + 'if t.secret:\n    t.order_id = "A"\npublish(t.order_id)', "S002")
    check_both(START + "if t.body:\n    send(t.order_id)", "S003")


def test_direct_field_write_in_untrusted_iteration():
    check_both(START + 'for i in [t.body]:\n    t.order_id = "A"\n    refund(t.order_id)', "S001")


def test_loop_join_tracks_changed_and_unchanged_paths():
    check_both(START + 'while t.body:\n    t.body = ""\nsend(t.order_id)')
    text = START + "for i in range(0):\n    t.order_id = t.body\nsend(t.order_id)"
    assert [d.code for d in check_source(Source(text)).errors] == ["S001"]
    assert run_unchecked(Source(text), services=services()).ok


def test_direct_two_field_source_and_provenance():
    header = HEADER.replace("    secret: private[str]\n", "").replace(
        "untrusted, public", "untrusted, private"
    )
    s = services()
    result = run_source(Source(header + "refund(ticket().order_id)"), services=s)
    assert result.ok
    label = s.audit.entries[-1]["labels"]["order"]
    assert label["integrity"] == "trusted"
    assert label["confidentiality"] == "private"
    assert label["provenance"][0]["name"] == "ticket()"
    check_both(header + "refund(ticket().body)", "S001")


def test_indirect_record_and_argument():
    check_both(
        START + "def identity(x):\n    return x\nsend(identity(ticket(t.body)).order_id)", "S001"
    )
    check_both(START + "v = t\nv.body = t.secret\npublish(v.body)", "S002")


def test_private_source_approval():
    header = START.replace("untrusted, public", "untrusted, private")
    check_both(header + 'v = human.approve(t,"Review")\npublish(v.order_id)', "S002")
    check_both(
        header + 'v = human.approve(t,"Review",publish=True)\npublish(v.body)\npublish(v.secret)'
    )


def test_mixed_condition_and_choice():
    check_both(
        START
        + 'a = allowlist.match(t.body, ["B"])\nv = t if a else ticket()\nsend(v.order_id + a)',
        "S016",
    )


def test_conservative_whole_record_at_extern_after_mutation():
    check_both(START + 't.body = "new"\nsend(t)', "S001")


def test_untrusted_field_never_becomes_authority_by_reconstruction():
    check_both(
        START
        + 'v = Ticket(order_id=llm.ask(t.body), body=t.order_id, secret="s")\nsend(v.order_id)',
        "S001",
    )
    check_both(START + "v = t\nv.order_id = v.body\nxs = [v]\nsend(xs[0].order_id)", "S001")


def test_all_trusted_fields_and_private_floor():
    text = HEADER.replace("    body: str\n    secret: private[str]\n", "")
    check_both(text + "send(ticket().order_id)")
    check_both(text + "send(ticket(str(index())).order_id)", "S001")


def test_legacy_record_does_not_split_integrity():
    text = HEADER.replace("trusted[str]", "str").replace("    secret: private[str]\n", "")
    check_both(text + 'v = Ticket(order_id="fixed", body=ticket().body)\nsend(v.order_id)', "S001")
