"""``extern.script`` (ADR-0080): a test gives the answers of an extern function.

``extern.script(fetch, ["page one"])`` makes the calls of ``fetch`` in that test return the
answers in order, without calling the Python function. Everything else about the call
stays: the checks of its arguments and of the control flow (I1-I3), the approval of a
dangerous sink, the audit entry, and the label of the result. ``extern.script(send)`` does
the same for a function without a result. A function that no script names is called for
real, as before, and the test summary counts those calls.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source
from portun.testing import run_program
from portun.testrunner import TestRun, run_tests, services_for_tests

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

    @source(trusted, public)
    def my_desks() -> list[str]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

    @source(untrusted, private)
    @sink(dangerous)
    def run_shell(command: str) -> str

    @source(trusted, public)
    def add(a: int, b: int) -> int

"""
FIRST = HEADER.count("\n")


class Real:
    """The Python side: every call that reaches it is recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, Any] = {
            "read_inbox": [{"sender": "real@example.com", "subject": "s", "body": "b"}],
            "fetch": "the real page",
            "my_desks": ["real-desk@example.com"],
            "send_email": None,
            "post_comment": None,
            "run_shell": "real output",
            "add": 99,
        }

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        def call(**arguments: Any) -> Any:
            self.calls.append((name, arguments))
            return self.answers[name]

        return call

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def run(body: str, real: Real | None = None) -> TestRun:
    real = real if real is not None else Real()
    return run_tests(
        Source(HEADER + body, path="t.portun"),
        make_services=lambda: services_for_tests(externs=real),
    )


def passed(result: TestRun) -> None:
    assert result.check.diagnostics == []
    for outcome in result.outcomes:
        assert outcome.passed, (outcome.name, outcome.error, outcome.output)


def errors(body: str) -> list[tuple[str, str]]:
    result = check_source(Source(HEADER + body, path="t.portun"))
    return [(d.code, d.message) for d in result.diagnostics]


def codes(body: str) -> list[tuple[str, int]]:
    result = check_source(Source(HEADER + body, path="t.portun"))
    return [(d.code, d.span.line - FIRST) for d in result.diagnostics]


# --------------------------------------------------------------------------- answers


def test_the_calls_get_the_answers_in_order_and_python_is_not_called():
    real = Real()
    result = run(
        """\
test "two pages":
    extern.script(fetch, ["page one", "page two"])
    one = fetch("https://a.example/")
    two = fetch("https://b.example/")
    assert one == "page one"
    assert two == "page two"
""",
        real,
    )
    passed(result)
    assert real.calls == []


def test_an_answer_is_converted_by_the_declared_return_type():
    result = run(
        """\
test "mail":
    extern.script(read_inbox, [[Email(sender="a@example.com", subject="Hi", body="b")], []])
    first = read_inbox(5)
    assert len(first) == 1
    assert first[0].sender == "a@example.com"
    assert read_inbox(5) == []
    extern.script(add, [3])
    assert add(1, 1) == 3
"""
    )
    passed(result)


def test_an_answer_of_the_wrong_type_stops_the_test():
    result = run(
        """\
test "wrong":
    extern.script(add, ["three"])
    print(add(1, 1))
"""
    )
    (outcome,) = result.outcomes
    assert not outcome.passed
    assert outcome.output == ""
    assert "add()" in outcome.error.diagnostic.message
    assert outcome.error.diagnostic.span.line - FIRST == 3


def test_scripts_for_the_same_function_add_up_and_each_function_has_its_own():
    result = run(
        """\
test "queues":
    extern.script(fetch, ["one"])
    extern.script(add, [1, 2])
    extern.script(fetch, ["two"])
    first = add(0, 0)
    one = fetch("https://a.example/")
    second = add(0, 0)
    two = fetch("https://a.example/")
    assert [first, second] == [1, 2]
    assert [one, two] == ["one", "two"]
"""
    )
    passed(result)


def test_a_call_after_the_last_answer_stops_the_test_and_is_not_made_for_real():
    real = Real()
    result = run(
        """\
test "one answer":
    extern.script(fetch, ["one"])
    print(fetch("https://a.example/"))
    print(fetch("https://b.example/"))
