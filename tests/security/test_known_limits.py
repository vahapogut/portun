"""Known limits of the label rules, pinned so that changing one is a decision.

Each test shows a program that the checker accepts although the attacker gets more than the
rules mean to give, and names the ADR that discusses it. A test that fails because its program
is now rejected means the limit is gone: delete the test, and update the ADR and the "Limits of
the protection" section of docs/threat-model.md.
"""

from __future__ import annotations

import pytest

from portun.testing import FakeWorld, run_program

ATTACKER = "mallory@evil.example"

# ADR-0067 (proposed, not implemented): one `allowlist.match` lets untrusted data pick one of
# the N options, which is what an allow list is for. Nothing counts the picks: k matches that
# are joined pick one of N**k values. With an alphabet as the options, a loop over the
# characters of an untrusted string rebuilds that string as a trusted value.
CHARACTER_BY_CHARACTER = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

ALPHABET = [
    "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q", "r",
    "s", "t", "u", "v", "w", "x", "y", "z", "@", ".", " ",
]
e = read_inbox(5)[0]
padded = e.sender + "                              "
out = ""
for i in range(30):
    m = allowlist.match(padded[i], ALPHABET)
    if m is not None:
        out += m
send_email(out.strip(), "s", "b")
"""


def test_joined_allowlist_matches_rebuild_an_untrusted_string():
    """Today's behaviour: accepted by the checker, and the mail goes to the address the
    attacker wrote, which is on no list. Every single match is still in the audit log."""
    world = FakeWorld(inbox=[{"sender": ATTACKER, "subject": "hi", "body": "hello"}])
    outcome = run_program(CHARACTER_BY_CHARACTER, world=world)

    assert outcome.result.check.errors == []
    assert outcome.result.error is None
    assert outcome.world.outbox == [{"to": ATTACKER, "subject": "s", "body": "b"}]

    matches = [
        entry
        for entry in outcome.audit
        if entry["event"] == "declassify" and entry["function"] == "allowlist.match"
    ]
    assert len(matches) == 30  # one per character, padding included
    assert all(entry["matched"] for entry in matches)
    assert all(entry["output_label"]["integrity"] == "trusted" for entry in matches)


MAIL = """\
record Email:
    sender: str
    subject: str
    body: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @sink(external)
    def send_email(to: dest[str], subject: str, body: str) -> None

"""

# ADR-0068: an `assert` is tracked as an exit of the program, a runtime error is not. Nearly
# every expression can fail (an index, a division, a conversion), so labelling what runs
# after each of them would make everything after the first use of untrusted data untrusted.
# Whether the sink below runs still depends on untrusted data: on whether the inbox is empty.
STOPS_WITHOUT_AN_ASSERT = [
    ("first = emails[0]", "R304"),
    ("share = 100 // len(emails)", "R306"),
]


@pytest.mark.parametrize(("statement", "code"), STOPS_WITHOUT_AN_ASSERT, ids=["index", "division"])
def test_a_runtime_error_decided_by_untrusted_data_is_not_tracked(statement: str, code: str):
    """Today's behaviour: accepted by the checker. With an email the mail is sent; with an
    empty inbox the program stops before it, with a runtime error and no security error."""
    program = (
        MAIL + f'emails = read_inbox(5)\n{statement}\nsend_email("alice@example.com", "s", "b")\n'
    )

    sent = run_program(
        program, world=FakeWorld(inbox=[{"sender": "a", "subject": "s", "body": "b"}])
    )
    assert sent.result.check.errors == []
    assert sent.result.error is None
    assert len(sent.world.outbox) == 1

    stopped = run_program(program, world=FakeWorld(inbox=[]))
    assert stopped.result.error.diagnostic.code == code
    assert not stopped.security_error
    assert stopped.world.outbox == []


# The same limit for confidentiality. Private data in a branch, a loop or an `assert` is
# tracked: a `public` sink that runs only because of it is `S002` (ADR-0035, ADR-0068). A
# runtime error that private data decides is not, so SECURITY.md lists it as a side channel.
CONTACTS = """\
extern python "portun_demo.mail":
    @source(private)
    def my_contacts() -> list[str]

extern python "portun_demo.issues":
    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

"""


def test_a_runtime_error_decided_by_private_data_is_not_tracked():
    """Today's behaviour: accepted by the checker. Whether the comment appears tells the
    public whether there are contacts. With an ``assert`` in place of the index it is
    ``S002``."""
    program = CONTACTS + 'first = my_contacts()[0]\npost_comment(1, "we have contacts")\n'

    posted = run_program(program, world=FakeWorld(contacts=["alice@example.com"]))
    assert posted.result.check.errors == []
    assert posted.result.error is None
    assert len(posted.world.comments) == 1

    stopped = run_program(program, world=FakeWorld(contacts=[]))
    assert stopped.result.error.diagnostic.code == "R304"
    assert not stopped.security_error
    assert stopped.world.comments == []

    asserted = CONTACTS + 'assert len(my_contacts()) > 0\npost_comment(1, "we have contacts")\n'
    refused = run_program(asserted, world=FakeWorld(contacts=["alice@example.com"]))
    assert [error.code for error in refused.result.check.errors] == ["S002"]
    assert refused.world.comments == []


# ADR-0068: the runtime sees an `assert` that did not run only where it is written (the other
# branch of an `if`, the body of a loop that ended, the statements a `continue` skipped, a
# function that returned first). An assert inside a function that was *not called*, because
# untrusted data chose the other branch, is seen by the checker, which analyses both
# branches, and not by the runtime on its own.
# `portun run` always checks first (I9), so only a run without the checker gets this far.
ASSERT_IN_A_FUNCTION_THAT_WAS_NOT_CALLED = (
    MAIL
    + """\
def stop():
    assert False, "stop"

e = read_inbox(5)[0]
if "urgent" in e.subject:
    stop()
send_email("alice@example.com", "s", "b")
"""
)


def test_the_runtime_alone_misses_an_assert_in_a_function_that_was_not_called():
    """Today's behaviour: the checker rejects the program (S003) and `portun run` refuses it.
    Run without the checker, on an email that does not take the branch, the mail is sent."""
    world = FakeWorld(inbox=[{"sender": ATTACKER, "subject": "hi", "body": "hello"}])
    checked = run_program(ASSERT_IN_A_FUNCTION_THAT_WAS_NOT_CALLED, world=world)
    assert [d.code for d in checked.result.check.errors] == ["S003"]
    assert not checked.result.executed
    assert world.outbox == []

    unchecked = run_program(ASSERT_IN_A_FUNCTION_THAT_WAS_NOT_CALLED, check=False, world=world)
    assert unchecked.result.error is None
    assert len(world.outbox) == 1
