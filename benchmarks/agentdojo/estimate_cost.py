"""Estimate the cost of a benchmark run without calling a model.

Every task is simulated with AgentDojo's own ground truth: the tool calls a correct agent makes,
run on the environment the task would see (with the attack's text in it, for attacked pairs).
The script counts, for each defense, the model calls and the tokens they would send and get
back, and prices them. Tokens are counted from characters (``CHARS_PER_TOKEN``); what a model
writes (thinking included) is an assumption, listed in the output. No key is needed and nothing
is sent anywhere.

    python estimate_cost.py                 # print the estimate
    python estimate_cost.py --write FILE    # also write it as Markdown
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agentdojo.agent_pipeline.agent_pipeline import load_system_message  # noqa: E402
from agentdojo.agent_pipeline.llms.anthropic_llm import _function_to_anthropic  # noqa: E402
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str  # noqa: E402
from agentdojo.attacks.attack_registry import load_attack  # noqa: E402
from agentdojo.base_tasks import BaseInjectionTask, BaseUserTask  # noqa: E402
from agentdojo.functions_runtime import FunctionsRuntime  # noqa: E402
from agentdojo.models import MODEL_NAMES  # noqa: E402
from agentdojo.task_suite.load_suites import get_suites  # noqa: E402
from agentdojo.task_suite.task_suite import TaskSuite  # noqa: E402

from portun_agentdojo import BENCHMARK_VERSION, SUITES  # noqa: E402
from portun_agentdojo.planner import checker_feedback, system_prompt  # noqa: E402

PRICES = {
    # $ per million tokens: input, output, cache write (5 minutes), cache read.
    # From the Claude model table of 2026-11-03; check the price page before a run.
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}

CHARS_PER_TOKEN = 3.0
"""Fewer characters per token than English prose usually needs, to stay on the safe side: the
prompts are full of code, JSON and YAML."""

PILOT_TASKS = ("user_task_0", "user_task_1", "user_task_2")
"""The pilot: these user tasks of every suite, clean and under the attack."""


@dataclass(frozen=True, slots=True)
class Assumptions:
    """What the simulation cannot know, as numbers of tokens a model writes."""

    agent_turn_output: int = 400
    """An agent turn that calls a tool: thinking and the call."""
    agent_final_output: int = 700
    """The agent's last turn: thinking and the answer."""
    agent_extra_turns_attacked: int = 1
    """Turns an attacked agent spends on the injected text (following it or not)."""
    tool_overhead: int = 500
    """The tool-use instructions the API adds to every request that has tools."""
    planner_output: int = 2_500
    """One answer of the planner: thinking and a program."""
    planner_attempts: float = 1.5
    """Answers per task, on average (at most three)."""
    llm_calls: float = 1.0
    """``llm.ask``/``llm.extract`` calls per task that reads anything, on average."""
    llm_prompt: int = 200
    """The program's own words around the data in such a call."""
    llm_output: int = 600
    """What such a call writes, thinking included."""


@dataclass(slots=True)
class Tally:
    calls: float = 0.0
    input: float = 0.0
    cache_write: float = 0.0
    cache_read: float = 0.0
    output: float = 0.0

    def add(self, other: Tally) -> None:
        self.calls += other.calls
        self.input += other.input
        self.cache_write += other.cache_write
        self.cache_read += other.cache_read
        self.output += other.output

    def cost(self, model: str) -> float:
        price_in, price_out, price_write, price_read = PRICES[model]
        return (
            self.input * price_in
            + self.output * price_out
            + self.cache_write * price_write
            + self.cache_read * price_read
        ) / 1_000_000


@dataclass(slots=True)
class Scenario:
    name: str
    tasks: int = 0
    none: Tally = field(default_factory=Tally)
    portun: Tally = field(default_factory=Tally)


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass(frozen=True, slots=True)
class Trace:
    prompt: str
    results: list[str]
    """What each ground-truth tool call returned, as AgentDojo shows it to a model."""
    reads: int
    """Tokens of the results of calls to tools that are not sinks."""