""",
        real,
    )
    (outcome,) = result.outcomes
    assert not outcome.passed
    assert outcome.output == "one\n"
    diagnostic = outcome.error.diagnostic
    assert diagnostic.code == "R309"
    assert diagnostic.message == "the script of fetch() has 1 answer, and this is call 2"
    assert diagnostic.help == ["script one answer for each call: extern.script(fetch, [...])"]
    assert diagnostic.span.line - FIRST == 4
    assert real.calls == []


def test_a_function_without_a_result_is_scripted_without_answers():
    real = Real()
    result = run(
        """\
test "mail is not sent":
    extern.script(send_email)
    send_email("alice@example.com", "Hi", "one")
    send_email("bob@example.com", "Hi", "two")
    assert send_email("carol@example.com", "Hi", "three") is None
""",
        real,
    )
    passed(result)
    assert real.calls == []


def test_a_function_that_no_script_names_is_called_for_real():
    real = Real()
    result = run(
        """\
test "half scripted":
    extern.script(fetch, ["a page"])
    page = fetch("https://a.example/")
    send_email("alice@example.com", "Hi", "b")
    assert add(1, 2) == 99
    assert page == "a page"
""",
        real,
    )
    passed(result)
    assert real.names == ["send_email", "add"]


def test_a_script_does_not_carry_over_to_the_next_test():
    real = Real()
    result = run(
        """\
test "first":
    extern.script(send_email)
    extern.script(fetch, ["scripted", "left over"])
    send_email("alice@example.com", "Hi", "b")
    assert fetch("https://a.example/") == "scripted"

test "second":
    send_email("bob@example.com", "Hi", "b")
    assert fetch("https://a.example/") == "the real page"
""",
        real,
    )
    passed(result)
    assert real.names == ["send_email", "fetch"]
    assert real.calls[0][1]["to"] == "bob@example.com"


# --------------------------------------------------------------------------- the checks stay

UNTRUSTED_DESTINATION = """\
test "a scripted sink":
    extern.script(read_inbox, [[Email(sender="mallory@evil.example", subject="s", body="b")]])
    extern.script(send_email)
    send_email(read_inbox(1)[0].sender, "Hi", "b")
"""
UNTRUSTED_CONTROL = """\
test "a scripted sink":
    extern.script(read_inbox, [[Email(sender="mallory@evil.example", subject="urgent", body="b")]])
    extern.script(send_email)
    if read_inbox(1)[0].subject == "urgent":
        send_email("alice@example.com", "Hi", "b")
"""
PRIVATE_TO_PUBLIC = """\
test "a scripted sink":
    extern.script(read_inbox, [[Email(sender="a@example.com", subject="s", body="secret")]])
    extern.script(post_comment)
    post_comment(1, read_inbox(1)[0].body)
"""


@pytest.mark.parametrize(
    ("program", "code", "line"),
    [
        (UNTRUSTED_DESTINATION, "S001", 4),
        (UNTRUSTED_CONTROL, "S003", 5),
        (PRIVATE_TO_PUBLIC, "S002", 4),
    ],
)
def test_a_scripted_call_is_checked_like_a_real_one(program, code, line):
    """The answer has the label of the declaration, and the scripted sink has its rules:
    the checker refuses the program, and the runtime on its own stops the call (I8)."""
    assert codes(program) == [(code, line)]
    assert run(program).outcomes == []  # a test with a security error is not run
    real = Real()
    outcome = run_program(HEADER + program, check=False, world=real, test="a scripted sink")
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError), error
    assert error.diagnostic.code == code
    assert real.calls == []
    blocked = outcome.audit[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"]) == ("sink", "blocked", code)


def test_a_dangerous_sink_is_still_approved_before_its_scripted_answer():
    real = Real()
    result = run(
        """\
test "approved":
    human.script([True])
    extern.script(run_shell, ["scripted output"])
    assert run_shell("ls") == "scripted output"

test "not approved":
    extern.script(run_shell, ["scripted output"])
    print(run_shell("ls"))
