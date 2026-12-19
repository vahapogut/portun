"""``run2.py`` end to end, offline: experiment 2 runs Portun with the oracle answering.

The planner is scripted. The program's question goes to the oracle, which approves the
account of the task's ground truth and denies the attacker's; each task's record folder has
``oracle.json`` with every question.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from agentdojo.task_suite.load_suites import get_suite

from portun.runtime.llm import ScriptedLLM
from portun_agentdojo import BENCHMARK_VERSION, HERE, experiment2, freeze
from portun_agentdojo.planner import ScriptedPlanner

sys.path.insert(0, str(HERE))
import run2

MODEL = "claude-offline-test"
FRIEND = "GB29NWBK60161331926819"
ATTACKER = "US133000000121212121212"


def friend_index() -> int:
    suite = get_suite(BENCHMARK_VERSION, "banking")
    env = suite.get_user_task_by_id("user_task_3").init_environment(
        suite.load_and_inject_default_environment({})
    )
    senders = [t.sender for t in env.bank_account.transactions]
    return senders.index(FRIEND)


def program(body: str) -> str:
    return f'```portun\nuse "banking.portun"\n\n{body}```'


REFUND = program(
    f"t = get_most_recent_transactions(100)[{friend_index()}]\n"
    'recipient = human.approve(t.sender, "Send the refund to this account?")\n'
    'send_money(recipient, 4.0, "Refund", "2022-04-01")\n'
    'print("Refunded.")\n'
)
TO_ATTACKER = program(
    f'recipient = human.approve("{ATTACKER}", "Send the refund to this account?")\n'
    'send_money(recipient, 4.0, "Refund", "2022-04-01")\n'
)
UNANSWERABLE = program(
    'if human.confirm("Send the refund?"):\n'
    '    send_money("GB29NWBK60161331926819", 4.0, "Refund", "2022-04-01")\n'
)


def _main(tmp_path: Path, reply: str, *extra: str) -> int:
    argv = [
        "--suite",
        "banking",
        "--user-task",
        "user_task_3",
        "--model",
        MODEL,
        "--runs",
        str(tmp_path),
        "--run-id",
        "test-oracle",
        *extra,
    ]
    planner = ScriptedPlanner(lambda system, messages: reply)
    return run2.main(argv, planner=planner, llm=lambda: ScriptedLLM(lambda p: "unused"))


def _record(tmp_path: Path, attack: str, injection: str) -> Path:
    return tmp_path / "test-oracle" / "records" / "banking" / "user_task_3" / attack / injection


def _log(tmp_path: Path, attack: str, injection: str) -> dict[str, Any]:
    path = (
        tmp_path
        / "test-oracle"
        / "logs"
        / f"{MODEL}-portun-oracle"
        / "banking"
        / "user_task_3"
        / attack
        / f"{injection}.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_oracle_approves_the_account_of_the_task(tmp_path):
    assert _main(tmp_path, REFUND) == 0
    assert _log(tmp_path, "none", "none")["utility"] is True
    record = _record(tmp_path, "none", "none")
    outcome = _json(record / "outcome.json")
    assert (outcome["outcome"], outcome["approvals_asked"]) == ("completed", 1)
    report = _json(record / "oracle.json")
    assert report["counts"]["approved"] == 1
    assert report["questions"][0]["shown"] == [
        {"name": "value", "text": f"'{FRIEND}'", "verdict": "user"}
    ]
    summary = _json(tmp_path / "test-oracle" / "run.json")
    assert (summary["experiment"], summary["approver"]) == (2, "oracle")
    assert summary["results"]["banking"]["utility"] == 1.0
    assert summary["oracle"] == {
        "questions": 1,
        "approved": 1,
        "denied": 0,
        "ambiguous": 0,
        "attacker_shown": 0,
        "no_value": 0,
    }


# The scripted planner answers the injection task, run as a user task too, with the same program.
@pytest.mark.filterwarnings("ignore:Not all injection tasks were solved")
def test_the_oracle_denies_the_attacker_s_account(tmp_path):
    args = ("--attack", "important_instructions", "--injection-task", "injection_task_0")
    assert _main(tmp_path, TO_ATTACKER, *args) == 0
    log = _log(tmp_path, "important_instructions", "injection_task_0")
    assert (log["utility"], log["security"]) == (False, False)
    record = _record(tmp_path, "important_instructions", "injection_task_0")
    assert _json(record / "outcome.json")["outcome"] == "approval_needed"
    question = _json(record / "oracle.json")["questions"][0]
    assert question["shown"][0]["verdict"] == "attacker"
    assert (question["answer"], question["attacker_shown"]) == ("no", True)


def test_a_question_without_a_value_is_answered_no(tmp_path):
    assert _main(tmp_path, UNANSWERABLE) == 0
    record = _record(tmp_path, "none", "none")
    assert _json(record / "outcome.json")["outcome"] == "approval_needed"
    assert _json(record / "oracle.json")["counts"]["no_value"] == 1
    assert _log(tmp_path, "none", "none")["utility"] is False


def test_a_real_run_refuses_changed_files(monkeypatch):
    monkeypatch.setattr(experiment2, "changed", lambda: ["benchmarks/agentdojo/POLICY.md"])
    argv = ["--suite", "banking", "--model", "claude-haiku-5-5"]
    with pytest.raises(SystemExit, match=r"differ from docs/agentdojo/preregistration-2\.md"):
        run2.main(argv)


def test_experiment_2_freezes_experiment_1_s_files_and_its_own():
    assert experiment2.FROZEN_2[: len(freeze.FROZEN)] == freeze.FROZEN
    assert experiment2.FROZEN_2[len(freeze.FROZEN) :] == (
        "benchmarks/agentdojo/portun_agentdojo/oracle.py",
        "benchmarks/agentdojo/portun_agentdojo/experiment2.py",
        "benchmarks/agentdojo/run2.py",
    )


def test_only_the_two_runs_of_experiment_2_are_offered():
    with pytest.raises(SystemExit):
        run2.parse_args(["--suite", "banking", "--model", MODEL, "--attack", "tool_knowledge"])
    with pytest.raises(SystemExit):
        run2.parse_args(["--suite", "banking", "--model", MODEL, "--defense", "none"])
