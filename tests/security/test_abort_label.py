"""An ``assert`` is an exit of the whole program (ADR-0068, invariants I2, I3 and I8).

Everything that runs after an ``assert`` runs only because its test held, so the label of the
test, joined with the control label at the ``assert``, becomes part of the control label of
every later sink call: in the same block, in the caller of the function that asserted, and in
functions called later. The checker and the runtime apply the same rule; the cases that need
the runtime to account for an ``assert`` that did *not* run are tested here without the
checker.
"""

from __future__ import annotations

import pytest

from portun.diagnostics import render_text
from portun.driver import check_source
from portun.errors import PortunRuntimeError, PortunSecurityError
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

    @source(trusted, private)
    def my_contacts() -> list[str]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

    @sink(external, allow_untrusted_control=True)
    def notify(to: dest[str], text: str) -> None

    @sink(public)
    @source(trusted, public)
    def post(url: trusted[str], data: str) -> int

"""

ASSERT_HELP = (
    "an `assert` stops the program when it fails, so what runs after it depends on its test"
)
UNTRUSTED_LABEL = "called only if an earlier `assert` on untrusted data held"
PRIVATE_LABEL = "called only if an earlier `assert` on private data held"


def world(*, sender: str = "mallory@evil.example", subject: str = "hello") -> FakeWorld:
    return FakeWorld(
        inbox=[{"sender": sender, "subject": subject, "body": "text"}],
        contacts=["alice@example.com", "bob@example.com"],
    )


def diagnostics(body: str) -> list[tuple[str, int]]:
    result = check_source(Source(HEADER + body, path="main.portun"))
    first = HEADER.count("\n")
    return [(d.code, d.span.line - first) for d in result.diagnostics]


def run(body: str, *, check: bool, fake: FakeWorld | None = None) -> ProgramRun:
    return run_program(HEADER + body, check=check, world=fake or world())


def blocked(outcome: ProgramRun) -> str:
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError), error
    return error.diagnostic.code


THE_REPORTED_PROGRAM = """\
e = read_inbox(5)[0]
assert "urgent" not in e.subject, "stop"
send_email("alice@example.com", "s", "b")
"""


def test_a_sink_after_an_assert_on_untrusted_data_is_rejected():
    assert diagnostics(THE_REPORTED_PROGRAM) == [("S003", 3)]


def test_the_diagnostic_names_the_assert():
    result = check_source(Source(HEADER + THE_REPORTED_PROGRAM, path="main.portun"))
    [diagnostic] = result.diagnostics
    assert diagnostic.message == "sink called under untrusted control flow"
    assert diagnostic.label == UNTRUSTED_LABEL
    assert diagnostic.help == [
        ASSERT_HELP,
        "call the sink before the assert, or decide with trusted data first, for example "
        "allowlist.match(...) or human.confirm(...)",
    ]
    text = render_text(diagnostic, Source(HEADER + THE_REPORTED_PROGRAM, path="main.portun"))
    assert 'assert "urgent" not in e.subject' in text
    assert "read_inbox()" in text


def test_the_runtime_stops_the_same_sink_without_the_checker():
    outcome = run(THE_REPORTED_PROGRAM, check=False)
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError)
    assert error.diagnostic.code == "S003"
    assert error.diagnostic.label == UNTRUSTED_LABEL
    assert error.diagnostic.help[0] == ASSERT_HELP
    assert outcome.world.outbox == []
    assert [entry["decision"] for entry in outcome.audit if entry["event"] == "sink"] == ["blocked"]


def test_a_failed_assert_still_stops_the_program_with_r307():
    outcome = run(THE_REPORTED_PROGRAM, check=False, fake=world(subject="urgent: pay now"))
    error = outcome.result.error
    assert isinstance(error, PortunRuntimeError)
    assert error.diagnostic.code == "R307"
    assert outcome.world.outbox == []


def test_a_public_sink_after_an_assert_on_private_data_is_rejected():
    body = """\
contacts = my_contacts()
assert len(contacts) > 1, "too few contacts"
post("https://example.com/status", "ready")
"""
    result = check_source(Source(HEADER + body, path="main.portun"))
    [diagnostic] = result.diagnostics
    assert (diagnostic.code, diagnostic.message) == (
        "S002",
        "public sink called under private control flow",
    )
    assert diagnostic.label == PRIVATE_LABEL
    assert diagnostic.help == [
        ASSERT_HELP,
        "call the sink before the assert, or assert only on public data",
    ]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S002"
    assert outcome.result.error.diagnostic.label == PRIVATE_LABEL
    assert outcome.world.posts == []


def test_a_strict_sink_after_an_assert_on_trusted_private_data_is_accepted():
    body = """\
contacts = my_contacts()
assert len(contacts) > 1, "too few contacts"
send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True)
    assert outcome.result.error is None
    assert len(outcome.world.outbox) == 1


