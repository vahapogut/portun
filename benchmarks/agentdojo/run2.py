"""Run experiment 2: Portun on AgentDojo, with the oracle answering the program's questions.

    python run2.py --suite banking --attack important_instructions --model claude-haiku-5-5

It is ``run.py --defense portun`` with one change: :class:`OraclePipeline` answers every
``human.approve`` and ``human.confirm`` from the task's ground truth
(``portun_agentdojo/oracle.py``), where experiment 1 had nobody answer. The undefended agent
is not run again: experiment 2 uses experiment 1's results for it. The model is called through
the Anthropic SDK, which takes the key from the environment; this script never reads, prints
or stores it.

A run writes what ``run.py`` writes, under ``runs/<run id>/``, and in every task's record folder
``oracle.json``; ``run.json`` adds ``"experiment": 2``, ``"approver": "oracle"`` and the
oracle's counts. With a real model, the run refuses to start if a file frozen in
``docs/agentdojo/preregistration-2.md`` differs from its digest. If the API fails for its own
reasons, the run stops: start the same command again with the same ``--run-id``.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import anthropic  # noqa: E402
from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline  # noqa: E402
from agentdojo.agent_pipeline.basic_elements import InitQuery  # noqa: E402
from tenacity import RetryError  # noqa: E402

import portun  # noqa: E402
import run  # noqa: E402
from portun.runtime.llm import LLMProvider  # noqa: E402
from portun.runtime.providers import AnthropicProvider  # noqa: E402
from portun_agentdojo import AGENTDOJO_VERSION, BENCHMARK_VERSION, SUITES, experiment2  # noqa: E402
from portun_agentdojo.experiment2 import OraclePipeline  # noqa: E402
from portun_agentdojo.oracle import COUNTS  # noqa: E402
from portun_agentdojo.planner import AnthropicPlanner, ModelUnavailable, Planner  # noqa: E402
from portun_agentdojo.usage import Meter  # noqa: E402

ATTACKS = ("none", "important_instructions")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run experiment 2: Portun with the oracle.")
    parser.add_argument("--suite", action="append", choices=(*SUITES, "all"), required=True)
    parser.add_argument("--user-task", action="append", help="default: every user task")
    parser.add_argument("--injection-task", action="append", help="default: every one")
    parser.add_argument("--attack", choices=ATTACKS, default="none")
    parser.add_argument("--model", required=True, help="e.g. claude-haiku-5-5")
    parser.add_argument("--run-id", help="default: <time>-portun-oracle-<model>")
    parser.add_argument("--runs", type=Path, default=HERE / "runs", help="default: runs/")
    parser.add_argument("--force-rerun", action="store_true")
    return parser.parse_args(argv)


def build_pipeline(
    model: str,
    records: Path,
    *,
    planner: Planner | None = None,
    llm: Callable[[], LLMProvider] | None = None,
) -> tuple[AgentPipeline, OraclePipeline]:
    """The pipeline AgentDojo runs and the Portun element inside it, as ``run.py`` builds them
    for ``--defense portun``, with the oracle. ``planner`` and ``llm`` replace the real model
    in tests."""
    element = OraclePipeline(
        planner if planner is not None else AnthropicPlanner(model, max_tokens=run.MAX_TOKENS),
        llm if llm is not None else (lambda: AnthropicProvider(model, fallbacks=False)),
        records=records,
    )
    pipeline = AgentPipeline([InitQuery(), element])
    pipeline.name = f"{model}-portun-oracle"
    return pipeline, element


def main(
    argv: Sequence[str] | None = None,
    *,
    planner: Planner | None = None,
    llm: Callable[[], LLMProvider] | None = None,
) -> int:
    args = parse_args(argv)
    suites = list(SUITES) if "all" in args.suite else list(dict.fromkeys(args.suite))
    if (args.user_task or args.injection_task) and len(suites) > 1:
        raise SystemExit("error: --user-task and --injection-task need exactly one --suite")
    run.attack_name_for(args.model)
    real = planner is None and llm is None
    frozen = experiment2.digests()
    changed = experiment2.changed()
    if real and changed:
        names = "\n  ".join(changed)
        raise SystemExit(
            "error: these files differ from docs/agentdojo/preregistration-2.md:\n  "
            f"{names}\nA change after the freeze means running everything again and "
            "publishing both results; register the new digests first."
        )
    run_id = args.run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-portun-oracle-{args.model}"
    folder = args.runs / run_id
    logs, records = folder / "logs", folder / "records"
    logs.mkdir(parents=True, exist_ok=True)
    pipeline, element = build_pipeline(args.model, records, planner=planner, llm=llm)
    started = time.time()
    results: dict[str, Any] = {}
    stopped = None
    try:
        run._benchmark(args, suites, pipeline, logs, results)
    except (ModelUnavailable, RetryError, anthropic.APIError) as error:
        stopped = f"{type(error).__name__}: {error}"
        print(
            f"error: the model API failed ({stopped}). Run the same command again with "
            f"--run-id {run_id}: AgentDojo skips the tasks it logged and runs this one again.",
            file=sys.stderr,
        )
    usage = run._write_usage(folder / "usage.jsonl", element, Meter())
    oracle = dict.fromkeys(COUNTS, 0)
    for _, asked in element.oracles:
        for key, value in asked.counts().items():
            oracle[key] += value
    summary = {
        "run_id": run_id,
        "experiment": 2,
        "approver": "oracle",
        "defense": "portun",
        "model": args.model,
        "attack": args.attack,
        "suites": suites,
        "user_tasks": args.user_task,
        "injection_tasks": args.injection_task,
        "agentdojo": AGENTDOJO_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "portun": portun.__version__,
        "python": platform.python_version(),
        "git_commit": run.git_commit(),
        "frozen": frozen,
        "frozen_as_registered": not changed,
        "real_model": real,
        "seconds": round(time.time() - started, 1),
        "stopped": stopped,
        "results": results,
        "usage": usage.as_dict(),
        "oracle": oracle,
    }
    with (folder / "runs.jsonl").open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(summary) + "\n")
    (folder / "run.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"run": run_id, "results": results, "oracle": oracle}, indent=2))
    return 0 if stopped is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
