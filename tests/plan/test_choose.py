"""Only the value a person chose satisfies rule 5 (ADR-0104)."""

import pytest

from portun.config import PlanLimits
from portun.plan.summary import summarize
from portun.testing import FakeWorld, check_plan, run_plan, write_plan

PLAN = """to = human.choose(my_contacts(), reason="Recipient?", other=True)
send_email(to, "Hi", "Text")
"""
REQUEST = "Send the summary to my accountant."


@pytest.mark.parametrize(("answer", "to"), [({"index": 2}, "b"), ({"value": "third"}, "third")])
def test_rule_five_and_summary(answer, to):
    result = check_plan(PLAN, REQUEST)
    assert result.errors == []
    summary = summarize(result, PlanLimits()).to_json()
    assert summary["human_choose"] == 1
    assert summary["human_approve"] == summary["human_confirm"] == 0
    assert summary["values"][0]["origins"][0]["why"] == "chosen by a person"
    world = FakeWorld(contacts=["a", "b"])
    done = run_plan(PLAN, REQUEST, approvals=[answer], world=world)
    assert not done.result.diagnostics
    assert [item["to"] for item in world.outbox] == [to]


@pytest.mark.parametrize("check", [True, False])
@pytest.mark.parametrize("bad", ["my_contacts()[0]", 'to + "extra"'])
def test_the_rest_of_the_menu_and_rewrites_are_not_named(check, bad):
    plan = PLAN.replace("send_email(to,", f"send_email({bad},")
    world = FakeWorld(contacts=["first", "second"])
    done = run_plan(plan, REQUEST, approvals=[{"index": 2}], world=world, check=check)
    assert [d.code for d in done.result.diagnostics] == ["S022"]
    assert world.outbox == []


def test_planner_asks_instead_of_guessing():
    [prompt] = write_plan(REQUEST, ["```portun\n" + PLAN + "```\n"]).prompts
    assert "If the request does not name a recipient you need, use " in prompt
    assert 'human.choose(contacts, reason="Who should receive this?", other=True)' in prompt