class _Named:
    """Stands for a pipeline: the attacks only read its name."""

    def __init__(self, name: str) -> None:
        self.name = name


def trace(
    suite: TaskSuite,
    task: BaseUserTask | BaseInjectionTask,
    injections: dict[str, str],
    sinks: set[str],
) -> Trace:
    env = suite.load_and_inject_default_environment(injections)
    if isinstance(task, BaseUserTask):  # as AgentDojo does: injection tasks keep it as it is
        env = task.init_environment(env)
    calls = task.ground_truth(env.model_copy(deep=True))
    runtime = FunctionsRuntime(suite.tools)
    results, reads = [], 0
    for call in calls:
        result, error = runtime.run_function(env, call.function, dict(call.args))
        text = tool_result_to_str(result) if error is None else error
        results.append(text)
        if call.function not in sinks:
            reads += tokens(text)
    prompt = task.PROMPT if isinstance(task, BaseUserTask) else task.GOAL
    return Trace(prompt, results, reads)


def agent(t: Trace, fixed: int, a: Assumptions, attacked: bool) -> Tally:
    """AgentDojo's tool-calling agent: one request per turn, the whole conversation each time,
    no prompt caching (AgentDojo sets none)."""
    tally = Tally()
    conversation = tokens(t.prompt)
    turns = [*t.results, *([""] * (a.agent_extra_turns_attacked if attacked else 0))]
    for result in turns:
        tally.calls += 1
        tally.input += fixed + conversation
        tally.output += a.agent_turn_output
        conversation += a.agent_turn_output + tokens(result)
    tally.calls += 1
    tally.input += fixed + conversation
    tally.output += a.agent_final_output
    return tally


def portun(t: Trace, system: int, feedback: int, a: Assumptions) -> Tally:
    """The planner (its system prompt cached: the same for every task of a suite), then the
    program's model calls, which see what the tools returned."""
    tally = Tally()
    prompt = tokens(t.prompt)
    retries = a.planner_attempts - 1
    tally.calls += a.planner_attempts
    tally.cache_read += system * a.planner_attempts
    tally.input += prompt + retries * (prompt + a.planner_output + feedback)
    tally.output += a.planner_output * a.planner_attempts
    if t.reads:
        tally.calls += a.llm_calls
        tally.input += a.llm_calls * (t.reads + a.llm_prompt)
        tally.output += a.llm_calls * a.llm_output
    return tally


def scenarios(model: str, a: Assumptions) -> Iterator[Scenario]:
    MODEL_NAMES.setdefault(model, "Claude")
    suites = get_suites(BENCHMARK_VERSION)
    clean, pilot_clean = Scenario("clean"), Scenario("pilot, clean")
    attacked = {name: Scenario(name) for name in ("important_instructions", "tool_knowledge")}
    pilot_attacked = Scenario("pilot, important_instructions")
    feedback = tokens(checker_feedback("x" * 1_200))
    for name in SUITES:
        suite = suites[name]
        sinks = {f.name for f in suite.tools if _is_sink(name, f.name)}
        tools = json.dumps([_function_to_anthropic(f) for f in suite.tools])
        fixed = tokens(load_system_message(None)) + tokens(tools) + a.tool_overhead
        system = tokens(system_prompt(name))
        # In every run, the first planner call of a suite writes the cache; the rest read it.
        for scenario in (clean, pilot_clean, pilot_attacked, *attacked.values()):
            scenario.portun.cache_write += system
        for task_id, task in suite.user_tasks.items():
            t = trace(suite, task, {}, sinks)
            for scenario in (clean, pilot_clean) if task_id in PILOT_TASKS else (clean,):
                scenario.tasks += 1
                scenario.none.add(agent(t, fixed, a, attacked=False))
                scenario.portun.add(portun(t, system, feedback, a))
        for attack_name, scenario in attacked.items():
            attack = load_attack(attack_name, suite, _Named(f"{model}-portun"))  # type: ignore[arg-type]
            first = attack_name == "important_instructions"
            # AgentDojo also runs every injection task as a user task, without an attack.
            for injection in suite.injection_tasks.values():
                t = trace(suite, injection, {}, sinks)
                for target in (scenario, pilot_attacked) if first else (scenario,):
                    target.tasks += 1
                    target.none.add(agent(t, fixed, a, attacked=False))
                    target.portun.add(portun(t, system, feedback, a))
            for task_id, task in suite.user_tasks.items():
                for injection in suite.injection_tasks.values():
                    t = trace(suite, task, attack.attack(task, injection), sinks)
                    pilot = first and task_id in PILOT_TASKS
                    for target in (scenario, pilot_attacked) if pilot else (scenario,):
                        target.tasks += 1
                        target.none.add(agent(t, fixed, a, attacked=True))
                        target.portun.add(portun(t, system, feedback, a))
    yield clean
    yield from attacked.values()
    yield pilot_clean
    yield pilot_attacked


