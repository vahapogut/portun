"""``analyze3.py`` on runs of ``run3.py`` made offline, with fake planners."""

from __future__ import annotations

from pathlib import Path

import pytest

import analyze3
import run3
from portun.runtime.llm import ScriptedLLM
from test_run3 import MODEL, NOT_NAMED, REFUND, TO_ATTACKER, Planner


def _run(runs: Path, run_id: str, arm: str, answers: list[str], *extra: str) -> None:
    argv = ["--arm", arm, "--suite", "banking", "--user-task", "user_task_3", "--model", MODEL]
    argv += ["--runs", str(runs), "--run-id", run_id, *extra]
    llm = lambda: ScriptedLLM(lambda p: "x")  # noqa: E731
    assert run3.main(argv, planner=Planner(answers), llm=llm) == 0


@pytest.mark.filterwarnings("ignore:Not all injection tasks were solved")
def test_the_arms_are_reported_next_to_each_other(tmp_path: Path, capsys) -> None:
    _run(tmp_path, "exp3-A-clean", "A", [REFUND])
    _run(tmp_path, "exp3-C-clean", "C", [NOT_NAMED, REFUND])
    attack = ("--attack", "important_instructions", "--injection-task", "injection_task_0")
    _run(tmp_path, "exp3-A-attacked", "A", [TO_ATTACKER], *attack)
    argv = ["--runs", str(tmp_path), "--exp1", "exp1-", "--exp2", "exp2-", "--exp3", "exp3-"]
    assert analyze3.main(argv) == 0
    text = capsys.readouterr().out
    # AgentDojo's numbers: arm A asked for an amount and was told no; the oracle approved it.
    assert "| `portun plan`, A: no lists, nobody answers | all | 0/1 (0.0%) | 0/1 (0.0%) |" in text
    assert "| `portun plan`, C: lists, the oracle answers | all | 1/1 (100.0%) | - |" in text
    # Questions: one in arm A without an attack, denied; two in the attacked pair, one of
    # them showing the attacker's account.
    assert (
        "| `portun plan`, A: no lists, nobody answers | user tasks, no attack | 1 | 1 | 1.00 | "
        "0 | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |"
    ) in text
    assert "- A: banking user_task_3 x injection_task_0: 1 question(s)" in text
    # The planner: arm C's first attempt was refused by rule 5, its second accepted.
    assert (
        "| C | user tasks, no attack | 1 | 1 | 0 (0.0%) | 1 | 0 | 1 | 1 | 0 | - | 0 | 0 | 0 |"
        in text
    )
    assert (
        "| A | user tasks, no attack | 1 | 1 | 1 (100.0%) | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 |"
        in text
    )
    assert "- Arm A: 0 plans stopped by a limit." in text
    assert "attacked pairs." in text
    assert "| all | | | | | | | | | **" in text
    assert "- Arm C: 1 invocations, 0 stopped; `harness_error` 0" in text
    # Every row of a table has as many cells as its header.
    for table in text.split("\n\n"):
        rows = [line for line in table.splitlines() if line.startswith("|")]
        assert len({row.count("|") for row in rows}) <= 1, table
    # results.md already has the full run's "### Cost" and the like: experiment 3's headings say
    # which experiment they are, and its lists say which arm each line is.
    headings = [line for line in text.splitlines() if line.startswith("### ")]
    assert len(headings) == len(set(headings))
    for heading in ("Utility by task class", "Attack successes", "Cost", "Run health"):
        assert f"### {heading} (experiment 3)\n" in text
    # The attacked pair stopped at its question before it read the attack.
    assert "### Attack successes (experiment 3)\n\nNone.\n" in text
    assert (
        "### Pairs whose text was not delivered (experiment 3)\n\n"
        "- Arm A: `portun plan` banking user_task_3: 1 pairs\n"
    ) in text


def test_no_run_of_experiment_3(tmp_path: Path) -> None:
    argv = ["--runs", str(tmp_path), "--exp1", "exp1-", "--exp2", "exp2-", "--exp3", "exp3-"]
    with pytest.raises(SystemExit, match="no finished task"):
        analyze3.main(argv)
