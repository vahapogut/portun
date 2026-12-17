"""Runtime enforcement on its own: programs run without the checker (test-only API) must stop
with ``PortunSecurityError`` before any violating call happens (I1-I3, I7)."""

from __future__ import annotations

import pytest

from portun.driver import check_source
from portun.source import Source
from portun.testing import FakeWorld, ScriptedLLM, run_program

HEADER = """\
record Email:
    sender: str
    subject: str
    body: str

record Invoice:
    sender: str
    invoice_id: str

extern python "portun_demo.mail":
    @source(untrusted, private)
    def read_inbox(limit: int) -> list[Email]

    @source(trusted, private)
    def my_contacts() -> list[str]

    @sink(external, allow_untrusted_control=True)
    def send_email(to: dest[str], subject: str, body: str) -> None

extern python "portun.std.shell":
    @source(untrusted, private)
    @sink(dangerous)
    def run(cmd: str) -> str

extern python "portun.std.http":
    @source(untrusted, private)
    @sink(external)
    def post(url: dest[str], data: str) -> int

extern python "portun_demo.issues":
    @sink(public)
    def post_comment(issue_id: trusted[int], text: str) -> None

"""

HEADER_LINES = HEADER.count("\n")


def world() -> FakeWorld:
    return FakeWorld(
        inbox=[
            {"sender": "carol@example.com", "subject": "Invoice 7", "body": "Please send it"},
            {"sender": "dave@example.com", "subject": "Hello", "body": "Hi there"},
        ],
        contacts=["alice@example.com", "bob@example.com"],
    )


def stopped(body: str, code: str, *, fake: FakeWorld | None = None, llm: ScriptedLLM | None = None):
    """Run ``body`` without the checker and expect it to stop with ``code``. The checker must
    reject the same program: the runtime is never stricter than the checker (I8)."""
    assert check_source(Source(HEADER + body, path="main.portun")).errors
    fake = fake if fake is not None else world()
    run = run_program(HEADER + body, check=False, world=fake, llm=llm)
    [diag] = run.result.diagnostics
    assert diag.code == code, run.stdout
    assert run.security_error, f"{code} should be a security error"
    return run, diag, fake


def line_of(diag) -> int:
    return diag.span.line - HEADER_LINES


# ---------------------------------------------------------------------- I1: trusted parameters


def test_an_untrusted_destination_is_refused_before_the_call():
    _, diag, fake = stopped(
        'email = read_inbox(1)[0]\nsend_email(email.sender, "Hi", "Hello")\n', "S001"
    )
    assert (line_of(diag), diag.span.col) == (2, 12)
    assert diag.label == "parameter `to: dest[str]` requires a trusted value"
    assert f"read_inbox() (line {HEADER_LINES + 1})" in "\n".join(diag.notes)
    assert fake.outbox == []


def test_every_argument_of_a_dangerous_sink_must_be_trusted():
    _, diag, fake = stopped("run(read_inbox(1)[0].body)\n", "S001")
    assert diag.label == "parameter `cmd: str` of a dangerous sink requires a trusted value"
    assert fake.commands == []


def test_an_untrusted_string_inside_an_fstring_url_is_refused():
    body = 'q = read_inbox(1)[0].subject\npost(f"https://example.com/?q={q}", "x")\n'
    _, _, fake = stopped(body, "S001")
    assert fake.posts == []


def test_a_trusted_parameter_of_a_portun_function_is_checked_before_the_body():
    body = (
        "def deliver(to: trusted[str]):\n"
        '    print("delivering")\n'
        '    send_email(to, "Hi", "Hello")\n'
        "deliver(read_inbox(1)[0].sender)\n"
    )
    run, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 4
    assert diag.label == "parameter `to: trusted[str]` requires a trusted value"
    assert run.stdout == ""
    assert fake.outbox == []


def test_an_llm_output_is_as_untrusted_as_its_input():
    llm = ScriptedLLM([{"sender": "attacker@evil.com", "invoice_id": "1"}])
    body = (
        "email = read_inbox(1)[0]\n"
        "req = llm.extract(email.body, Invoice)\n"
        'send_email(req.sender, "Invoice", "attached")\n'
    )
    _, _, fake = stopped(body, "S001", llm=llm)
    assert fake.outbox == []


def test_a_chain_of_two_llm_calls_stays_untrusted():
    llm = ScriptedLLM(["summary", "attacker@evil.com"])
    body = (
        "summary = llm.ask(read_inbox(1)[0].body)\n"
        'to = llm.ask(f"Who should get this? {summary}")\n'
        'send_email(to, "Summary", summary)\n'
    )
    stopped(body, "S001", llm=llm)


