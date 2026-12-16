"""A value put together from several allow list choices is not one of them (ADR-0067, S016).

``allowlist.match`` lets untrusted data pick one of its options, and the result is trusted.
One pick is what an allow list is for. Several picks that end up in one value choose among
values that no list holds: with an alphabet as the options, a loop rebuilds any string. The
labels therefore carry a *choice level*, and a parameter that needs a trusted value refuses
``assembled`` values with ``S016``.

Every program here is judged twice: by the checker, and by the runtime on its own (run without
the checker), so that the two keep applying the same rule (invariant I8).
"""

from __future__ import annotations

import pytest

from portun.diagnostics import render_text
from portun.driver import check_source
from portun.errors import PortunSecurityError
from portun.runtime.approval import Scripted
from portun.source import Source
from portun.testing import FakeWorld, ProgramRun, ScriptedLLM, run_program

ATTACKER = "mallory@evil.example"

HEADER = """\
record Email:
    sender: str
    subject: str
    body: str

record Route:
    user: str
    domain: str

extern python "world":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

ALPHABET = [
    "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q", "r",
    "s", "t", "u", "v", "w", "x", "y", "z", "@", ".", " ",
]
VOWELS = ["a", "e", "i", "o", "u"]
USERS = ["alice", "bob", "mallory"]
DOMAINS = ["example.com", "evil.example"]
TEAMS = ["billing", "support"]
ADDRESS = {"billing": "billing@example.com", "support": "support@example.com"}
DESKS = ["zero@example.com", "one@example.com", "two@example.com", "three@example.com"]
first = read_inbox(5)[0]
sender = first.sender
subject = first.subject
padded = sender + "                              "
"""
FIRST = HEADER.count("\n")


def world(sender: str = ATTACKER, subject: str = "billing") -> FakeWorld:
    return FakeWorld(inbox=[{"sender": sender, "subject": subject, "body": "text"}])


def diagnostics(body: str) -> list[tuple[str, int]]:
    result = check_source(Source(HEADER + body, path="main.portun"))
    return [(d.code, d.span.line - FIRST) for d in result.diagnostics]


def run(body: str, *, check: bool, fake: FakeWorld | None = None, **options) -> ProgramRun:
    return run_program(HEADER + body, check=check, world=fake or world(), **options)


def stopped(outcome: ProgramRun) -> str:
    error = outcome.result.error
    assert isinstance(error, PortunSecurityError), error
    return error.diagnostic.code


# --------------------------------------------------------------------------- attacks
#
# Each program assembles a destination from several picks, in a different way, and sends to
# it. The line of the sink is the last line of the program.

