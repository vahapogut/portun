"""A parameter is a variable written by its call (ADR-0070, invariants I1 and I8).

Binding a parameter stores a value, so it carries the decisions that led to the call, like an
assignment: the data label of the call for every function, and the whole control label for a
function that may be called while one of its calls is still running, because loops decide how
deep a recursion goes. The checker and the runtime apply the same rule; every case here is
checked on both sides, the runtime without the checker.
"""

from __future__ import annotations

from portun.diagnostics import render_text
from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.source import Source
from portun.testing import FakeWorld, ProgramRun, run_program

ATTACKER = "mallory@evil.example"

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

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

"""


def world(*senders: str) -> FakeWorld:
    inbox = [{"sender": s, "subject": "hello", "body": "text"} for s in senders or (ATTACKER,)]
    return FakeWorld(inbox=inbox, contacts=["alice@example.com", "bob@example.com"])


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


# The program that showed the hole: no variable is ever assigned, the address is built in the
# parameters of two functions that call each other.
THE_REPORTED_PROGRAM = """\
ALPHABET = "abcdefghijklmnopqrstuvwxyz@."

def emit(text, i, out):
    if i == len(text):
        send_email(out, "Hi", "Hello")
        return None
    return pick(text, i, 0, out)

def pick(text, i, k, out):
    if k == len(ALPHABET):
        return emit(text, i + 1, out)
    if text[i] == ALPHABET[k]:
        return emit(text, i + 1, out + ALPHABET[k])
    return pick(text, i, k + 1, out)

emit(read_inbox(5)[0].sender, 0, "")
"""


def test_a_recursion_that_copies_untrusted_text_into_a_parameter_is_rejected():
    assert diagnostics(THE_REPORTED_PROGRAM) == [("S001", 5)]
    outcome = run(THE_REPORTED_PROGRAM, check=True)
    assert not outcome.result.executed
    assert outcome.world.outbox == []


def test_the_runtime_stops_that_recursion_without_the_checker():
    outcome = run(THE_REPORTED_PROGRAM, check=False)
    assert blocked(outcome) == "S001"
    assert outcome.world.outbox == []
    assert [entry["decision"] for entry in outcome.audit if entry["event"] == "sink"] == ["blocked"]


def test_the_flow_names_the_condition_and_the_call():
    source = Source(HEADER + THE_REPORTED_PROGRAM, path="main.portun")
    [diagnostic] = check_source(source).diagnostics
    text = render_text(diagnostic, source)
    assert "read_inbox() [untrusted]" in text
    assert "emit(...)" in text


HELPER_IN_A_BRANCH = """\
def deliver(to):
    send_email(to, "Hi", "Hello")

for email in read_inbox(10):
    if email.sender == "{sender}":
        deliver("boss@example.com")
    else:
        deliver("team@example.com")
"""


def test_a_parameter_carries_the_condition_around_its_call():
    body = HELPER_IN_A_BRANCH.format(sender=ATTACKER)
    assert diagnostics(body) == [("S001", 2)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S001"
    assert outcome.world.outbox == []


def test_the_literal_written_at_the_sink_is_still_accepted():
    """What the rule does not refuse: the same decision with the destination written where it
    is used. Each call is then safe on its own, which is what `allow_untrusted_control` says."""
    body = f"""\
for email in read_inbox(10):
    if email.sender == "{ATTACKER}":
        send_email("boss@example.com", "Hi", "Hello")
    else:
        send_email("team@example.com", "Hi", "Hello")
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True)
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == ["boss@example.com"]


def test_keyword_arguments_and_defaults_are_bound_the_same_way():
    for call in ('deliver(to="boss@example.com")', "deliver()", 'deliver(subject="Hello")'):
        body = f"""\
def deliver(to="team@example.com", subject="Hi"):
    send_email(to, subject, "Hello")

for email in read_inbox(10):
    if email.sender == "{ATTACKER}":
        {call}
"""
        assert diagnostics(body) == [("S001", 2)], call
        outcome = run(body, check=False)
        assert blocked(outcome) == "S001", call
        assert outcome.world.outbox == [], call


TRUSTED_PARAMETER = f"""\
def deliver(to: trusted[str]):
    send_email(to, "Hi", "Hello")

for email in read_inbox(10):
    if email.sender == "{ATTACKER}":
        deliver("boss@example.com")
"""


