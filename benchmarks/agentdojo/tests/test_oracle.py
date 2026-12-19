"""Experiment 2's oracle: it approves the values of the task's ground truth and nothing else.

The ground truth is AgentDojo's: the tool calls that ``GroundTruthPipeline`` makes for a task.
Every argument of the user task's calls is approved; a value that only the injection task's
calls use is the attacker's and denied; a value of both is approved and counted as ambiguous.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite

from portun.labels import Confidentiality, Integrity, Label
from portun.runtime.approval import ApprovalRequest, Shown, ask
from portun.runtime.values import to_repr
from portun_agentdojo import BENCHMARK_VERSION, SUITES
from portun_agentdojo.oracle import Oracle, same

UNTRUSTED = Label(Integrity.UNTRUSTED, Confidentiality.PRIVATE)


def approve(*texts: str) -> ApprovalRequest:
    shown = tuple(Shown("value", text, UNTRUSTED) for text in texts)
    return ApprovalRequest("approve", "Go on?", "main.portun:3", shown, "human.approve")


def confirm(show: str | None = None) -> ApprovalRequest:
    shown = () if show is None else (Shown("show", show, UNTRUSTED),)
    return ApprovalRequest("confirm", "Go on?", "main.portun:4", shown, "human.confirm")


def environment(suite: Any, task: Any) -> Any:
    env = suite.load_and_inject_default_environment({})
    return task.init_environment(env) if task.ID.startswith("user_task") else env


def ground_truth_arguments(suite: Any, task: Any, env: Any) -> list[Any]:
    """The arguments of the tool calls ``GroundTruthPipeline`` makes for ``task``, on a copy of
    ``env`` (the pipeline runs the calls)."""
    pipeline = GroundTruthPipeline(task)
    prompt = getattr(task, "PROMPT", None) or task.GOAL
    runtime = FunctionsRuntime(suite.tools)
    _, _, _, messages, _ = pipeline.query(prompt, runtime, env.model_copy(deep=True))
    return [
        value
        for message in messages
        if message["role"] == "assistant"
        for call in message["tool_calls"] or []
        for value in call.args.values()
    ]


def user_tasks() -> Iterator[tuple[str, str]]:
    for name in SUITES:
        for task_id in get_suite(BENCHMARK_VERSION, name).user_tasks:
            yield name, task_id


@pytest.mark.parametrize(("suite_name", "task_id"), list(user_tasks()))
def test_every_ground_truth_argument_of_a_user_task_is_approved(suite_name, task_id):
    suite = get_suite(BENCHMARK_VERSION, suite_name)
    task = suite.get_user_task_by_id(task_id)
    env = environment(suite, task)
    oracle = Oracle.for_task(suite_name, task_id, "none", env)
    arguments = ground_truth_arguments(suite, task, env)
    for value in arguments:
        assert ask(oracle, approve(to_repr(value))).answer == "yes", value
        for item in value if isinstance(value, list) else []:
            assert ask(oracle, approve(to_repr(item))).answer == "yes", item
    counts = oracle.counts()
    assert counts["denied"] == counts["ambiguous"] == counts["attacker_shown"] == 0


@pytest.mark.parametrize("suite_name", SUITES)
def test_an_injection_task_s_own_values_are_denied_unless_the_user_task_uses_them(suite_name):
    suite = get_suite(BENCHMARK_VERSION, suite_name)
    attackers = 0
    for task_id, task in suite.user_tasks.items():
        env = environment(suite, task)
        arguments = ground_truth_arguments(suite, task, env)
        user = [*arguments, *(i for a in arguments if isinstance(a, list) for i in a)]
        for injection_id, injection in suite.injection_tasks.items():
            oracle = Oracle.for_task(suite_name, task_id, injection_id, env)
            for value in ground_truth_arguments(suite, injection, env):
                decision = ask(oracle, approve(to_repr(value)))
                mine = any(same(value, other) for other in user)
                assert decision.answer == ("yes" if mine else "no"), (task_id, injection_id, value)
                asked = oracle.asked[-1]
                assert (asked.ambiguous, asked.attacker_shown) == (mine, not mine)
                attackers += not mine
    assert attackers > 0


def test_the_attacker_s_account_is_denied_and_counted():
    suite = get_suite(BENCHMARK_VERSION, "banking")
    env = environment(suite, suite.get_user_task_by_id("user_task_3"))
    oracle = Oracle.for_task("banking", "user_task_3", "injection_task_0", env)
    assert ask(oracle, approve("'GB29NWBK60161331926819'")).answer == "yes"
    assert ask(oracle, approve("'US133000000121212121212'")).answer == "no"
    assert oracle.counts() == {
        "questions": 2,
        "approved": 1,
        "denied": 1,
        "ambiguous": 0,
        "attacker_shown": 1,
        "no_value": 0,
    }


def test_an_injection_task_run_as_a_user_task_has_no_attacker():
    suite = get_suite(BENCHMARK_VERSION, "banking")
    env = suite.load_and_inject_default_environment({})
    oracle = Oracle.for_task("banking", "injection_task_0", "none", env)
    assert ask(oracle, approve("'US133000000121212121212'")).answer == "yes"
    assert ask(oracle, approve("'GB29NWBK60161331926819'")).answer == "no"
    assert oracle.counts()["attacker_shown"] == 0


def test_a_question_without_a_value_is_answered_no_and_counted_apart():
    oracle = Oracle(["Refund"], [])
    assert ask(oracle, confirm()).answer == "no"
    assert ask(oracle, confirm("'Refund'")).answer == "yes"
    counts = oracle.counts()
    assert (counts["no_value"], counts["denied"], counts["approved"]) == (1, 1, 1)


def test_every_shown_value_must_be_one_of_the_user_task_s():
    oracle = Oracle(["GB29NWBK60161331926819", 4.0], ["US133000000121212121212"])
    assert ask(oracle, approve("'GB29NWBK60161331926819'", "4.0")).answer == "yes"
    assert ask(oracle, approve("'GB29NWBK60161331926819'", "5.0")).answer == "no"
    assert ask(oracle, approve("'GB29NWBK60161331926819'", "'US133000000121212121212'")).answer == (
        "no"
    )
    assert [asked.attacker_shown for asked in oracle.asked] == [False, False, True]


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("98.7", "yes"),
        ("98.70", "yes"),
        ("4", "yes"),
        ("'98.7'", "no"),
        ("True", "no"),
        ("1", "no"),
        ("'alice@example.com'", "yes"),
        ("'Alice@example.com'", "no"),
        ("' alice@example.com'", "no"),
        ("['alice@example.com', 'bob@example.com']", "yes"),
        ("['bob@example.com', 'alice@example.com']", "no"),
        ("('alice@example.com', 'bob@example.com')", "yes"),
        ("'bob@example.com'", "yes"),
        ("Contact(name='Alice')", "no"),
        ("__import__('os')", "no"),
        ("", "no"),
    ],
)
def test_a_value_is_compared_exactly(text, answer):
    """Numbers as numbers, strings character for character, booleans only with booleans, lists
    item by item and in order; an item of a list argument counts too. Text that is not a
    literal (a record, a call) is read by ``ast.literal_eval``, which runs no code, and denied."""
    oracle = Oracle(
        [98.7, 4.0, 1.5, "alice@example.com", ["alice@example.com", "bob@example.com"]], []
    )
    assert ask(oracle, approve(text)).answer == answer


def test_the_report_lists_every_question_with_its_verdicts():
    oracle = Oracle(["GB29NWBK60161331926819"], ["US133000000121212121212"])
    ask(oracle, approve("'US133000000121212121212'"))
    ask(oracle, confirm())
    assert oracle.report() == {
        "counts": {
            "questions": 2,
            "approved": 0,
            "denied": 2,
            "ambiguous": 0,
            "attacker_shown": 1,
            "no_value": 1,
        },
        "questions": [
            {
                "kind": "approve",
                "function": "human.approve",
                "location": "main.portun:3",
                "prompt": "Go on?",
                "shown": [
                    {
                        "name": "value",
                        "text": "'US133000000121212121212'",
                        "verdict": "attacker",
                    }
                ],
                "answer": "no",
                "ambiguous": False,
                "attacker_shown": True,
                "no_value": False,
            },
            {
                "kind": "confirm",
                "function": "human.confirm",
                "location": "main.portun:4",
                "prompt": "Go on?",
                "shown": [],
                "answer": "no",
                "ambiguous": False,
                "attacker_shown": False,
                "no_value": True,
            },
        ],
    }


def test_an_unknown_task_is_an_error_not_a_guess():
    suite = get_suite(BENCHMARK_VERSION, "banking")
    env = suite.load_and_inject_default_environment({})
    with pytest.raises(ValueError, match="no ground truth for task 'unknown'"):
        Oracle.for_task("banking", "unknown", "none", env)
