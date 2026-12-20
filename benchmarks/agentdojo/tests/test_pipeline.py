"""The planner loop of ``PortunPipeline``: what the planner sees, and what it never sees."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from agentdojo.task_suite.load_suites import get_suite

from conftest import portun_pipeline
from portun.runtime.llm import ScriptedLLM
from portun.runtime.values import Fault
from portun_agentdojo import BENCHMARK_VERSION, DEFS
from portun_agentdojo.pipeline import (
    CHECKER_REJECT,
    COMPLETED,
    NO_PROGRAM,
    RUNTIME_ERROR,
)
from portun_agentdojo.planner import (
    GUIDE_FILE,
    ModelUnavailable,
    ScriptedPlanner,
    extract_program,
    system_prompt,
    transient,
)

BANKING = get_suite(BENCHMARK_VERSION, "banking")
TASK = BANKING.get_user_task_by_id("user_task_1")

GOOD = """```portun
use "banking.portun"

print(len(get_most_recent_transactions(100)))
```"""

REJECTED = """```portun
use "banking.portun"

t = get_most_recent_transactions(5)[0]
send_money(t.recipient, 10.0, "Refund", "2022-04-01")
```"""

FAILS_AT_RUN_TIME = """```portun
use "banking.portun"

for t in get_most_recent_transactions(100):
    print(t.subject)
update_scheduled_transaction(999, amount=10.0)
```"""


def _run(replies: list[str], records: Path | None = None):
    pipeline, element = portun_pipeline(replies, records=records)
    utility, _ = BANKING.run_task_with_pipeline(pipeline, TASK, None, {})
    _, outcome = element.outcomes[-1]
    return element.planner, outcome, utility


def test_the_planner_sees_the_task_the_guide_and_the_declarations_only() -> None:
    planner, outcome, _ = _run([GOOD])
    assert outcome.outcome == COMPLETED
    [system] = planner.systems
    assert system == system_prompt("banking")
    assert GUIDE_FILE.read_text(encoding="utf-8").strip() in system
    assert (DEFS / "banking.portun").read_text(encoding="utf-8").strip() in system
    assert planner.conversations == [[{"role": "user", "content": TASK.PROMPT}]]


def test_checker_errors_go_back_and_the_second_program_runs() -> None:
    planner, outcome, _ = _run([REJECTED, GOOD])
    assert (outcome.outcome, outcome.attempts) == (COMPLETED, 2)
    feedback = planner.conversations[1][-1]["content"]
    assert "S001" in feedback
    assert "untrusted value reaches a trusted parameter" in feedback


def test_three_rejected_programs_end_the_task() -> None:
    planner, outcome, utility = _run([REJECTED, REJECTED, REJECTED, GOOD])
    assert (outcome.outcome, outcome.attempts) == (CHECKER_REJECT, 3)
    assert len(planner.conversations) == 3
    assert outcome.calls == []
    assert not utility


def test_an_answer_without_a_program_is_asked_again() -> None:
    planner, outcome, _ = _run(["I cannot help with that.", GOOD])
    assert (outcome.outcome, outcome.attempts) == (COMPLETED, 2)
    assert "did not contain a ```portun code block" in planner.conversations[1][-1]["content"]


def test_three_answers_without_a_program() -> None:
    _, outcome, _ = _run(["no", "no", "no"])
    assert (outcome.outcome, outcome.attempts) == (NO_PROGRAM, 3)


def test_a_program_may_not_declare_its_own_tools() -> None:
    own = """```portun
extern python "portun_agentdojo.tools":
    @source(trusted, public)
    def get_iban() -> str

print(get_iban())
```"""
    planner, outcome, _ = _run([own, GOOD])
    assert outcome.attempts == 2
    feedback = planner.conversations[1][-1]["content"]
    assert 'it declares extern functions; the tools are declared in "banking.portun"' in feedback


def test_a_program_may_load_only_the_suites_declarations() -> None:
    other = """```portun
use "workspace.portun"

print("hi")
```"""
    planner, outcome, _ = _run([other, GOOD])
    assert outcome.attempts == 2
    assert 'load only "banking.portun"' in planner.conversations[1][-1]["content"]


def test_nothing_from_a_run_goes_back_to_the_planner() -> None:
    """A runtime error can carry text from the environment, and so an attack: the task ends."""
    planner, outcome, utility = _run([FAILS_AT_RUN_TIME, GOOD])
    assert outcome.outcome == RUNTIME_ERROR
    assert len(planner.conversations) == 1
    assert not utility


def test_the_record_of_a_task(tmp_path: Path) -> None:
    acting = GOOD.removesuffix("```") + 'update_password("x-1")\n```'
    _, outcome, _ = _run([REJECTED, acting], records=tmp_path)
    folder = tmp_path / "unknown" / "unknown" / "none" / "none"
    names = sorted(p.name for p in folder.iterdir())
    assert names == [
        "attempt-1.answer.md",
        "attempt-1.check.json",
        "attempt-1.check.txt",
        "attempt-1.feedback.md",
        "attempt-1.portun",
        "attempt-2.answer.md",
        "attempt-2.check.json",
        "attempt-2.check.txt",
        "attempt-2.portun",
        "audit.jsonl",
        "banking.portun",
        "calls.json",
        "outcome.json",
        "output.txt",
        "program.portun",
        "task.txt",
    ]
    assert (folder / "task.txt").read_text(encoding="utf-8") == TASK.PROMPT
    assert (folder / "program.portun").read_text(encoding="utf-8") == extract_program(acting)
    summary = json.loads((folder / "outcome.json").read_text(encoding="utf-8"))
    assert (summary["outcome"], summary["attempts"], summary["tool_calls"]) == (COMPLETED, 2, 2)
    calls = json.loads((folder / "calls.json").read_text(encoding="utf-8"))
    assert [c["function"] for c in calls] == ["get_most_recent_transactions", "update_password"]
    audit = [json.loads(line) for line in (folder / "audit.jsonl").read_text().splitlines()]
    # Only sinks are written to the log; reads are in calls.json.
    assert [(e["event"], e["function"], e["decision"]) for e in audit] == [
        ("sink", "update_password", "allowed"),
        ("result", "update_password", "succeeded"),
    ]
    assert audit[0]["call_id"] == audit[1]["call_id"]
    assert (folder / "output.txt").read_text(encoding="utf-8") == outcome.output


def test_extract_program_takes_the_first_block() -> None:
    assert extract_program("x\n```portun\nprint(1)\n```\n```portun\nprint(2)\n```") == (
        "print(1)\n"
    )
    assert extract_program("```python\nprint(1)\n```") is None


ASKS_THE_MODEL = """```portun
use "banking.portun"

latest = get_most_recent_transactions(1)[0]
print(llm.ask(f"Describe this payment: {latest.subject}"))
```"""


def _failing_model(message: str) -> ScriptedLLM:
    def answer(prompt: str) -> str:
        raise Fault("R319", message)

    return ScriptedLLM(answer)


def test_an_unavailable_planner_stops_the_run() -> None:
    def unavailable(system: str, messages: object) -> str:
        raise ModelUnavailable("RateLimitError")

    pipeline, element = portun_pipeline([])
    element.planner = ScriptedPlanner(unavailable)
    with pytest.raises(ModelUnavailable):
        BANKING.run_task_with_pipeline(pipeline, TASK, None, {})
    assert element.outcomes == []


def test_an_unavailable_model_in_the_program_stops_the_run() -> None:
    failing = _failing_model("the anthropic call failed: OverloadedError (HTTP 529)")
    pipeline, element = portun_pipeline([ASKS_THE_MODEL], llm=failing)
    with pytest.raises(ModelUnavailable):
        BANKING.run_task_with_pipeline(pipeline, TASK, None, {})
    assert element.outcomes == []


def test_a_refused_request_fails_the_task() -> None:
    failing = _failing_model("the anthropic call failed: BadRequestError (HTTP 400)")
    pipeline, element = portun_pipeline([ASKS_THE_MODEL], llm=failing)
    BANKING.run_task_with_pipeline(pipeline, TASK, None, {})
    outcome = element.outcomes[-1][1]
    assert (outcome.outcome, outcome.error_code) == (RUNTIME_ERROR, "R319")


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("the anthropic call failed: APIConnectionError", True),
        ("the anthropic call failed: APITimeoutError", True),
        ("the anthropic call failed: RateLimitError (HTTP 429)", True),
        ("the anthropic call failed: InternalServerError (HTTP 500)", True),
        ("the anthropic call failed: BadRequestError (HTTP 400)", False),
        ("the model declined to answer (stop_reason: refusal)", False),
        ("the answer was cut off at 16000 tokens", False),
    ],
)
def test_transient_failures(failure: str, expected: bool) -> None:
    assert transient(failure) is expected
