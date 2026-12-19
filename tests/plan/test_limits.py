"""Rule 9 of ADR-0084 (R321, ADR-0095): a generated plan runs under a limit of sink calls,
model calls and steps. The call that would exceed a limit is not made, and the run stops."""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.config import ConfigError, PlanLimits, load_config
from portun.diagnostics import render_all
from portun.errors import PortunRuntimeError
from portun.runtime.llm import ScriptedLLM
from portun.testing import FakeWorld, run_plan

REQUEST = "Email the summary to bob@example.com and pay 100 EUR to ACME."


def test_the_defaults():
    assert PlanLimits() == PlanLimits(max_sink_calls=10, max_llm_calls=25, max_steps=10_000)


def test_the_sink_call_after_the_limit_is_not_made():
    plan = 'for i in range(5):\n    send_email("bob@example.com", "Summary", "text")\n'
    world = FakeWorld()
    run = run_plan(plan, REQUEST, world=world, limits=PlanLimits(max_sink_calls=2))
    assert len(world.outbox) == 2
    assert isinstance(run.result.error, PortunRuntimeError)
    assert render_all(run.result.diagnostics, run.result.check.source) == (
        "error[R321]: the plan reached its limit of 2 sink calls\n"
        " --> plan.portun:3:5\n"
        "  |\n"
        '3 |     send_email("bob@example.com", "Summary", "text")\n'
        "  |     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ this would be sink call 3\n"
        "  |\n"
        "  = help: [plan] max_sink_calls in portun.toml is 2; raise it there if the plan "
        "needs more\n"
    )


def test_a_person_is_not_asked_about_a_call_beyond_the_limit():
    plan = 'pay("ACME", 100)\npay("ACME", 100)\n'
    world = FakeWorld()
    run = run_plan(
        plan, REQUEST, world=world, approvals=[True, True], limits=PlanLimits(max_sink_calls=1)
    )
    assert len(run.approvals) == 1
    assert len(world.payments) == 1
    assert run.result.diagnostics[0].code == "R321"


def test_the_model_call_after_the_limit_is_not_made():
    llm = ScriptedLLM(["one", "two"])
    plan = 'print(llm.ask("first"))\nprint(llm.ask("second"))\n'
    run = run_plan(plan, REQUEST, llm=llm, limits=PlanLimits(max_llm_calls=1))
    assert run.stdout == "one\n"
    assert llm.requests == ["first"]
    assert render_all(run.result.diagnostics, run.result.check.source) == (
        "error[R321]: the plan reached its limit of 1 model call\n"
        " --> plan.portun:3:7\n"
        "  |\n"
        '3 | print(llm.ask("second"))\n'
        "  |       ^^^^^^^^^^^^^^^^^ this would be model call 2\n"
        "  |\n"
        "  = help: [plan] max_llm_calls in portun.toml is 1; raise it there if the plan "
        "needs more\n"
    )


def test_the_step_after_the_limit_is_not_taken():
    plan = "n = 0\nwhile True:\n    n = n + 1\n"
    run = run_plan(plan, REQUEST, limits=PlanLimits(max_steps=5))
    assert render_all(run.result.diagnostics, run.result.check.source) == (
        "error[R321]: the plan reached its limit of 5 steps\n"
        " --> plan.portun:4:5\n"
        "  |\n"
        "4 |     n = n + 1\n"
        "  |     ^^^^^^^^^ this would be step 6\n"
        "  |\n"
        "  = help: [plan] max_steps in portun.toml is 5; raise it there if the plan needs more\n"
    )


def test_every_iteration_of_a_comprehension_is_a_step():
    run = run_plan("xs = [i for i in range(100)]\n", REQUEST, limits=PlanLimits(max_steps=20))
    assert run.result.diagnostics[0].code == "R321"
    assert run.result.diagnostics[0].message == "the plan reached its limit of 20 steps"


def test_a_plan_within_its_limits_runs_to_the_end():
    plan = 'send_email("bob@example.com", "Summary", "text")\nprint("done")\n'
    run = run_plan(plan, REQUEST, world=FakeWorld(), limits=PlanLimits(1, 1, 3))
    assert run.result.error is None
    assert run.stdout == "done\n"


def test_limits_apply_to_generated_plans_only():
    from portun.testing import PLAN_TOOLS, run_program

    program = PLAN_TOOLS + '\nfor i in range(20):\n    send_email("bob@example.com", "S", "t")\n'
    world = FakeWorld()
    assert run_program(program, world=world).result.error is None
    assert len(world.outbox) == 20


# ---------------------------------------------------------------------------- [plan]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "portun.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_plan_limits_are_read_from_portun_toml(tmp_path: Path):
    path = write(tmp_path, "[plan]\nmax_sink_calls = 3\nmax_llm_calls = 4\nmax_steps = 500\n")
    assert load_config(path).plan == PlanLimits(3, 4, 500)


def test_without_a_plan_section_the_defaults_apply(tmp_path: Path):
    assert load_config(write(tmp_path, "")).plan == PlanLimits()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("max_sink_calls = 0", "[plan] max_sink_calls must be a whole number from 1 to 1000"),
        ("max_sink_calls = 1001", "[plan] max_sink_calls must be a whole number from 1 to 1000"),
        ("max_sink_calls = true", "[plan] max_sink_calls must be a whole number from 1 to 1000"),
        ("max_llm_calls = 2.5", "[plan] max_llm_calls must be a whole number from 1 to 1000"),
        ("max_llm_calls = -1", "[plan] max_llm_calls must be a whole number from 1 to 1000"),
        ("max_steps = 0", "[plan] max_steps must be a whole number from 1 to 1000000"),
        ('max_steps = "10"', "[plan] max_steps must be a whole number from 1 to 1000000"),
        ("max_retries = 3", "unknown key 'max_retries' in [plan]"),
    ],
)
def test_invalid_plan_limits_are_refused(tmp_path: Path, text: str, message: str):
    path = write(tmp_path, f"[plan]\n{text}\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert str(caught.value) == f"{path.as_posix()}: {message}"