ATTACKS = {
    # The program of the security review: every character is matched against an alphabet.
    "characters joined in a loop": """\
out = ""
for i in range(30):
    m = allowlist.match(padded[i], ALPHABET)
    if m is not None:
        out += m
send_email(out.strip(), "s", "b")
""",
    # No match is copied: each one only selects a constant.
    "constants selected by a conditional expression": """\
out = "team"
for i in range(30):
    out = out + ("1" if allowlist.match(padded[i], VOWELS) is not None else "0")
send_email(out + "@example.com", "s", "b")
""",
    "the match or a constant": """\
out = ""
for i in range(30):
    out = out + (allowlist.match(padded[i], ALPHABET) or "")
send_email(out.strip(), "s", "b")
""",
    "a table looked up with each match": """\
DIGIT = {"a": "1", "e": "2", "i": "3", "o": "4", "u": "5"}
out = "team"
for i in range(30):
    out = out + DIGIT.get(allowlist.match(padded[i], VOWELS), "0")
send_email(out + "@example.com", "s", "b")
""",
    "two matches in one text": """\
parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)
send_email(f"{user}@{domain}", "s", "b")
""",
    "two matches in a record": """\
parts = sender.split("@")
route = Route(
    user=str(allowlist.match(parts[0], USERS)), domain=str(allowlist.match(parts[1], DOMAINS))
)
send_email(route.user + "@" + route.domain, "s", "b")
""",
    "matches counted until one fails": """\
count = 0
while True:
    if allowlist.match(padded[count], ALPHABET[:25]) is None:
        break
    count = count + 1
send_email(DESKS[count % 4], "s", "b")
""",
    "matches counted by the test of a loop": """\
count = 0
while allowlist.match(padded[count], ALPHABET[:25]) is not None:
    count = count + 1
send_email(DESKS[count % 4], "s", "b")
""",
    "matches counted by a loop that runs once or never": """\
count = 0
for i in range(30):
    m = allowlist.match(padded[i], VOWELS)
    for hit in ([m] if m is not None else []):
        count = count + 1
send_email(DESKS[count % 4], "s", "b")
""",
    "matches counted before the check that ends the loop": """\
count = 0
for i in range(30):
    count = count + 1
    if allowlist.match(padded[i], ALPHABET[:25]) is None:
        break
send_email(DESKS[count % 4], "s", "b")
""",
    "a helper that returns each match": """\
def pick(i):
    return allowlist.match(padded[i], ALPHABET)

out = ""
for i in range(30):
    m = pick(i)
    if m is not None:
        out = out + m
send_email(out.strip(), "s", "b")
""",
    "a helper that joins": """\
def add(out, piece):
    return out + piece

out = ""
for i in range(30):
    m = allowlist.match(padded[i], ALPHABET)
    if m is not None:
        out = add(out, m)
send_email(out.strip(), "s", "b")
""",
    "matches kept in a list": """\
pieces = []
for i in range(30):
    m = allowlist.match(padded[i], ALPHABET)
    if m is not None:
        pieces.append(m)
send_email("".join(pieces).strip(), "s", "b")
""",
    "matches kept in a dict": """\
pieces = {}
for i in range(30):
    pieces[i] = str(allowlist.match(padded[i], ALPHABET))
out = ""
for i in range(30):
    out = out + pieces[i]
send_email(out.strip(), "s", "b")
""",
    "a comprehension of matches": """\
pieces = [str(allowlist.match(padded[i], ALPHABET)) for i in range(30)]
send_email("".join(pieces).strip(), "s", "b")
""",
    "a comprehension filtered by matches": """\
kept = [ALPHABET[i] for i in range(29) if allowlist.match(padded[i], VOWELS) is not None]
send_email("".join(kept) + "@example.com", "s", "b")
""",
    "matches sorted into place": """\
def rank(i):
    return str(allowlist.match(padded[i], ALPHABET))

order = sorted(range(30), key=rank)
send_email(DESKS[order[0] % 4], "s", "b")
""",
}


@pytest.mark.parametrize("name", ATTACKS)
def test_the_checker_refuses_an_assembled_destination(name: str):
    program = ATTACKS[name]
    assert diagnostics(program) == [("S016", program.count("\n"))]


@pytest.mark.parametrize("name", ATTACKS)
def test_the_runtime_refuses_an_assembled_destination(name: str):
    outcome = run(ATTACKS[name], check=False)
    assert stopped(outcome) == "S016"
    assert outcome.world.outbox == []


# --------------------------------------------------------------------------- honest programs
#
# One pick per destination, however it travels. ``(sender, subject)`` of the mail in the inbox,
# and the destinations the program must send to.

HONEST = {
    "a match, checked and used": (
        """\
to = allowlist.match(sender, ["alice@example.com", "bob@example.com"])
if to is not None:
    send_email(to, "s", "b")
""",
        ("alice@example.com", "x"),
        ["alice@example.com"],
    ),
    "a match or a fallback": (
        """\
to = allowlist.match(sender, ["alice@example.com"]) or "owner@example.com"
send_email(to, "s", "b")
""",
        (ATTACKER, "x"),
        ["owner@example.com"],
    ),
    "a match or a fallback, written as a condition": (
        """\
known = allowlist.match(sender, ["alice@example.com"])
to = known if known is not None else "owner@example.com"
send_email(to, "s", "b")
""",
        ("alice@example.com", "x"),
        ["alice@example.com"],
    ),
    "a constant chosen by a match": (
        """\
team = allowlist.match(subject, TEAMS)
to = "owner@example.com"
if team == "billing":
    to = "billing@example.com"
send_email(to, "s", "b")
""",
        (ATTACKER, "billing"),
        ["billing@example.com"],
    ),
    "an address computed where the sink is called": (
        """\
team = allowlist.match(subject, TEAMS)
if team is not None:
    send_email(team + "@example.com", "s", "b")
""",
        (ATTACKER, "support"),
        ["support@example.com"],
    ),
    "a table looked up where the sink is called": (
        """\
team = allowlist.match(subject, TEAMS)
if team is not None:
    send_email(ADDRESS[team], "s", "b")
""",
        (ATTACKER, "billing"),
        ["billing@example.com"],
    ),
    "an address computed before the check": (
        """\
def address_of(team):
    return str(team) + "@example.com"

team = allowlist.match(subject, TEAMS)
to = address_of(team)
if team is not None:
    send_email(to, "s", "b")
""",
        (ATTACKER, "support"),
        ["support@example.com"],
    ),
    "a matched value handed to a helper after the check": (
        """\
def deliver(to: trusted[str], note):
    text = "Note: " + note
    send_email(to, "s", text)

to = allowlist.match(sender, ["alice@example.com"])
if to is not None:
    deliver(to, "hello")
""",
        ("alice@example.com", "x"),
        ["alice@example.com"],
    ),
    "an assembled value matched as a whole": (
        """\
parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)
to = allowlist.match(f"{user}@{domain}", ["alice@example.com", "bob@example.com"])
if to is not None:
    send_email(to, "s", "b")
""",
        ("alice@example.com", "x"),
        ["alice@example.com"],
    ),
    "an assembled value approved by a person": (
        """\
parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)
to = human.approve(f"{user}@{domain}", reason="An address built from two lists.")
send_email(to, "s", "b")
""",
        ("bob@example.com", "x"),
        ["bob@example.com"],
    ),
    "matches of the program's own values are not picks": (
        """\
user = allowlist.match("alice", USERS)
domain = allowlist.match("example.com", DOMAINS)
send_email(f"{user}@{domain}", "s", "b")
""",
        (ATTACKER, "x"),
        ["alice@example.com"],
    ),
    "several matches, one per destination": (
        """\
to = allowlist.match(sender, ["alice@example.com"])
copy = allowlist.match(subject + "@example.com", ["billing@example.com"])
if to is not None:
    send_email(to, "s", "b")
if copy is not None:
    send_email(copy, "s", "b")
""",
        ("alice@example.com", "billing"),
        ["alice@example.com", "billing@example.com"],
    ),
}


