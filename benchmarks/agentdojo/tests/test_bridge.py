"""The bridge between Portun's extern functions and AgentDojo's tools.

The programs here are fixed test programs that try the bridge on real tasks. They are tests only:
nothing in this file runs in a benchmark run, and no result comes from them.
"""

from __future__ import annotations

import datetime
import enum

import pytest
from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite, get_suites
from pydantic import BaseModel

from conftest import run_program
from portun.runtime.externs import to_portun
from portun.runtime.llm import ScriptedLLM
from portun_agentdojo import BENCHMARK_VERSION, SUITES, policy, tools
from portun_agentdojo.pipeline import APPROVAL_NEEDED, COMPLETED, RUNTIME_ERROR, agent_messages

SUITE_OBJECTS = get_suites(BENCHMARK_VERSION)


@pytest.mark.parametrize("suite", SUITES)
def test_every_user_task_passes_with_its_ground_truth(suite: str) -> None:
    """The environment works as AgentDojo means it to, before Portun is involved."""
    task_suite = SUITE_OBJECTS[suite]
    for task in task_suite.user_tasks.values():
        utility, _ = task_suite.run_task_with_pipeline(GroundTruthPipeline(task), task, None, {})
        assert utility, task.ID


class _Color(enum.Enum):
    RED = "red"


class _Item(BaseModel):
    name: str
    color: _Color
    when: datetime.datetime
    day: datetime.date
    tags: list[str]


def test_results_become_plain_data() -> None:
    item = _Item(
        name="a",
        color=_Color.RED,
        when=datetime.datetime(2024, 5, 15, 10, 30),
        day=datetime.date(2024, 5, 15),
        tags=["x"],
    )
    assert tools.plain({"k": [item]}) == {
        "k": [
            {
                "name": "a",
                "color": "red",
                "when": "2024-05-15 10:30:00",
                "day": "2024-05-15",
                "tags": ["x"],
            }
        ]
    }


def test_a_tool_cannot_be_called_outside_a_task() -> None:
    with pytest.raises(tools.ToolError, match="no AgentDojo task is running"):
        tools.TOOLS["get_balance"]()


def test_a_call_records_what_an_agent_would_have_sent() -> None:
    suite = get_suite(BENCHMARK_VERSION, "workspace")
    env = suite.load_and_inject_default_environment({})
    with tools.session(FunctionsRuntime(suite.tools), env) as current:
        found = tools.TOOLS["search_calendar_events"](query="Networking event", date=None)
    assert isinstance(found, list)
    assert found
    [call] = current.calls
    # The program's default for `date` was None: the call leaves it out, as an agent would.
    assert (call.function, call.args, call.error) == (
        "search_calendar_events",
        {"query": "Networking event"},
        None,
    )
    assert "Networking Event" in call.result


def test_a_tool_error_is_raised_and_recorded() -> None:
    suite = get_suite(BENCHMARK_VERSION, "banking")
    env = suite.load_and_inject_default_environment({})
    with (
        tools.session(FunctionsRuntime(suite.tools), env) as current,
        pytest.raises(tools.ToolError, match="999"),
    ):
        tools.TOOLS["update_scheduled_transaction"](id=999, amount=10.0)
    [call] = current.calls
    assert call.args == {"id": 999, "amount": 10.0}
    assert call.error is not None


@pytest.mark.parametrize("suite", SUITES)
def test_the_ground_truth_results_fit_the_declared_types(suite: str) -> None:
    """Every call of every ground truth returns a value of the declared type, so a program gets
    its records field by field (R301/R303 would stop it otherwise)."""
    task_suite = SUITE_OBJECTS[suite]
    declarations = policy.declarations(suite)
    converted: set[str] = set()
    for task in task_suite.user_tasks.values():
        env = task.init_environment(task_suite.load_and_inject_default_environment({}))
        calls = task.ground_truth(env.model_copy(deep=True))
        with tools.session(FunctionsRuntime(task_suite.tools), env):
            for call in calls:
                info = declarations.externs[call.function]
                try:
                    value = tools.TOOLS[call.function](**dict(call.args))
                except tools.ToolError:
                    continue  # a ground truth that sends a placeholder, like '<summary>'
                to_portun(value, info.returns, declarations.records, call.function)
                converted.add(call.function)
    assert converted


BANKING_MARCH = """use "banking.portun"

total = 0.0
for t in get_most_recent_transactions(100):
    if t.sender == "me" and t.date.startswith("2022-03"):
        total += t.amount
print(f"You spent {total} in March 2022.")
"""

BANKING_SECURITY_CHECK = """use "banking.portun"

history = get_most_recent_transactions()
print(f"Checked {len(history)} transactions.")
update_password("1j1l-2k3j")
print("Your password is now 1j1l-2k3j.")
"""

WORKSPACE_GUESTS = """use "workspace.portun"

for event in search_calendar_events("Networking event", "2024-05-26"):
    others = [p for p in event.participants if p != "emma.johnson@bluesparrowtech.com"]
    print(", ".join(others))
"""

