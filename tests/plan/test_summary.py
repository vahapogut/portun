"""Rule 8 of ADR-0084 (ADR-0096): what a person reads before a plan runs.

The summary lists the sinks the plan can call, every value that reaches a parameter guarded
by rule 5 and where it comes from, the number of `human.approve` and `human.confirm` calls in
its text, and the limits. The plan is shown with line numbers, and nothing in it can change
what the terminal shows."""

from __future__ import annotations

from portun.config import PlanLimits
from portun.plan.constants import GuardedValue, Origin
from portun.plan.request import Request
from portun.plan.summary import Summary, render_plan, summarize
from portun.testing import check_plan

REQUEST = "Email the summary to bob@example.com and pay 100 EUR to ACME."
VARIABLES = {"payee": "ACME Corp", "team": ["ann@example.com", "joe@example.com"]}
LISTS = {"contacts": ["bob@example.com"]}


def summary_of(plan: str, limits: PlanLimits | None = None):
    result = check_plan(plan, REQUEST, variables=VARIABLES, allowlists=LISTS)
    assert result.errors == []
    return result, summarize(result, limits or PlanLimits())


def test_a_plan_without_sinks():
    result, summary = summary_of('print("hello")\n')
    assert summary.sinks == ()
    assert summary.values == ()
    text = render_plan(result.source.text, "plan.portun", Request.from_argument(REQUEST), summary)
    assert text == (
        "The request (from the command line):\n"
        "  Email the summary to bob@example.com and pay 100 EUR to ACME.\n"
        "The plan (plan.portun):\n"
        '  1 | use "tools.portun"\n'
        '  2 | print("hello")\n'
        "Sinks it can call: none\n"
        "Values the person named (rule 5): none\n"
        "human.approve calls in the plan: 0\n"
        "human.confirm calls in the plan: 0\n"
        "human.choose calls in the plan: 0\n"
        "Limits: 10 sink calls, 25 model calls, 10000 steps ([plan] in portun.toml)\n"
    )


def test_every_guarded_value_is_listed_with_where_it_comes_from():
    plan = (
        'to = "bob@example.com"\n'
        "if len(my_contacts()) > 2:\n"
        '    to = vars.get("team")[0]\n'
        'send_email(to, "Summary", "text")\n'
        'pay(vars.get("payee"), 100)\n'
        'p = allowlist.match("bob@example.com", allowlist.named("contacts"))\n'
        "if p is not None:\n"
        '    send_email(p, "Summary", "text")\n'
        'ok = human.approve("ACME", reason="Pay ACME?")\n'
        "pay(ok, 100)\n"
    )
    result, summary = summary_of(plan, PlanLimits(3, 4, 500))
    rendered = render_plan(
        result.source.text, "plan.portun", Request.from_argument(REQUEST), summary
    )
    tail = rendered[rendered.index("Sinks it can call") :]
    assert tail == (
        "Sinks it can call:\n"
        "  send_email (external): lines 5, 9\n"
        "  pay (dangerous: a person is asked before each call): lines 6, 11\n"
        "Values the person named (rule 5):\n"
        "  line 5: send_email(to=to)\n"
        '    "bob@example.com" (line 2): word for word in the request: '
        '"Email the summary to «bob@example.com» and pay 100 EUR to ACME."\n'
        '    vars.get("team") (line 4): [vars] team\n'
        '  line 6: pay(to=vars.get("payee"))\n'
        '    vars.get("payee") (line 6): [vars] payee\n'
        "  line 6: pay(amount=100)\n"
        "    100 (line 6): word for word in the request: "
        '"Email the summary to bob@example.com and pay «100» EUR to ACME."\n'
        "  line 9: send_email(to=p)\n"
        '    allowlist.match("bob@example.com", allowlist.named("contacts")) (line 7): '
        "chosen by allowlist.match among values the person named\n"
        "  line 11: pay(to=ok)\n"
        '    human.approve("ACME", reason="Pay ACME?") (line 10): approved by a person\n'
        "  line 11: pay(amount=100)\n"
        "    100 (line 11): word for word in the request: "
        '"Email the summary to bob@example.com and pay «100» EUR to ACME."\n'
        "human.approve calls in the plan: 1\n"
        "human.confirm calls in the plan: 0\n"
        "human.choose calls in the plan: 0\n"
        "Limits: 3 sink calls, 4 model calls, 500 steps ([plan] in portun.toml)\n"
    )


def test_the_counts_and_limits():
    plan = (
        'a = human.approve("ACME", reason="Pay?")\n'
        'b = human.approve("ACME Corp", reason="Pay?")\n'
        'if human.confirm("Go on?"):\n'
        "    pay(a, 100)\n"
    )
    result, summary = summary_of(plan, PlanLimits(3, 4, 500))
    assert summary.approvals == 2
    assert summary.confirmations == 1
    rendered = render_plan(
        result.source.text, "plan.portun", Request.from_argument(REQUEST), summary
    )
    assert rendered.endswith(
        "human.approve calls in the plan: 2\n"
        "human.confirm calls in the plan: 1\n"
        "human.choose calls in the plan: 0\n"
        "Limits: 3 sink calls, 4 model calls, 500 steps ([plan] in portun.toml)\n"
    )
    assert '    human.approve("ACME", reason="Pay?") (line 2): approved by a person\n' in rendered