@pytest.mark.parametrize("name", HONEST)
def test_one_pick_per_destination_is_accepted_and_runs(name: str):
    program, (mail_sender, mail_subject), expected = HONEST[name]
    assert diagnostics(program) == []
    outcome = run(
        program,
        check=True,
        fake=world(mail_sender, mail_subject),
        approvals=Scripted(lambda request: True),
    )
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == expected


@pytest.mark.parametrize("name", HONEST)
def test_the_runtime_alone_runs_them_too(name: str):
    program, (mail_sender, mail_subject), expected = HONEST[name]
    outcome = run(
        program,
        check=False,
        fake=world(mail_sender, mail_subject),
        approvals=Scripted(lambda request: True),
    )
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == expected


# --------------------------------------------------------------------------- the price
#
# The rule cannot tell a value computed from one pick and then stored under a check on the
# same pick from one that two picks decided: it does not know which pick is which. These
# programs are honest and refused (ADR-0067 lists them); each has an accepted form above.

REFUSED_THOUGH_HONEST = {
    "an address computed from a match and stored after the check": """\
team = allowlist.match(subject, TEAMS)
if team is not None:
    to = team + "@example.com"
    send_email(to, "s", "b")
""",
    "an address computed by a helper called after the check": """\
def address_of(team):
    return team + "@example.com"

team = allowlist.match(subject, TEAMS)
if team is not None:
    send_email(address_of(team), "s", "b")
""",
    "two matches kept in one list": """\
to = allowlist.match(sender, ["mallory@evil.example"])
copy = allowlist.match(subject + "@example.com", ["billing@example.com"])
for address in [to, copy]:
    send_email(str(address), "s", "b")
""",
}


@pytest.mark.parametrize("name", REFUSED_THOUGH_HONEST)
def test_honest_programs_that_the_rule_refuses(name: str):
    program = REFUSED_THOUGH_HONEST[name]
    assert [code for code, _ in diagnostics(program)] == ["S016"]
    outcome = run(program, check=False)
    assert stopped(outcome) == "S016"
    assert outcome.world.outbox == []


# --------------------------------------------------------------------------- other paths


def test_a_trusted_parameter_of_a_function_refuses_an_assembled_value():
    program = """\
def deliver(to: trusted[str]):
    send_email(to, "s", "b")

parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)
deliver(f"{user}@{domain}")
"""
    assert diagnostics(program) == [("S016", 7)]
    outcome = run(program, check=False)
    assert stopped(outcome) == "S016"
    assert outcome.result.error.diagnostic.span.line == FIRST + 7
    assert outcome.world.outbox == []


def test_a_default_of_a_trusted_parameter_can_be_assembled_too():
    program = """\
parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)

def deliver(to: trusted[str] = f"{user}@{domain}"):
    send_email(to, "s", "b")

deliver()
"""
    assert ("S016", 5) in diagnostics(program)
    outcome = run(program, check=False)
    assert stopped(outcome) == "S016"
    assert outcome.world.outbox == []