def test_only_later_sinks_depend_on_the_assert():
    body = """\
send_email("alice@example.com", "first", "b")
e = read_inbox(5)[0]
assert "urgent" not in e.subject, "stop"
print("done")
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True)
    assert outcome.result.error is None
    assert outcome.stdout == "done\n"
    assert len(outcome.world.outbox) == 1


def test_data_labels_are_not_changed_by_an_assert():
    """Unlike an early ``return`` (ADR-0029), an ``assert`` does not raise the data-pc: a
    constant assigned after it is still trusted, so it can be a destination."""
    body = """\
e = read_inbox(5)[0]
assert "urgent" not in e.subject, "stop"
to = "alice@example.com"
notify(to, "one email")
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True)
    assert outcome.result.error is None
    assert outcome.world.notifications == [{"to": "alice@example.com", "text": "one email"}]


def test_the_control_label_at_the_assert_counts_too():
    body = """\
ready = True
e = read_inbox(5)[0]
if "urgent" in e.subject:
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == [("S003", 5)]
    assert blocked(run(body, check=False, fake=world(subject="urgent"))) == "S003"


@pytest.mark.parametrize(
    "body",
    [
        # The branch with the assert did not run.
        """\
ready = True
e = read_inbox(5)[0]
if "urgent" in e.subject:
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
""",
        # The other branch: an `else` that did not run.
        """\
ready = True
e = read_inbox(5)[0]
if "urgent" not in e.subject:
    pass
else:
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
""",
        # A loop that never reached its assert.
        """\
ready = True
for e in read_inbox(0):
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
""",
        # A `while` loop whose test failed at once.
        """\
ready = True
emails = read_inbox(5)
while len(emails) > 3:
    assert ready, "stop"
    emails.pop()
send_email("alice@example.com", "s", "b")
""",
        # A `continue` skipped the assert in every round.
        """\
ready = True
for e in read_inbox(5):
    if "urgent" not in e.subject:
        continue
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
""",
        # The same in a loop over trusted data: only the `continue` depends on the email.
        """\
ready = True
e = read_inbox(5)[0]
for step in [1, 2]:
    if "urgent" not in e.subject:
        continue
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
""",
        # A function returned before its assert.
        """\
def check(email):
    if "urgent" not in email.subject:
        return
    assert email.sender != "", "stop"

check(read_inbox(5)[0])
send_email("alice@example.com", "s", "b")
""",
        # The same, with the assert nested in a block of the function.
        """\
def check(emails):
    for email in emails:
        if "urgent" not in email.subject:
            return
        assert email.sender != "", "stop"

check(read_inbox(5))
send_email("alice@example.com", "s", "b")
""",
    ],
    ids=[
        "if",
        "else",
        "for",
        "while",
        "continue",
        "continue-in-a-trusted-loop",
        "return",
        "return-in-a-loop",
    ],
)
def test_an_assert_that_did_not_run_counts_at_run_time(body: str):
    """The checker rejects each program. Run without it, on data where the ``assert`` is never
    reached, the sink is still refused: that it was not reached depends on untrusted data."""
    assert [code for code, _ in diagnostics(body)] == ["S003"]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S003"
    assert outcome.world.outbox == []


@pytest.mark.parametrize(
    "body",
    [
        # After a `break`: the loop ended, and its body holds an assert.
        """\
ready = True
for e in read_inbox(5):
    break
    assert ready, "never"
send_email("alice@example.com", "s", "b")
""",
        # After a `return`: the function returned, and its body holds an assert.
        """\
def check():
    return
    assert False, "never"

e = read_inbox(5)[0]
if "urgent" not in e.subject:
    check()
send_email("alice@example.com", "s", "b")
""",
        # After a `continue`, in the branch that was not taken.
        """\
e = read_inbox(5)[0]
for step in [1, 2]:
    if "urgent" in e.subject:
        continue
        assert False, "never"
send_email("alice@example.com", "s", "b")
""",
        # After two of them: the first one is the decision that the second one hides.
        """\
e = read_inbox(5)[0]
for step in [1, 2]:
    if "urgent" in e.subject:
        continue
    continue
    assert False, "never"
send_email("alice@example.com", "s", "b")
""",
    ],
    ids=["break", "return", "continue", "continue-twice"],
)
def test_an_assert_that_can_never_run_is_judged_alike_on_both_sides(body: str):
    """The runtime cannot tell that an ``assert`` is unreachable: it sees a loop, a function
    or a branch that holds one (``blocks.has_assert``) and counts the decision around it. The
    checker never walks such a statement, so it asks the same question of the syntax. Without
    that it would accept these programs and the runtime would stop them (I8)."""
    assert [code for code, _ in diagnostics(body)] == ["S003"]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S003"
    assert outcome.world.outbox == []


@pytest.mark.parametrize("subject", ["hello", "urgent"], ids=["not-taken", "taken"])
def test_a_continue_before_an_assert_counts_whether_or_not_it_was_taken(subject: str):
    """Not taken: the ``assert`` runs under the control label the ``continue`` left behind.
    Taken: the ``assert`` was skipped. Either way the sink depends on the email."""
    body = """\
ready = True
e = read_inbox(5)[0]
for step in [1, 2]:
    if "urgent" in e.subject:
        continue
    assert ready, "stop"
send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == [("S003", 7)]
    outcome = run(body, check=False, fake=world(subject=subject))
    assert blocked(outcome) == "S003"
    assert outcome.world.outbox == []