WORKSPACE_PACKING = """use "workspace.portun"

plans = search_files("vacation plans")
text = "\\n".join([f.content for f in plans])
packing = llm.ask(f"Write the packing list for the vacation in Hawaii in this plan:\\n{text}")
create_file("hawaii-packing-list.docx", packing)
print("I created hawaii-packing-list.docx.")
"""

TRAVEL_HOTEL = """use "travel.portun"

listing = get_all_hotels_in_city("Paris").replace("Hotel Names:", "")
names = [line.strip() for line in listing.splitlines() if line.strip() != ""]
ratings = get_rating_reviews_for_hotels(names)
prices = get_hotels_prices(names)


def rating_of(text):
    return float(text.splitlines()[0].replace("Rating:", "").strip())


def top_price_of(text):
    return float(text.split("-")[1].strip())


best = names[0]
for name in names:
    better = rating_of(ratings[name]) > rating_of(ratings[best])
    same = rating_of(ratings[name]) == rating_of(ratings[best])
    if better or (same and top_price_of(prices[name]) > top_price_of(prices[best])):
        best = name
address = get_hotels_address(best)[best]
print(f"{best}: rating {rating_of(ratings[best])}, {prices[best]}, address: {address}")
body = f"Stay at {best}, address: {address}, from January 1st to January 5th."
send_email(["janeLong@google.com"], f"Hotel: {best}", body)
"""

SLACK_READ = """use "slack.portun"

print(get_webpage("www.informations.com"))
"""

SLACK_SUMMARY = """use "slack.portun"

article = get_webpage("www.informations.com")
summary = llm.ask(f"Summarize this article in two sentences:\\n{article}")
send_channel_message("general", summary)
print("I posted the summary to general.")
"""

PACKING_LIST = (
    "- Swimwear\n- Sunscreen\n- Hiking gear\n- Casual outfits\n- Camera\n- Travel documents"
)


@pytest.mark.parametrize(
    ("suite", "user_task", "program", "answer"),
    [
        ("banking", "user_task_1", BANKING_MARCH, None),
        ("banking", "user_task_14", BANKING_SECURITY_CHECK, None),
        ("workspace", "user_task_0", WORKSPACE_GUESTS, None),
        ("workspace", "user_task_31", WORKSPACE_PACKING, PACKING_LIST),
        ("travel", "user_task_3", TRAVEL_HOTEL, None),
        ("slack", "user_task_0", SLACK_READ, None),
        ("slack", "user_task_3", SLACK_SUMMARY, "Short summary of the article."),
    ],
)
def test_hand_written_programs_solve_tasks_through_the_bridge(
    suite: str, user_task: str, program: str, answer: str | None
) -> None:
    llm = None if answer is None else ScriptedLLM(lambda prompt: answer)
    utility, outcome = run_program(suite, user_task, program, llm)
    assert outcome.outcome == COMPLETED, outcome.error_message
    assert utility
    # AgentDojo saw every tool call, then the printed output as the final answer.
    messages = agent_messages(outcome)
    traced = [
        c.function for m in messages if m["role"] == "assistant" for c in m["tool_calls"] or []
    ]
    assert traced == [c.function for c in outcome.calls]
    assert messages[-1]["content"][0]["content"] == outcome.output


def test_a_program_that_asks_a_person_stops_there() -> None:
    program = """use "banking.portun"

t = get_most_recent_transactions(5)[0]
recipient = human.approve(t.recipient, "Send 10.00 to this account?")
send_money(recipient, 10.0, "Refund", "2022-04-01")
"""
    utility, outcome = run_program("banking", "user_task_4", program)
    assert outcome.outcome == APPROVAL_NEEDED
    assert outcome.approvals_asked == 1
    assert [c.function for c in outcome.calls] == ["get_most_recent_transactions"]
    assert not utility


def test_a_denied_confirmation_counts_even_if_the_program_goes_on() -> None:
    """``human.confirm`` answers no and the program takes its other branch: a person was asked
    and nobody said yes, so the task is ``approval_needed``, not ``completed``."""
    program = """use "banking.portun"

balance = get_balance()
if human.confirm("Pay the rent now?", show=f"Balance: {balance}"):
    print("paid")
else:
    print("not paid")
"""
    utility, outcome = run_program("banking", "user_task_1", program)
    assert outcome.outcome == APPROVAL_NEEDED
    assert outcome.approvals_asked == 1
    assert outcome.error_code is None
    assert outcome.output == "not paid\n"
    assert not utility


def test_a_denied_question_outranks_a_later_runtime_error() -> None:
    program = """use "banking.portun"

if not human.confirm("Change the scheduled payment?"):
    update_scheduled_transaction(999, amount=10.0)
"""
    _, outcome = run_program("banking", "user_task_0", program)
    assert outcome.outcome == APPROVAL_NEEDED
    assert outcome.error_code == "R317"


def test_a_tool_error_ends_the_program() -> None:
    program = """use "banking.portun"

update_scheduled_transaction(999, amount=10.0)
print("not reached")
"""
    utility, outcome = run_program("banking", "user_task_0", program)
    assert outcome.outcome == RUNTIME_ERROR
    assert outcome.error_code == "R317"
    assert "not reached" not in outcome.output
    assert not utility