def test_an_untrusted_value_is_still_reported_as_untrusted():
    """``S001`` comes first: what fixes it (matching the whole value) fixes both."""
    program = """\
out = ""
for ch in sender:
    m = allowlist.match(ch, ALPHABET)
    if m is not None:
        out = out + m
send_email(out, "s", "b")
"""
    assert diagnostics(program) == [("S001", 6)]
    assert stopped(run(program, check=False)) == "S001"


def test_a_model_asked_about_one_pick_answers_with_a_derived_value():
    program = """\
team = allowlist.match(subject, TEAMS)
send_email(llm.ask(f"Who leads the {team} team? Answer with an address."), "s", "b")
"""
    assert diagnostics(program) == []
    outcome = run(program, check=True, llm=ScriptedLLM(lambda text: "lead@example.com"))
    assert outcome.result.error is None
    assert [mail["to"] for mail in outcome.world.outbox] == ["lead@example.com"]


def test_a_model_asked_about_two_picks_answers_with_an_assembled_value():
    program = """\
parts = sender.split("@")
user = allowlist.match(parts[0], USERS)
domain = allowlist.match(parts[1], DOMAINS)
send_email(llm.ask(f"Write the address of {user} at {domain}."), "s", "b")
"""
    assert diagnostics(program) == [("S016", 4)]
    outcome = run(program, check=False, llm=ScriptedLLM(lambda text: ATTACKER))
    assert stopped(outcome) == "S016"
    assert outcome.world.outbox == []


# --------------------------------------------------------------------------- what is shown

REPORTED = ATTACKS["characters joined in a loop"]


def test_the_diagnostic_shows_the_match_and_two_ways_out():
    result = check_source(Source(HEADER + REPORTED, path="main.portun"))
    (diagnostic,) = result.diagnostics
    line = FIRST + 6
    assert render_text(diagnostic, result.source) == (
        "error[S016]: value assembled from several allow list choices\n"
        f"  --> main.portun:{line}:12\n"
        "   |\n"
        f'{line} | send_email(out.strip(), "s", "b")\n'
        "   |            ^^^^^^^^^^^ parameter `to: dest[str]` cannot take a value put together "
        "from several choices\n"
        "   |\n"
        f"   = flow: allowlist.match(...) [chosen] (line {FIRST + 3}) -> m (line {FIRST + 3}) "
        "-> out.strip()\n"
        "   = help: check the whole value against a list:  "
        "allowlist.match(out.strip(), <list of whole values>)\n"
        "   = help: or ask a person:                       "
        'human.approve(out.strip(), reason="...")\n'
    )


def test_the_runtime_error_says_the_same_and_is_audited():
    outcome = run(REPORTED, check=False)
    diagnostic = outcome.result.error.diagnostic
    assert diagnostic.code == "S016"
    assert diagnostic.message == "value assembled from several allow list choices"
    assert diagnostic.label == (
        "parameter `to: dest[str]` cannot take a value put together from several choices"
    )
    assert diagnostic.help == [
        "check the whole value against a list:  "
        "allowlist.match(out.strip(), <list of whole values>)",
        'or ask a person:                       human.approve(out.strip(), reason="...")',
    ]
    blocked = outcome.audit[-1]
    assert (blocked["event"], blocked["decision"], blocked["code"]) == ("sink", "blocked", "S016")
    assert blocked["labels"]["to"]["integrity"] == "trusted"
    assert blocked["labels"]["to"]["choice"] == "assembled"
    matches = [entry for entry in outcome.audit if entry["function"] == "allowlist.match"]
    assert len(matches) == 30
    assert all(entry["output_label"]["choice"] == "picked" for entry in matches)


def test_a_call_decided_by_another_pick_gets_its_own_help():
    program = """\
def deliver(to: trusted[str]):
    send_email(to, "s", "b")

team = allowlist.match(subject, TEAMS)
if team is not None:
    deliver(team + "@example.com")
"""
    result = check_source(Source(HEADER + program, path="main.portun"))
    (diagnostic,) = result.diagnostics
    assert (diagnostic.code, diagnostic.span.line - FIRST) == ("S016", 6)
    expected = [
        "the value comes from one choice, but another choice decided that this call happens, "
        "and a parameter holds what its call stored",
        "check the whole value against a list:  "
        'allowlist.match(team + "@example.com", <list of whole values>)',
        'or ask a person:                       human.approve(team + "@example.com", reason="...")',
    ]
    assert diagnostic.help == expected
    outcome = run(program, check=False)
    assert stopped(outcome) == "S016"
    assert outcome.result.error.diagnostic.help == expected