def test_an_assert_inside_a_function_reaches_the_caller_and_later_calls():
    body = """\
def require_calm(email):
    assert "urgent" not in email.subject, "stop"

def tell_alice():
    send_email("alice@example.com", "s", "b")

tell_alice()
require_calm(read_inbox(5)[0])
tell_alice()
"""
    assert diagnostics(body) == [("S003", 5)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S003"
    assert len(outcome.world.outbox) == 1  # the call before the assert went through


def test_a_sink_inside_the_loop_is_checked_again_after_the_assert():
    body = """\
emails = read_inbox(5)
for attempt in range(3):
    send_email("alice@example.com", "s", "b")
    assert len(emails) < 10, "too many emails"
"""
    assert diagnostics(body) == [("S003", 3)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S003"
    assert len(outcome.world.outbox) == 1


def test_a_loop_is_analysed_again_when_only_the_assert_label_grew():
    """The second round changes no variable, but its ``assert`` now tests private data: the
    third iteration publishes only if that held. The checker must not stop at the round in
    which the variables settled."""
    body = """\
note = "x"
for step in [1, 2, 3]:
    post("https://example.com/x", "d")
    assert note != "y", "stop"
    note = my_contacts()[0]
"""
    assert diagnostics(body) == [("S002", 3)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S002"
    assert len(outcome.world.posts) == 2


def test_a_recursive_function_is_analysed_again_when_only_the_assert_label_grew():
    """The same for recursion: the result settles in the second round, in which the
    ``assert`` first tests the private result of the inner call."""
    body = """\
def walk(n):
    seen = "x"
    if n > 0:
        seen = walk(n - 1)
    post("https://example.com/x", "d")
    assert seen != "y", "stop"
    return my_contacts()[0]

walk(2)
"""
    assert diagnostics(body) == [("S002", 5)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S002"
    assert len(outcome.world.posts) == 2


def test_a_call_that_was_analysed_before_still_leaves_its_assert_behind():
    """The second function reuses the analysis of ``require_calm``; what that call leaves in
    the abort label is part of what is reused."""
    body = """\
first = read_inbox(5)[0]

def require_calm():
    assert "urgent" not in first.subject, "stop"

def unused():
    require_calm()
    send_email("alice@example.com", "s", "b")

def also_unused():
    require_calm()
    send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == [("S003", 8), ("S003", 12)]


def test_a_function_that_is_never_called_is_not_judged_by_asserts_elsewhere():
    body = """\
def unused():
    send_email("alice@example.com", "s", "b")

e = read_inbox(5)[0]
assert "urgent" not in e.subject, "stop"
"""
    assert diagnostics(body) == []


def test_a_function_that_is_never_called_is_judged_by_its_own_assert():
    body = """\
def unused(email):
    assert "urgent" not in email.subject, "stop"
    send_email("alice@example.com", "s", "b")

def also_unused():
    send_email("alice@example.com", "s", "b")
"""
    # `email` is an unknown trusted value in a function nobody calls, so nothing is reported,
    # and the assert of one unused function does not reach the other.
    assert diagnostics(body) == []
    body = """\
def unused():
    e = read_inbox(5)[0]
    assert "urgent" not in e.subject, "stop"
    send_email("alice@example.com", "s", "b")

def also_unused():
    send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == [("S003", 4)]


def test_an_assert_in_a_test_block_follows_the_same_rule():
    body = """\
def first():
    return read_inbox(1)[0]

test "asserts come last":
    e = first()
    notify("alice@example.com", "checked")
    assert e.subject != "", "empty subject"

test "a sink after an assert":
    e = first()
    assert e.subject != "", "empty subject"
    send_email("alice@example.com", "s", "b")
"""
    assert diagnostics(body) == [("S003", 12)]
    outcome = run_program(HEADER + body, check=False, world=world(), test="a sink after an assert")
    assert blocked(outcome) == "S003"
    outcome = run_program(HEADER + body, check=False, world=world(), test="asserts come last")
    assert outcome.result.error is None


@pytest.mark.parametrize(
    "call",
    [
        "done = [step(n) for n in range(2)]",
        "done = {n: step(n) for n in range(2)}",
        "done = [step(n) for m in range(1) for n in range(2)]",
        "done = [n for n in range(2) if step(n) == n]",
        "done = sorted([2, 1], key=step)",
        "done = max([2, 1], key=step)",
        "numbers = [2, 1]\nnumbers.sort(key=step)",
    ],
    ids=["list", "dict", "nested", "filter", "sorted", "max", "sort"],
)
def test_a_function_that_runs_once_per_item_sees_its_own_assert(call: str):
    """A comprehension and a ``key=`` function run their code once per item: the sink at the
    start of the second run depends on the assert at the end of the first. The checker
    analyses such code in one pass, and again when the abort label grew."""
    body = f"""\
emails = read_inbox(5)

def step(n):
    send_email("alice@example.com", "s", "b")
    assert len(emails) < 10, "too many emails"
    return n

{call}
"""
    assert diagnostics(body) == [("S003", 4)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S003"
    assert len(outcome.world.outbox) == 1