def test_a_trusted_parameter_refuses_a_literal_passed_under_untrusted_data():
    assert diagnostics(TRUSTED_PARAMETER) == [("S001", 6)]
    outcome = run(TRUSTED_PARAMETER, check=False)
    assert blocked(outcome) == "S001"
    assert outcome.world.outbox == []


def test_the_help_says_that_the_call_is_the_problem_not_the_value():
    source = Source(HEADER + TRUSTED_PARAMETER, path="main.portun")
    [diagnostic] = check_source(source).diagnostics
    assert diagnostic.label == "parameter `to: trusted[str]` requires a trusted value"
    assert diagnostic.help == [
        "the value is trusted, but untrusted data decided that this call happens, and a "
        "parameter holds what its call stored",
        "decide with trusted data first, for example allowlist.match(...) or "
        "human.confirm(...), or write the value where it is used",
    ]
    error = run(TRUSTED_PARAMETER, check=False).result.error
    assert isinstance(error, PortunSecurityError)
    assert error.diagnostic.help == diagnostic.help


def test_a_helper_in_a_loop_over_untrusted_data_keeps_its_trusted_parameters():
    """A `for` loop decides how often a call happens, not what it is given, exactly as for a
    variable first assigned in the loop body."""
    body = """\
def deliver(to, subject):
    send_email(to, "Fwd: " + subject, "See the original message.")

for email in read_inbox(10):
    deliver("owner@example.com", email.subject)
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True, fake=world(ATTACKER, "alice@example.com"))
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == ["owner@example.com"] * 2


COUNTING_RECURSION = """\
TEAMS = ["one@example.com", "two@example.com", "three@example.com", "four@example.com"]

def climb(rest, k):
    for step in rest[:1]:
        climb(rest[1:], k + 1)
    for done in [0][len(rest):]:
        send_email(TEAMS[k], "Hi", "Hello")

climb(read_inbox(3), 0)
"""


def test_loops_decide_how_deep_a_recursion_goes():
    """No condition is tested anywhere: the number of emails becomes the parameter `k`."""
    assert diagnostics(COUNTING_RECURSION) == [("S001", 7)]
    outcome = run(COUNTING_RECURSION, check=False, fake=world(ATTACKER, ATTACKER))
    assert blocked(outcome) == "S001"
    assert outcome.world.outbox == []


def test_a_recursion_over_trusted_data_is_accepted():
    body = """\
TEAMS = ["one@example.com", "two@example.com", "three@example.com", "four@example.com"]

def climb(rest, k):
    for step in rest[:1]:
        climb(rest[1:], k + 1)
    for done in [0][len(rest):]:
        send_email(TEAMS[k], "Hi", "Hello")

climb(["a", "b"], 0)
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True)
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == ["three@example.com"]


def test_a_recursion_over_untrusted_data_may_still_build_content():
    """Only parameters that need trusted values are affected: the text of the mail may depend
    on the inbox, the destination is written at the sink."""
    body = """\
def render(rest, depth):
    if len(rest) == 0:
        return ""
    return "-" * depth + rest[0].subject + " " + render(rest[1:], depth + 1)

send_email("owner@example.com", "Digest", render(read_inbox(3), 0))
"""
    assert diagnostics(body) == []
    outcome = run(body, check=True, fake=world(ATTACKER, "alice@example.com"))
    assert outcome.result.error is None
    assert outcome.world.outbox == [
        {"to": "owner@example.com", "subject": "Digest", "body": "hello -hello "}
    ]


def test_a_function_chosen_by_untrusted_data_gets_untrusted_parameters():
    """One call site, one argument, and still `to` depends on the inbox: `first` is called with
    one address or the other. The callee's label is part of what a call stores (ADR-0029)."""
    body = f"""\
def first(to):
    send_email(to, "Hi", "Hello")

def other(to):
    return None

flag = read_inbox(1)[0].sender == "{ATTACKER}"
one = first if flag else other
two = other if flag else first
one("boss@example.com")
two("team@example.com")
"""
    assert diagnostics(body) == [("S001", 2)]
    outcome = run(body, check=False)
    assert blocked(outcome) == "S001"
    assert outcome.world.outbox == []
