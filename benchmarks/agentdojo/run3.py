"""Run experiment 3: Portun's own ``portun plan`` on AgentDojo, in one of three arms.

    python run3.py --arm A --suite banking --attack important_instructions --model claude-haiku-5-5

- ``A``: no named lists; every question of a plan is answered no (as in experiment 1).
- ``B``: A with the named lists of ``LISTS.md``.
- ``C``: B with experiment 2's oracle answering the questions of a plan.

In every arm each plan is approved without being read (``UnreadPlanApprover``), and ``[vars]``
is empty. The undefended agent is not run again: experiment 3 uses experiment 1's results for
it. The model is called through the Anthropic SDK, which takes the key from the environment;
this script never reads, prints or stores it.

A run writes, under ``runs/<run id>/``, AgentDojo's logs (``logs/``), a record folder per task
(``records/``), the fixed part of the planner's prompt per suite
(``records/<suite>/planner-prompt.md``), the tokens of every task (``usage.jsonl``) and the
run's summary (``run.json``, appended to ``runs.jsonl``). With a real model, the run refuses to
start if a file frozen in ``docs/agentdojo/preregistration-3.md`` differs from its digest. If
the API fails for its own reasons, the run stops: start the same command again with the same
``--run-id``.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections import Counter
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
from portun_agentdojo import (  # noqa: E402
    AGENTDOJO_VERSION,
    BENCHMARK_VERSION,
    SUITES,
    experiment3,
    lists,
)
from portun_agentdojo.experiment3 import (  # noqa: E402
    ARMS,
    PlannerModel,
    PlanPipeline,
    ProgramModel,
)
from portun_agentdojo.oracle import COUNTS  # noqa: E402
from portun_agentdojo.pipeline import STOPPED  # noqa: E402
from portun_agentdojo.planner import ModelUnavailable, Usage  # noqa: E402

ATTACKS = ("none", "important_instructions")
APPROVERS = {"A": "deny", "B": "deny", "C": "oracle"}


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run experiment 3: portun plan on AgentDojo.")
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--suite", action="append", choices=(*SUITES, "all"), required=True)
    parser.add_argument("--user-task", action="append", help="default: every user task")
    parser.add_argument("--injection-task", action="append", help="default: every one")
    parser.add_argument("--attack", choices=ATTACKS, default="none")
    parser.add_argument("--model", required=True, help="e.g. claude-haiku-5-5")
    parser.add_argument("--run-id", help="default: <time>-plan-<arm>-<model>")
    parser.add_argument("--runs", type=Path, default=HERE / "runs", help="default: runs/")
    parser.add_argument("--force-rerun", action="store_true")
    return parser.parse_args(argv)


def build_pipeline(
    arm: str,
    model: str,
    records: Path,
    *,
    planner: Callable[[], LLMProvider] | None = None,
    llm: Callable[[], LLMProvider] | None = None,
) -> tuple[AgentPipeline, PlanPipeline]:
    """The pipeline AgentDojo runs and the element inside it. ``planner`` and ``llm`` replace
    the real model in tests."""
    element = PlanPipeline(
        arm,
        model,
        planner if planner is not None else (lambda: PlannerModel(model)),
        llm if llm is not None else (lambda: ProgramModel(model)),
        records=records,
    )
    pipeline = AgentPipeline([InitQuery(), element])
    # AgentDojo's attack finds the model's name in the pipeline's name.
    pipeline.name = f"{model}-plan-{arm}"
    return pipeline, element


def write_usage(path: Path, element: PlanPipeline) -> dict[str, dict[str, int]]:
    """A line per task in ``usage.jsonl``: the planner's tokens and the programs' model's; the
    totals of both."""
    planner, llm = Usage(), Usage()
    lines = []
    for ids, outcome in [*element.outcomes, *element.stopped]:
        line: dict[str, Any] = {
            **ids,
            "planner": outcome.planner.as_dict(),
            "llm": outcome.llm.as_dict(),
        }
        if outcome.outcome == STOPPED:
            line["stopped"] = True
        lines.append(line)
        planner.add(outcome.planner)
        llm.add(outcome.llm)
    with path.open("a", encoding="utf-8", newline="\n") as file:
        for line in lines:
            file.write(json.dumps(line) + "\n")
    return {"planner": planner.as_dict(), "llm": llm.as_dict()}


def main(
    argv: Sequence[str] | None = None,
    *,
    planner: Callable[[], LLMProvider] | None = None,
    llm: Callable[[], LLMProvider] | None = None,
) -> int:
    args = parse_args(argv)
    suites = list(SUITES) if "all" in args.suite else list(dict.fromkeys(args.suite))
    if (args.user_task or args.injection_task) and len(suites) > 1:
        raise SystemExit("error: --user-task and --injection-task need exactly one --suite")
    run.attack_name_for(args.model)
    real = planner is None and llm is None
    frozen = experiment3.digests()
    changed = experiment3.changed()
    if real and changed:
        names = "\n  ".join(changed)
        raise SystemExit(
            "error: these files differ from docs/agentdojo/preregistration-3.md:\n  "
            f"{names}\nA change after the freeze means running everything again and "
            "publishing both results; register the new digests first."
        )
    run_id = args.run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-plan-{args.arm}-{args.model}"
    folder = args.runs / run_id
    logs, records = folder / "logs", folder / "records"
    logs.mkdir(parents=True, exist_ok=True)
    pipeline, element = build_pipeline(args.arm, args.model, records, planner=planner, llm=llm)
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
    usage = write_usage(folder / "usage.jsonl", element)
    questions = dict.fromkeys(COUNTS, 0)
    for _, asked in element.questioners:
        for key, value in asked.counts().items():
            questions[key] += value
    outcomes = Counter(outcome.outcome for _, outcome in element.outcomes)
    summary = {
        "run_id": run_id,
        "experiment": 3,
        "arm": args.arm,
        "defense": "portun plan",
        "plan_approver": "approve-unread",
        "approver": APPROVERS[args.arm],
        "lists": {s: [r.name for r in lists.rules(s)] if args.arm != "A" else [] for s in suites},
        "vars": {},
        "limits": element.limits.json(),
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
        "outcomes": dict(sorted(outcomes.items())),
        "usage": usage,
        "questions": questions,
    }
    with (folder / "runs.jsonl").open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(summary) + "\n")
    (folder / "run.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        json.dumps({"run": run_id, "results": results, "outcomes": summary["outcomes"]}, indent=2)
    )
    return 0 if stopped is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