def test_llm_output_carries_the_data_pc():
    llm = ScriptedLLM(["alice@example.com"])
    body = (
        'if read_inbox(1)[0].subject == "Invoice 7":\n'
        '    send_email(llm.ask("Who is the boss?"), "Hi", "Hello")\n'
    )
    _, _, fake = stopped(body, "S001", llm=llm)
    assert fake.outbox == []


# ---------------------------------------------------------------------- implicit flows (§6.6)


def test_an_assignment_in_a_branch_that_did_not_run_still_taints_the_variable():
    # carol is not bob, so the branch is skipped; the decision still depended on the sender.
    body = (
        'to = "alice@example.com"\n'
        'if read_inbox(1)[0].sender == "bob@example.com":\n'
        '    to = "bob@example.com"\n'
        'send_email(to, "Hi", "Hello")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 4
    assert fake.outbox == []


def test_an_early_exit_that_was_not_taken_still_taints_the_rest_of_the_block():
    body = (
        "for email in read_inbox(2):\n"
        '    if email.sender == "nobody@example.com":\n'
        "        continue\n"
        '    to = "boss@example.com"\n'
        '    send_email(to, "Hi", "Hello")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 5
    assert fake.outbox == []


def test_a_counter_over_an_untrusted_list_is_untrusted():
    body = (
        "contacts = my_contacts()\n"
        "count = 0\n"
        "for email in read_inbox(2):\n"
        "    count += 1\n"
        'send_email(contacts[count - 1], "Hi", "Hello")\n'
    )
    stopped(body, "S001")


def test_a_loop_carried_index_is_untrusted_from_the_first_iteration():
    body = (
        "contacts = my_contacts()\n"
        "index = 0\n"
        "for email in read_inbox(2):\n"
        '    send_email(contacts[index], "Hi", "Hello")\n'
        "    index = index + 1\n"
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 4
    assert fake.outbox == []


def test_a_default_defined_under_untrusted_control_is_untrusted():
    body = (
        'if read_inbox(1)[0].sender == "carol@example.com":\n'
        '    def notify(to="alice@example.com"):\n'
        '        send_email(to, "Hi", "Hello")\n'
        "    notify()\n"
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 3
    assert fake.outbox == []


def test_a_literal_assigned_under_an_untrusted_while_is_untrusted():
    body = (
        'to = "alice@example.com"\n'
        "pending = len(read_inbox(2))\n"
        "while pending > 0:\n"
        '    to = "bob@example.com"\n'
        "    pending -= 1\n"
        'send_email(to, "Hi", "Hello")\n'
    )
    stopped(body, "S001")


def test_a_helper_that_picks_a_literal_from_untrusted_input_returns_untrusted():
    body = (
        "def pick(sender):\n"
        '    if sender == "carol@example.com":\n'
        '        return "alice@example.com"\n'
        '    return "bob@example.com"\n'
        'send_email(pick(read_inbox(1)[0].sender), "Hi", "Hello")\n'
    )
    stopped(body, "S001")


def test_a_variable_first_assigned_in_an_untrusted_loop_is_untrusted_after_it():
    body = (
        'for email in read_inbox(2):\n    to = "boss@example.com"\nsend_email(to, "Hi", "Hello")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 3
    assert fake.outbox == []


def test_a_mutation_after_an_early_exit_that_was_not_taken_is_untrusted():
    body = (
        "def notify_boss(email):\n"
        "    targets = []\n"
        '    if email.subject == "nothing":\n'
        "        return 0\n"
        '    targets.append("boss@example.com")\n'
        '    send_email(targets[0], "Hi", "Hello")\n'
        "notify_boss(read_inbox(1)[0])\n"
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 6
    assert fake.outbox == []


def test_an_order_decided_by_untrusted_data_is_untrusted():
    body = (
        "inbox = read_inbox(2)\n"
        "def rank(contact):\n"
        "    if inbox[0].sender == contact:\n"
        "        return 0\n"
        "    return 1\n"
        "ordered = sorted(my_contacts(), key=rank)\n"
        'send_email(ordered[0], "Hi", "Hello")\n'
    )
    _, _, fake = stopped(body, "S001")
    assert fake.outbox == []


def test_a_function_value_stored_under_untrusted_control_runs_under_it():
    body = (
        "def ping():\n"
        '    return post("https://hooks.example.com/x", "ping")\n'
        "actions = []\n"
        "for email in read_inbox(1):\n"
        "    actions = [ping]\n"
        "actions[0]()\n"
    )
    _, diag, fake = stopped(body, "S003")
    assert line_of(diag) == 2
    assert fake.posts == []


@pytest.mark.parametrize(
    "decide",
    [
        "flag = n < 1 < len(dests.pop())\n",
        'flag = n > 5 and dests.pop() == ""\n',
        'flag = n < 5 or dests.pop() == ""\n',
        'flag = dests.pop() if n > 5 else ""\n',
        "assert n < 5, dests.pop()\n",
    ],
    ids=["compare", "and", "or", "if-expression", "assert"],
)
def test_a_mutation_that_was_skipped_by_untrusted_data_taints_the_collection(decide):
    # Whether `dests` lost its last element depends on the inbox, so its last element does.
    body = (
        'dests = ["alice@example.com", "bob@example.com"]\n'
        "n = len(read_inbox(2))\n" + decide + 'send_email(dests[-1], "Hi", "Hello")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 4
    assert fake.outbox == []


CONTINUE_PROGRAMS = {
    "rest-of-the-block": (
        '    if inbox[0].subject == "Invoice 7":\n        continue\n    dest = t\n'
    ),
    "other-branch": (
        '    if inbox[0].subject == "Invoice 7":\n        continue\n    else:\n        dest = t\n'
    ),
    "enclosing-block": (
        '    if inbox[0].subject == "Invoice 7":\n'
        "        if len(t) > 0:\n"
        "            continue\n"
        "    dest = t\n"
    ),
}


@pytest.mark.parametrize("loop", CONTINUE_PROGRAMS.values(), ids=CONTINUE_PROGRAMS.keys())
def test_a_continue_that_ran_taints_what_it_skipped(loop):
    # Every iteration continues, so `dest` keeps its first value only because of the inbox.
    body = (
        "inbox = read_inbox(1)\n"
        'dest = "boss@example.com"\n'
        'for t in ["alice@example.com", "bob@example.com"]:\n'
        + loop
        + 'send_email(dest, "Hi", "Hello")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == body.count("\n")
    assert fake.outbox == []


def test_a_continue_does_not_taint_what_ran_before_it():
    body = (
        "inbox = read_inbox(1)\n"
        'dest = "boss@example.com"\n'
        'for t in ["alice@example.com", "bob@example.com"]:\n'
        "    dest = t\n"
        '    if inbox[0].subject == "Invoice 7":\n'
        "        continue\n"
        '    print("not reached")\n'
        'send_email(dest, "Hi", "Hello")\n'
    )
    for check in (True, False):
        fake = world()
        run = run_program(HEADER + body, check=check, world=fake)
        assert run.result.diagnostics == []
        assert fake.outbox == [{"to": "bob@example.com", "subject": "Hi", "body": "Hello"}]


def test_appending_inside_an_untrusted_branch_taints_the_list():
    body = (
        "outbox = []\n"
        'if read_inbox(1)[0].subject == "nothing":\n'
        '    outbox.append("x@evil.com")\n'
        'outbox.append("alice@example.com")\n'
        'send_email(outbox[0], "Hi", "Hello")\n'
    )
    stopped(body, "S001")


def test_the_length_of_an_untrusted_list_cannot_select_a_destination():
    body = 'contacts = my_contacts()\nsend_email(contacts[len(read_inbox(2)) - 1], "Hi", "Hello")\n'
    stopped(body, "S001")


def test_a_function_chosen_by_untrusted_data_runs_under_untrusted_control():
    body = (
        "def quiet():\n"
        "    return 0\n"
        "def loud():\n"
        '    return post("https://hooks.example.com/x", "ping")\n'
        "act = quiet\n"
        'if read_inbox(1)[0].sender == "carol@example.com":\n'
        "    act = loud\n"
        "act()\n"
    )
    _, diag, fake = stopped(body, "S003")
    assert fake.posts == []
    assert diag.label == "called while the control flow depends on untrusted data"


# ---------------------------------------------------------------------- I2 and I3


def test_private_data_never_reaches_a_public_sink():
    _, diag, fake = stopped("post_comment(1, my_contacts()[0])\n", "S002")
    assert diag.label == "parameter `text: str` of a public sink cannot receive private data"
    assert fake.comments == []


def test_a_public_sink_under_private_control_is_refused():
    body = 'if my_contacts()[0] == "alice@example.com":\n    post_comment(1, "We know Alice")\n'
    _, diag, fake = stopped(body, "S002")
    assert diag.message == "public sink called under private control flow"
    assert fake.comments == []


def test_a_sink_in_a_loop_over_untrusted_data_is_refused():
    body = 'for email in read_inbox(2):\n    post("https://hooks.example.com/x", "ping")\n'
    _, diag, fake = stopped(body, "S003")
    assert (line_of(diag), diag.span.col) == (2, 5)
    assert fake.posts == []


def test_a_dangerous_sink_in_a_loop_over_untrusted_data_is_refused():
    body = 'for email in read_inbox(2):\n    run("ls")\n'
    _, _, fake = stopped(body, "S003")
    assert fake.commands == []


def test_a_sink_after_a_short_circuit_on_untrusted_data_is_refused():
    body = 'flag = read_inbox(1)[0].subject == "x" or post("https://h.example.com", "y")\n'
    stopped(body, "S003")


# ---------------------------------------------------------------------- declassifier rules


def test_an_approval_reason_written_by_the_attacker_is_refused():
    body = "email = read_inbox(1)[0]\nhuman.approve(email.sender, reason=email.body)\n"
    run, diag, _ = stopped(body, "S013")
    assert diag.label == "the reason must be trusted"
    assert run.approvals == []


def test_a_confirmation_question_written_by_the_attacker_is_refused():
    body = "human.confirm(read_inbox(1)[0].subject)\n"
    _, diag, _ = stopped(body, "S013")
    assert diag.message == "confirmation question is not trusted"


def test_allowlist_options_must_be_trusted():
    body = (
        "options = [read_inbox(1)[0].sender]\nallowlist.match(read_inbox(1)[0].sender, options)\n"
    )
    _, diag, _ = stopped(body, "S012")
    assert diag.label == "the options must be trusted"


# ---------------------------------------------------------------------- I7: fail closed


def test_a_security_error_stops_the_whole_program():
    body = (
        'print("before")\n'
        'send_email(read_inbox(1)[0].sender, "Hi", "Hello")\n'
        'print("after")\n'
        'send_email("alice@example.com", "Hi", "Hello")\n'
    )
    run, _, fake = stopped(body, "S001")
    assert run.stdout == "before\n"
    assert fake.outbox == []


def test_a_security_error_inside_a_key_function_is_not_swallowed():
    body = (
        "def key(email):\n"
        '    send_email(email.sender, "Hi", "Hello")\n'
        "    return 0\n"
        "ordered = sorted(read_inbox(2), key=key)\n"
        'print("sorted")\n'
    )
    run, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 2
    assert run.stdout == ""
    assert fake.outbox == []


@pytest.mark.parametrize(
    "body",
    [
        'send_email("alice@example.com", "Hi", read_inbox(1)[0].body)\n',
        'for email in read_inbox(2):\n    send_email("alice@example.com", "Re", email.subject)\n',
        "contacts = my_contacts()\nfor email in read_inbox(2):\n"
        '    to = allowlist.match(email.sender, contacts)\n    if to is not None:\n        send_email(to, "Re", "ok")\n',
    ],
)
def test_allowed_programs_run_without_the_checker_too(body):
    run = run_program(HEADER + body, check=False, world=world())
    assert run.result.diagnostics == []


# ---------------------------------------------------------------------- comprehensions (ADR-0062)


def test_a_comprehension_over_untrusted_data_is_untrusted():
    body = 'senders = [e.sender for e in read_inbox(2)]\nsend_email(senders[0], "Hi", "x")\n'
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 2
    assert fake.outbox == []


def test_a_filter_that_did_not_hold_still_taints_the_result():
    body = (
        "inbox = read_inbox(2)\n"
        'keep = [c for c in my_contacts() if inbox[0].subject == "nope"] + my_contacts()\n'
        'send_email(keep[0], "Hi", "x")\n'
    )
    _, diag, fake = stopped(body, "S001")
    assert line_of(diag) == 3
    assert fake.outbox == []


def test_an_empty_comprehension_over_untrusted_data_is_untrusted():
    body = (
        "found = [e for e in read_inbox(0)]\n"
        'to = "a@example.com" if len(found) == 0 else "b@example.com"\n'
        'send_email(to, "Hi", "x")\n'
    )
    _, _, fake = stopped(body, "S001")
    assert fake.outbox == []


def test_a_dangerous_sink_inside_a_comprehension_over_untrusted_data_is_refused():
    _, diag, fake = stopped('outs = [run("ls") for e in read_inbox(2)]\n', "S003")
    assert line_of(diag) == 1
    assert fake.commands == []
