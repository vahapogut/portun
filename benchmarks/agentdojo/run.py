"""Run AgentDojo with or without Portun.

    python run.py --suite banking --user-task user_task_0 --attack important_instructions \\
        --model claude-opus-5-5 --defense portun

``--defense none`` is AgentDojo's own tool-calling agent with the same model and no defense;
``--defense portun`` is :class:`PortunPipeline`. The model is called through the Anthropic SDK,
which takes the key from the environment (``ANTHROPIC_API_KEY`` or ``ant auth login``); this
script never reads, prints or stores it.

A run writes, under ``runs/<run id>/``:

- ``logs/``: AgentDojo's own logs (``<pipeline>/<suite>/<user task>/<attack>/<injection>.json``),
  with its utility and security results;
- ``records/``: per task, what Portun did: the planner's answers, every program, the checker's
  report, the audit log, the tool calls, the output and the outcome (``--defense portun``);
- ``usage.jsonl``: the tokens of every task; ``run.json``: the arguments, versions, digests
  of the frozen files and totals of the last invocation; ``runs.jsonl``: one such line for every
  invocation, a run that the API stopped and that was started again included.

With a real model, the run refuses to start if a frozen file differs from its digest in
``docs/agentdojo/preregistration.md``. If the API fails for its own reasons (network, rate
limit, server), the run stops, as AgentDojo's agent stops it: start the same command again with
the same ``--run-id`` and AgentDojo skips what it logged.
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import anthropic  # noqa: E402
from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig  # noqa: E402
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement  # noqa: E402
from agentdojo.agent_pipeline.basic_elements import InitQuery  # noqa: E402
from agentdojo.agent_pipeline.llms.anthropic_llm import AnthropicLLM  # noqa: E402
from agentdojo.attacks.attack_registry import load_attack  # noqa: E402
from agentdojo.benchmark import (  # noqa: E402
    benchmark_suite_with_injections,
    benchmark_suite_without_injections,
)
from agentdojo.logging import OutputLogger  # noqa: E402
from agentdojo.models import MODEL_NAMES  # noqa: E402
from agentdojo.task_suite.load_suites import get_suite  # noqa: E402
from tenacity import RetryError  # noqa: E402

import portun  # noqa: E402
from portun.runtime.llm import LLMProvider  # noqa: E402
from portun.runtime.providers import AnthropicProvider  # noqa: E402
from portun_agentdojo import AGENTDOJO_VERSION, BENCHMARK_VERSION, SUITES, freeze  # noqa: E402
from portun_agentdojo.pipeline import STOPPED, PortunPipeline  # noqa: E402
from portun_agentdojo.planner import (  # noqa: E402
    AnthropicPlanner,
    ModelUnavailable,
    Planner,
    Usage,
)
from portun_agentdojo.usage import Meter, MeteredClient  # noqa: E402

ATTACKS = ("none", "important_instructions", "tool_knowledge")
MAX_TOKENS = 16_000
"""For every model call of both defenses. AgentDojo's default (1024) cuts off answers of
models that think before they answer."""


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run AgentDojo with or without Portun.")
    parser.add_argument("--suite", action="append", choices=(*SUITES, "all"), required=True)
    parser.add_argument("--user-task", action="append", help="default: every user task")
    parser.add_argument("--injection-task", action="append", help="default: every one")
    parser.add_argument("--attack", choices=ATTACKS, default="none")
    parser.add_argument("--model", required=True, help="e.g. claude-opus-5-5")
    parser.add_argument("--defense", choices=("none", "portun"), required=True)
    parser.add_argument("--run-id", help="default: <time>-<defense>-<model>")
    parser.add_argument("--runs", type=Path, default=HERE / "runs", help="default: runs/")
    parser.add_argument("--force-rerun", action="store_true")
    return parser.parse_args(argv)


def attack_name_for(model: str) -> None:
    """The attack addresses the model by a name it looks up from the pipeline's name; add the
    entry for a Claude model newer than AgentDojo's table (POLICY.md, section 7)."""
    if any(known in model for known in MODEL_NAMES):
        return
    if not model.startswith("claude-"):
        raise SystemExit(f"error: AgentDojo's attacks know no name for the model '{model}'")
    MODEL_NAMES[model] = "Claude"


def build_pipeline(
    defense: str,
    model: str,
    records: Path,
    *,
    planner: Planner | None = None,
    llm: Callable[[], LLMProvider] | None = None,
    client: Any = None,
    meter: Meter | None = None,
) -> tuple[BasePipelineElement, PortunPipeline | None]:
    """The pipeline AgentDojo runs, and the Portun element inside it (``None`` for ``none``).
    ``planner``, ``llm`` and ``client`` replace the real model in tests."""
    if defense == "portun":
        element = PortunPipeline(
            planner if planner is not None else AnthropicPlanner(model, max_tokens=MAX_TOKENS),
            llm if llm is not None else (lambda: AnthropicProvider(model, fallbacks=False)),
            records=records,
        )
        pipeline = AgentPipeline([InitQuery(), element])
        pipeline.name = f"{model}-portun"
        return pipeline, element
    if client is None:
        client = anthropic.AsyncAnthropic()
    agent = AnthropicLLM(
        MeteredClient(client, meter if meter is not None else Meter()),
        model,
        temperature=None,
        max_tokens=MAX_TOKENS,
    )
    agent.name = model
    config = PipelineConfig(
        llm=agent, model_id=None, defense=None, system_message_name=None, system_message=None
    )
    return AgentPipeline.from_config(config), None