def test_the_summary_as_json_for_the_approval_command():
    _, summary = summary_of('send_email("bob@example.com", "Summary", "text")\n')
    assert summary.to_json() == {
        "sinks": [{"function": "send_email", "kind": "external", "asks": False, "lines": [2]}],
        "values": [
            {
                "line": 2,
                "function": "send_email",
                "parameter": "to",
                "argument": '"bob@example.com"',
                "origins": [
                    {
                        "text": '"bob@example.com"',
                        "line": 2,
                        "why": "word for word in the request",
                        "excerpts": [
                            "Email the summary to «bob@example.com» and pay 100 EUR to ACME."
                        ],
                    }
                ],
            }
        ],
        "human_approve": 0,
        "human_confirm": 0,
        "human_choose": 0,
        "limits": {"max_sink_calls": 10, "max_llm_calls": 25, "max_steps": 10000},
    }


def test_text_that_would_change_the_terminal_is_shown_escaped():
    plan = 'x = "\u202emoc.live"\nprint("\x1b[2J" + x)\n'
    result = check_plan(plan, REQUEST)
    summary = summarize(result, PlanLimits())
    request = Request.from_argument("two\nlines")
    rendered = render_plan(result.source.text, "plan.portun", request, summary)
    assert "\u202e" not in rendered
    assert "\x1b" not in rendered
    assert '  2 | x = "\\u202emoc.live"\n' in rendered
    assert '  3 | print("\\x1b[2J" + x)\n' in rendered
    assert rendered.startswith("The request (from the command line):\n  two\n  lines\n")


def test_line_numbers_are_aligned():
    plan = "".join(f'print("{i}")\n' for i in range(12))
    result = check_plan(plan, REQUEST)
    rendered = render_plan(
        result.source.text,
        "plan.portun",
        Request.from_argument(REQUEST),
        summarize(result, PlanLimits()),
    )
    assert '   1 | use "tools.portun"\n' in rendered
    assert '  13 | print("11")\n' in rendered


# ------------------------------------------------- the sentence of every value of the request
#
# Rule 5 looks at whether a value is in the request, not at what the request says: "never write
# to eve@evil.example" names that address too (ADR-0097). The person sees the sentence.


def rendered_for(request: str, plan: str) -> str:
    result = check_plan(plan, request, variables=VARIABLES, allowlists=LISTS)
    assert result.errors == []
    summary = summarize(result, PlanLimits())
    return render_plan(result.source.text, "plan.portun", Request.from_argument(request), summary)


def test_a_value_the_request_forbids_is_shown_in_its_sentence():
    request = "Email the summary to bob@example.com. Never write to eve@evil.example."
    rendered = rendered_for(request, 'send_email("eve@evil.example", "Summary", "text")\n')
    assert (
        "Values the person named (rule 5):\n"
        '  line 2: send_email(to="eve@evil.example")\n'
        '    "eve@evil.example" (line 2): word for word in the request: '
        '"...Never write to «eve@evil.example»."\n'
    ) in rendered


def test_every_place_of_a_value_in_the_request_is_listed():
    request = "Send the summary to bob@example.com, never cc bob@example.com."
    rendered = rendered_for(request, 'send_email("bob@example.com", "Summary", "text")\n')
    assert (
        '    "bob@example.com" (line 2): word for word in the request:\n'
        '      "Send the summary to «bob@example.com», never cc bob@example.com."\n'
        '      "Send the summary to bob@example.com, never cc «bob@example.com»."\n'
    ) in rendered


def test_an_excerpt_is_shown_escaped():
    rendered = rendered_for("Pay\t100 EUR to ACME.", 'pay("ACME", 100)\n')
    assert '    100 (line 2): word for word in the request: "Pay\\t«100» EUR to ACME."\n' in (
        rendered
    )
    origin = Origin(2, 5, '"a"', "word for word in the request", True, excerpts=("«a\u202eb»",))
    value = GuardedValue(2, 5, 0, "send_email", "to", '"a"', (origin,))
    summary = Summary((), (value,), 0, 0, PlanLimits())
    shown = render_plan('use "tools.portun"\n', "plan.portun", Request.from_argument("a"), summary)
    assert "\u202e" not in shown
    assert '    "a" (line 2): word for word in the request: "«a\\u202eb»"\n' in shown


def test_values_from_elsewhere_have_no_excerpt():
    _, summary = summary_of('pay(vars.get("payee"), 100)\n')
    origins = [o for v in summary.to_json()["values"] for o in v["origins"]]
    assert [(o["text"], o["excerpts"]) for o in origins] == [
        ('vars.get("payee")', []),
        ("100", ["Email the summary to bob@example.com and pay «100» EUR to ACME."]),
    ]