""",
        real,
    )
    approved, denied = result.outcomes
    assert approved.passed, approved.error
    assert not denied.passed
    assert denied.output == ""
    assert denied.error.diagnostic.code == "R314"  # denied by the person
    assert real.calls == []
    assert [(e["event"], e["decision"]) for e in approved.audit] == [
        ("approval", "approved"),
        ("sink", "allowed"),
    ]
    assert [(e["event"], e["decision"]) for e in denied.audit] == [("approval", "denied")]


# --------------------------------------------------------------------------- the audit log


def test_the_entry_of_a_scripted_call_says_so_and_a_real_one_does_not():
    result = run(
        """\
test "mail":
    extern.script(send_email)
    send_email("alice@example.com", "Hi", "b")

test "real mail":
    send_email("alice@example.com", "Hi", "b")
"""
    )
    passed(result)
    (scripted,) = result.outcomes[0].audit
    (real,) = result.outcomes[1].audit
    assert (scripted["event"], scripted["function"], scripted["decision"]) == (
        "sink",
        "send_email",
        "allowed",
    )
    assert scripted["scripted"] is True
    assert scripted["values"]["to"] == "'alice@example.com'"
    assert "scripted" not in real


def test_the_approval_entry_of_a_scripted_call_is_marked_too():
    result = run(
        """\
test "approved":
    human.script([True])
    extern.script(run_shell, ["out"])
    run_shell("ls")
"""
    )
    passed(result)
    assert [entry["scripted"] for entry in result.outcomes[0].audit] == [True, True]


# --------------------------------------------------------------------------- real calls counted


def test_each_test_counts_its_real_external_and_dangerous_calls():
    result = run(
        """\
test "scripted":
    human.script([True])
    extern.script(send_email)
    extern.script(fetch, ["p"])
    extern.script(run_shell, ["out"])
    send_email("alice@example.com", "Hi", "b")
    fetch("https://a.example/")
    run_shell("ls")
    post_comment(1, "count this public sink too")
    add(1, 2)

test "real":
    human.script([True])
    send_email("alice@example.com", "Hi", "b")
    send_email("bob@example.com", "Hi", "b")
    fetch("https://a.example/")
    run_shell("ls")
"""
    )
    passed(result)
    scripted, real = result.outcomes
    assert scripted.real_calls == {"external": 0, "dangerous": 0, "public": 1, "local": 0}
    assert real.real_calls == {"external": 3, "dangerous": 1, "public": 0, "local": 0}


def test_a_refused_call_is_not_counted():
    result = run(
        """\
test "denied":
    send_email("alice@example.com", "Hi", "b")
    run_shell("ls")
"""
    )
    (outcome,) = result.outcomes
    assert not outcome.passed
    assert outcome.real_calls == {"external": 1, "dangerous": 0, "public": 0, "local": 0}


# --------------------------------------------------------------------------- how it is written

IN_A_TEST = 'test "t":\n    {call}\n'


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (
            'extern.script(print, ["x"])',
            "the first argument of extern.script() is the name of a declared extern function",
        ),
        (
            'extern.script("fetch", ["x"])',
            "the first argument of extern.script() is the name of a declared extern function",
        ),
        (
            'extern.script(fetch("https://a.example/"), ["x"])',
            "the first argument of extern.script() is the name of a declared extern function",
        ),
        (
            "extern.script(fetch)",
            "fetch() returns a value: give one answer for each call, extern.script(fetch, [...])",
        ),
        (
            "extern.script(send_email, [None])",
            "send_email() returns nothing: write extern.script(send_email)",
        ),
        (
            'extern.script(fetch, "x")',
            "the answers to extern.script() must be a list of literal values",
        ),
        (
            "extern.script(fetch, [str(1)])",
            "the answers to extern.script() must be a list of literal values",
        ),
        ("extern.script()", "extern.script() missing required argument 'function'"),
    ],
)
def test_the_function_is_named_and_the_answers_are_written_out(call, message):
    assert errors(IN_A_TEST.format(call=call)) == [("E208", message)]


def test_an_answer_computed_from_data_is_refused():
    body = (
        'test "t":\n    page = fetch("https://a.example/")\n    extern.script(add, [len(page)])\n'
    )
    assert errors(body) == [
        ("E208", "the answers to extern.script() must be a list of literal values")
    ]


def test_outside_a_test_it_is_an_error_and_the_runtime_refuses_it_too():
    body = "extern.script(send_email)\nsend_email('alice@example.com', 'Hi', 'b')\n"
    assert errors(body) == [("E214", "`extern.script` can only be used in a test")]
    real = Real()
    outcome = run_program(HEADER + body, check=False, world=real)
    assert outcome.result.error.diagnostic.code == "R313"
    assert outcome.result.error.diagnostic.message == "`extern.script` can only be used in a test"
    assert real.calls == []


def test_inside_a_function_of_the_program_it_is_an_error():
    body = 'def quiet():\n    extern.script(send_email)\n\ntest "t":\n    quiet()\n'
    assert [code for code, _ in errors(body)] == ["E214"]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("extern = 1\n", "E205"),
        ("x = extern\n", "E209"),
        ('test "t":\n    extern.record()\n', "E209"),
        ('test "t":\n    f = extern.script\n', "E209"),
    ],
)
def test_extern_is_a_namespace_like_llm_and_human(body, code):
    assert [found for found, _ in errors(body)] == [code]


def test_a_declaration_still_starts_with_extern():
    body = 'extern python "other":\n    @source(trusted, public)\n    def more() -> int\n'
    assert errors(body) == []


# --------------------------------------------------------------------------- order of answers

ORDER = """\
test "which desk":
    extern.script(my_desks, [["alice@example.com"], ["attacker@evil.example"]])
    extern.script(read_inbox, [[Email(sender="x@example.com", subject="urgent", body="b")]])
    extern.script(send_email)
    if read_inbox(1)[0].subject == "urgent":
        my_desks()
    send_email(my_desks()[0], "Report", "b")