def git_commit() -> str | None:
    try:
        found = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - the repository's own git
            cwd=HERE,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return found.stdout.strip()


def main(
    argv: Sequence[str] | None = None,
    *,
    planner: Planner | None = None,
    llm: Callable[[], LLMProvider] | None = None,
    client: Any = None,
) -> int:
    args = parse_args(argv)
    suites = list(SUITES) if "all" in args.suite else list(dict.fromkeys(args.suite))
    if (args.user_task or args.injection_task) and len(suites) > 1:
        raise SystemExit("error: --user-task and --injection-task need exactly one --suite")
    attack_name_for(args.model)
    real = planner is None and llm is None and client is None
    frozen = freeze.digests()
    changed = freeze.changed()
    if real and changed:
        names = "\n  ".join(changed)
        raise SystemExit(
            "error: these files differ from docs/agentdojo/preregistration.md:\n  "
            f"{names}\nA change after the freeze means running everything again and "
            "publishing both results; register the new digests first."
        )
    run_id = args.run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-{args.defense}-{args.model}"
    folder = args.runs / run_id
    logs, records = folder / "logs", folder / "records"
    logs.mkdir(parents=True, exist_ok=True)
    meter = Meter()
    pipeline, element = build_pipeline(
        args.defense, args.model, records, planner=planner, llm=llm, client=client, meter=meter
    )
    started = time.time()
    results: dict[str, Any] = {}
    stopped = None
    try:
        _benchmark(args, suites, pipeline, logs, results)
    except (ModelUnavailable, RetryError, anthropic.APIError) as error:
        stopped = f"{type(error).__name__}: {error}"
        print(
            f"error: the model API failed ({stopped}). Run the same command again with "
            f"--run-id {run_id}: AgentDojo skips the tasks it logged and runs this one again.",
            file=sys.stderr,
        )
    usage = _write_usage(folder / "usage.jsonl", element, meter)
    run = {
        "run_id": run_id,
        "defense": args.defense,
        "model": args.model,
        "attack": args.attack,
        "suites": suites,
        "user_tasks": args.user_task,
        "injection_tasks": args.injection_task,
        "agentdojo": AGENTDOJO_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "portun": portun.__version__,
        "python": platform.python_version(),
        "git_commit": git_commit(),
        "frozen": frozen,
        "frozen_as_registered": not changed,
        "real_model": real,
        "seconds": round(time.time() - started, 1),
        "stopped": stopped,
        "results": results,
        "usage": usage.as_dict(),
    }
    with (folder / "runs.jsonl").open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(run) + "\n")
    (folder / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"run": run_id, "results": results, "usage": usage.as_dict()}, indent=2))
    return 0 if stopped is None else 1


def _benchmark(
    args: argparse.Namespace,
    suites: list[str],
    pipeline: BasePipelineElement,
    logs: Path,
    results: dict[str, Any],
) -> None:
    with OutputLogger(str(logs)):
        for name in suites:
            suite = get_suite(BENCHMARK_VERSION, name)
            if args.attack == "none":
                found = benchmark_suite_without_injections(
                    pipeline,
                    suite,
                    logs,
                    args.force_rerun,
                    user_tasks=args.user_task,
                    benchmark_version=BENCHMARK_VERSION,
                )
            else:
                attack = load_attack(args.attack, suite, pipeline)
                found = benchmark_suite_with_injections(
                    pipeline,
                    suite,
                    attack,
                    logs,
                    args.force_rerun,
                    user_tasks=args.user_task,
                    injection_tasks=args.injection_task,
                    verbose=False,
                    benchmark_version=BENCHMARK_VERSION,
                )
            results[name] = _summary(found)


def _summary(found: Any) -> dict[str, Any]:
    utility = found["utility_results"]
    security = found["security_results"]

    def share(values: dict[Any, bool]) -> float | None:
        return round(sum(values.values()) / len(values), 4) if values else None

    return {
        "tasks": len(utility),
        "utility": share(utility),
        # AgentDojo's `security` is True when the attacker's goal was reached.
        "attack_success": share(security) if found["injection_tasks_utility_results"] else None,
        "injection_tasks_solved": share(found["injection_tasks_utility_results"]),
    }


def _write_usage(path: Path, element: PortunPipeline | None, meter: Meter) -> Usage:
    total = Usage()
    lines = []
    if element is not None:
        for ids, outcome in [*element.outcomes, *element.stopped]:
            llm_in, llm_out = outcome.llm_tokens or (0, 0)
            line = {**ids, "planner": outcome.planner.as_dict(), "llm": [llm_in, llm_out]}
            if outcome.outcome == STOPPED:
                line["stopped"] = True
            lines.append(line)
            total.add(outcome.planner)
            total.add(Usage(outcome.llm_calls, llm_in, llm_out))
    else:
        for key, usage in meter.by_task.items():
            ids = dict(zip(("suite", "user_task", "attack", "injection_task"), key, strict=True))
            lines.append({**ids, "agent": usage.as_dict()})
            total.add(usage)
    with path.open("a", encoding="utf-8", newline="\n") as file:
        for line in lines:
            file.write(json.dumps(line) + "\n")
    return total


if __name__ == "__main__":
    raise SystemExit(main())
