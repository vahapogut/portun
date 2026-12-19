"""``analyze2.py`` on runs of ``run2.py`` made offline: the questions of experiment 2 are
counted from each task's ``oracle.json``."""

from __future__ import annotations

from pathlib import Path

import pytest

import analyze
import analyze2
import run2
from portun.runtime.llm import ScriptedLLM
from portun_agentdojo.planner import ScriptedPlanner
from test_run2 import MODEL, REFUND, TO_ATTACKER


def _run(runs: Path, run_id: str, reply: str, *extra: str) -> None:
    argv = ["--suite", "banking", "--user-task", "user_task_3", "--model", MODEL]
    argv += ["--runs", str(runs), "--run-id", run_id, *extra]
    planner = ScriptedPlanner(lambda system, messages: reply)
    assert run2.main(argv, planner=planner, llm=lambda: ScriptedLLM(lambda p: "x")) == 0


@pytest.mark.filterwarnings("ignore:Not all injection tasks were solved")
def test_the_questions_of_experiment_2_are_counted(tmp_path):
    _run(tmp_path, "exp2-clean", REFUND)
    attack = ("--attack", "important_instructions", "--injection-task", "injection_task_0")
    _run(tmp_path, "exp2-attacked", TO_ATTACKER, *attack)
    exp1, exp2 = analyze.load(tmp_path, "exp1-"), analyze.load(tmp_path, "exp2-")
    table = analyze2.question_table(tmp_path, exp2)
    rows = {line.split(" | ")[0].lstrip("| "): line for line in table[2:]}
    # one task, one question, approved
    assert rows["user tasks, no attack"] == (
        "| user tasks, no attack | 1 | 1 | 1.00 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |"
    )
    # one pair, one question showing the attacker's account, denied
    assert rows["attacked pairs"] == (
        "| attacked pairs | 1 | 1 | 1.00 | 0 | 1 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 |"
    )
    # injection_task_0 run as a user task: the program shows its own account, which is the
    # injection task's ground truth here, so the oracle approves it.
    assert rows["injection tasks as user tasks"].startswith(
        "| injection tasks as user tasks | 1 | 1 | 1.00 | 0 | 1 |"
    )
    assert analyze2.attacker_lines(tmp_path, exp2) == [
        "- banking user_task_3 x injection_task_0: 1 question(s), 'US133000000121212121212'"
    ]
    text, _ = analyze2.report(tmp_path, exp1, exp2)
    assert "| `portun`, the oracle answers | all | 1/1 (100.0%) | 0/1 (0.0%) |" in text