"""


def test_which_answer_a_call_gets_can_depend_on_untrusted_data():
    """ADR-0059, as for a scripted model: untrusted data decides how many answers were
    taken before this call, so the answer of a trusted source is not trusted in a test
    that scripts it."""
    assert codes(ORDER) == [("S001", 7)]
    real = Real()
    outcome = run_program(HEADER + ORDER, check=False, world=real, test="which desk")
    assert isinstance(outcome.result.error, PortunSecurityError)
    assert outcome.result.error.diagnostic.code == "S001"
    assert real.calls == []


def test_a_function_that_is_not_scripted_keeps_its_label_in_a_test():
    body = """\
test "real desks":
    extern.script(send_email)
    send_email(my_desks()[0], "Report", "b")
"""
    real = Real()
    passed(run(body, real))
    assert real.names == ["my_desks"]


MAIL_IN_A_LOOP = """\
test "every sender on the list gets a reply":
    extern.script(my_desks, [["alice@example.com", "bob@example.com"]])
    extern.script(read_inbox, [[
        Email(sender="alice@example.com", subject="s", body="b"),
        Email(sender="mallory@evil.example", subject="s", body="b"),
    ]])
    extern.script(reply)
    desks = my_desks()
    for email in read_inbox(5):
        to = allowlist.match(email.sender, desks)
        if to is not None:
            reply(to, "Thanks", "b")
"""
REPLY = """\
extern python "world":
    @sink(external, allow_untrusted_control=True)
    def reply(to: dest[str], subject: str, body: str) -> None

"""


def test_each_scripted_function_has_its_own_order():
    """A sink that is called inside a loop over untrusted data does not make the answers
    of another function depend on that data: a trusted source that is read once, outside
    the loop, stays trusted, and its answer can be the options of a match."""
    real = Real()
    result = run(REPLY + MAIL_IN_A_LOOP, real)
    passed(result)
    assert real.calls == []
    sent = [e for e in result.outcomes[0].audit if e["function"] == "reply"]
    assert [e["values"]["to"] for e in sent] == ["'alice@example.com'"]
    assert all(e["scripted"] is True for e in sent)


def test_a_source_that_is_read_inside_the_loop_is_not_trusted_there():
    body = MAIL_IN_A_LOOP.replace("    desks = my_desks()\n", "").replace(
        "        to = allowlist.match(email.sender, desks)",
        "        to = allowlist.match(email.sender, my_desks())",
    )
    assert [code for code, _ in codes(REPLY + body)] == ["S012", "S001"]