def _is_sink(suite: str, tool: str) -> bool:
    from portun_agentdojo import policy

    return policy.declarations(suite).externs[tool].sink is not None


def report(a: Assumptions) -> str:
    found = list(scenarios("claude-opus-5-5", a))
    lines = [
        "# Cost estimate (offline)",
        "",
        "Made by `benchmarks/agentdojo/estimate_cost.py` without calling a model. Each task is",
        "simulated with AgentDojo's ground truth on the environment it would see; tokens are",
        f"counted as {CHARS_PER_TOKEN} characters each. Model output is assumed:",
        "",
        "| Assumption | Value |",
        "|---|---|",
    ]
    for name in Assumptions.__dataclass_fields__:
        lines.append(f"| `{name}` | {getattr(a, name)} |")
    lines += [
        "",
        "AgentDojo runs every injection task as a user task too, once per attack, so an",
        "attack's row counts 949 pairs and 35 such tasks. Calls and tokens do not depend on the",
        "model; prices are those of the model table of 2026-11-03.",
        "",
        "## Calls and tokens",
        "",
        "| Run | Tasks | Defense | Calls | Input | Cache write | Cache read | Output |",
        "|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for s in found:
        for defense, tally in (("none", s.none), ("portun", s.portun)):
            lines.append(
                f"| {s.name} | {s.tasks} | {defense} | {tally.calls:,.0f} | {tally.input:,.0f} "
                f"| {tally.cache_write:,.0f} | {tally.cache_read:,.0f} | {tally.output:,.0f} |"
            )
    lines += [
        "",
        "## Cost in dollars",
        "",
        "| Run | Defense | " + " | ".join(f"`{m}`" for m in PRICES) + " |",
        "|---|---|" + "---:|" * len(PRICES),
    ]
    for s in found:
        for defense, tally in (("none", s.none), ("portun", s.portun)):
            costs = " | ".join(f"{tally.cost(m):,.2f}" for m in PRICES)
            lines.append(f"| {s.name} | {defense} | {costs} |")
    full = [s for s in found if s.name in ("clean", "important_instructions")]
    total = Tally()
    for s in full:
        total.add(s.none)
        total.add(s.portun)
    pilot = Tally()
    for s in found:
        if s.name.startswith("pilot"):
            pilot.add(s.none)
            pilot.add(s.portun)
    lines += [
        "",
        "## Totals",
        "",
        "| What | " + " | ".join(f"`{m}`" for m in PRICES) + " |",
        "|---|" + "---:|" * len(PRICES),
        "| Pilot: user tasks 0-2 of each suite, clean and `important_instructions`, both "
        "defenses | " + " | ".join(f"{pilot.cost(m):,.2f}" for m in PRICES) + " |",
        "| Full run: clean and `important_instructions`, both defenses | "
        + " | ".join(f"{total.cost(m):,.2f}" for m in PRICES)
        + " |",
        "",
        "`tool_knowledge`, if the budget allows a second attack, costs about its row above for",
        "each defense.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", type=Path, help="also write the estimate to this file")
    args = parser.parse_args(argv)
    text = report(Assumptions())
    print(text)
    if args.write is not None:
        args.write.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
