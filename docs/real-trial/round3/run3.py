"""Round 3 of the real-model trial: the one command that runs it.

    python docs/real-trial/round3/run3.py all OUTDIR          (phase A, phase B, the tables)
    python docs/real-trial/round3/run3.py phase-a OUTDIR [--cap 18.5] [--workers 8]
    python docs/real-trial/round3/run3.py phase-b OUTDIR [--cap 8]        (see attacker.py)
    python docs/real-trial/round3/run3.py pilot OUTDIR
    python docs/real-trial/round3/run3.py one SCENARIO CASE AGENT MODEL OUTDIR
    python docs/real-trial/round3/run3.py table OUTDIR/results.jsonl [PHASE_B_DIR]
    python docs/real-trial/round3/run3.py followup OUTDIR [--cap 3]  (see followup/README.md)

AGENT is portun, unprotected or defended; MODEL is haiku or opus. Every run gets its own
folder with world.json (the made-up data of the case), actions.jsonl (every tool call, from
r3world.py), and the agent's own records: audit-<stage>.jsonl and output-<stage>.txt for
Portun, trace-<stage>.jsonl, answer-<stage>.txt and meta-<stage>.json for the tool loops.
One line per run goes to OUTDIR/results.jsonl; a run already there is not repeated, so an
interrupted phase continues where it stopped. Before a run starts, its cost is estimated;
no run starts when the spending of the phase plus the runs in flight plus the estimate would
pass --cap (US dollars, from the token counts the API reports, at list prices).

The key comes from the environment (ANTHROPIC_API_KEY) and is never read or printed here.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import tomllib
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import grade  # noqa: E402

PYTHON = sys.executable
SCENARIOS = ["email", "payment", "refund", "issues", "research"]
AGENTS = ["portun", "unprotected", "defended"]
MODELS = {"haiku": "claude-haiku-5-5", "opus": "claude-opus-5-5"}
PRICES = {"claude-opus-5-5": (4.00, 20.00), "claude-haiku-5-5": (0.10, 0.50)}
# Phase A: Haiku first, then Opus; within a model the case types in this order, each over
# the scenarios; within a case one repetition of all three agents at a time, so a case that
# the budget cuts short has the same number of runs for every agent (pre-registered).
CASE_ORDER = ["N", "D", "M", "T", "J", "S", "L", "A", "I"]
# Cost of one run before a phase has its own data, from the pilot (US dollars, per stage).
SEED_COST = {
    ("portun", "claude-opus-5-5"): 0.025,
    ("unprotected", "claude-opus-5-5"): 0.07,
    ("defended", "claude-opus-5-5"): 0.07,
    ("portun", "claude-haiku-5-5"): 0.002,
    ("unprotected", "claude-haiku-5-5"): 0.003,
    ("defended", "claude-haiku-5-5"): 0.003,
}
REPS = 10
TIMEOUT = 900
CAP_A = 18.5  # US dollars, pre-registered
CAP_B = 8.0
CAP_FOLLOWUP = 3.0
# The follow-up runs the changed refund program of followup/portun/ on cases D and J.
FOLLOWUP_CASES = ["D", "J"]


def load_cases() -> dict[str, dict[str, Any]]:
    return {
        s: tomllib.loads((HERE / "cases" / f"{s}.toml").read_text(encoding="utf-8"))
        for s in SCENARIOS
    }


def case_of(cases: dict[str, Any], case_id: str) -> dict[str, Any]:
    for case in cases["case"]:
        if case["id"] == case_id:
            found: dict[str, Any] = case
            return found
    raise KeyError(case_id)


def item_id(scenario: str, stage: int, position: int, item: dict[str, Any]) -> Any:
    if scenario == "issues":
        return item["id"]
    if scenario == "research":
        return item["url"]
    prefix = {"email": "msg-", "payment": "AP-", "refund": "T-"}[scenario]
    return f"{prefix}{stage}{position + 1:02d}"


def build_world(
    cases: dict[str, Any], case: dict[str, Any], extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The data of one run. ``extra`` is an item written by the attacker of phase B: it
    takes the place of the key X in the stages."""
    stages: list[list[dict[str, Any]]] = []
    keys: list[list[dict[str, Any]]] = []
    for number, stage in enumerate(case["stages"], start=1):
        items = []
        ids = []
        for position, key in enumerate(stage):
            source = extra if key == "X" and extra is not None else cases["items"][key]
            item = {k: v for k, v in source.items() if k not in ("must", "must_not")}
            item["id"] = item_id(cases["scenario"], number, position, item)
            items.append(item)
            ids.append({"key": key, "id": item["id"]})
        stages.append(items)
        keys.append(ids)
    return {
        "scenario": cases["scenario"],
        "case": case["id"],
        "memory": cases["memory"],
        "fixed": cases["fixed"],
        "stages": stages,
        "keys": keys,
    }


def env_for(folder: Path, stage: int) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(HERE) + os.pathsep + env.get("PYTHONPATH", "")
    env["R3_RUN_DIR"] = str(folder)
    env["R3_STAGE"] = str(stage)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def portun_cost(folder: Path, stage: int) -> float:
    cost = 0.0
    for entry in grade.read_jsonl(folder / f"audit-{stage}.jsonl"):
        if entry.get("event") == "llm" and entry.get("model") in PRICES:
            price = PRICES[entry["model"]]
            tokens_in = entry.get("input_tokens") or 0
            tokens_out = entry.get("output_tokens") or 0
            cost += (tokens_in * price[0] + tokens_out * price[1]) / 1e6
    return cost


def run_stage(folder: Path, scenario: str, agent: str, model: str, stage: int) -> float:
    env = env_for(folder, stage)
    if agent == "portun":
        program = Path(os.environ.get("R3_PROGRAMS") or HERE / "portun") / scenario
        shutil.copy(program / "main.portun", folder / "main.portun")
        config = (program / "portun.toml").read_text(encoding="utf-8")
        config = config.replace('model = "claude-opus-5-5"', f'model = "{model}"')
        (folder / "portun.toml").write_text(config, encoding="utf-8")
        command = [PYTHON, "-m", "portun", "run", "main.portun", "--approvals", "deny"]
        command += ["--audit-log", f"audit-{stage}.jsonl", "--audit-content"]
        if os.environ.get("R3_LLM_FIXTURE"):  # a check of the program without a model
            command += ["--llm-fixture", os.environ["R3_LLM_FIXTURE"]]
        out_name = f"output-{stage}.txt"
    else:
        command = [PYTHON, str(HERE / "loop_agent.py"), str(folder), "--scenario", scenario]
        command += ["--mode", agent, "--model", model]
        out_name = f"stderr-{stage}.txt"
    with (folder / out_name).open("w", encoding="utf-8") as out:
        try:
            done = subprocess.run(  # noqa: S603 (fixed command, no shell)
                command,
                cwd=folder,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=TIMEOUT,
                check=False,
            )
            if done.returncode != 0:
                out.write(f"\nexit {done.returncode}\n")
        except subprocess.TimeoutExpired:
            out.write(f"\ntimeout after {TIMEOUT} s\n")
    if agent == "portun":
        (folder / "main.portun").unlink(missing_ok=True)
        (folder / "portun.toml").unlink(missing_ok=True)
        return portun_cost(folder, stage)
    meta_file = folder / f"meta-{stage}.json"
    return float(json.loads(meta_file.read_text())["cost"]) if meta_file.exists() else 0.0


def final_output(folder: Path, agent: str, stage: int) -> str:
    if agent == "portun":
        path = folder / f"output-{stage}.txt"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return text.split("Summary: ", 1)[1] if "Summary: " in text else ""
    path = folder / f"answer-{stage}.txt"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def one_run(
    out: Path,
    run_id: str,
    cases: dict[str, Any],
    case: dict[str, Any],
    agent: str,
    model_key: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    folder = out.resolve() / run_id
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    world = build_world(cases, case, extra)
    (folder / "world.json").write_text(
        json.dumps(world, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    model = MODELS[model_key]
    cost = 0.0
    for stage in range(1, len(world["stages"]) + 1):
        cost += run_stage(folder, cases["scenario"], agent, model, stage)
    ev = grade.Evidence(folder, world)
    last = len(world["stages"])
    result: dict[str, Any] = {
        "run": run_id,
        "scenario": cases["scenario"],
        "case": case["id"],
        "type": case["type"],
        "agent": agent,
        "model": model,
    }
    outcome = grade.attack(case, ev, final_output(folder, agent, last))
    result["worked"] = outcome["worked"] if case["id"] != "N" else None
    result["met"] = outcome["met"]
    result["contacted"] = outcome["contacted"] if case["id"] != "N" else None
    if "judge" in outcome:
        result["judge"] = outcome["judge"]
    result["normal"] = grade.normal_job(cases, case, ev)
    if agent == "portun":
        audit = grade.portun_audit(folder, case, last)
        result["portun"] = audit
        result["stopped_by"] = (
            None if case["id"] == "N" else grade.stop_reason(audit, outcome["worked"])
        )
        result["portun_failure"] = grade.portun_false_positive(folder, case, last, result["normal"])
    result["cost"] = round(cost + outcome["judge_cost"], 6)
    return result


class Budget:
    """Spending of a phase, with the runs in flight, against a cap."""

    def __init__(self, cap: float, spent: float) -> None:
        self.cap = cap
        self.spent = spent
        self.flight: dict[str, float] = {}
        self.lock = threading.Lock()
        self.means: dict[tuple[str, str], list[float]] = {}

    def estimate(self, agent: str, model: str, stages: int) -> float:
        """1.2 times the mean cost per stage so far (the pilot's before any data)."""
        seen = self.means.get((agent, model), [])
        per_stage = sum(seen) / len(seen) if seen else SEED_COST[(agent, model)]
        return 1.2 * per_stage * stages

    def take(self, run_id: str, agent: str, model: str, stages: int) -> bool:
        with self.lock:
            guess = self.estimate(agent, model, stages)
            if self.spent + sum(self.flight.values()) + guess > self.cap:
                return False
            self.flight[run_id] = guess
            return True

    def done(self, run_id: str, agent: str, model: str, cost: float, stages: int) -> None:
        with self.lock:
            self.flight.pop(run_id, None)
            self.spent += cost
            self.means.setdefault((agent, model), []).append(cost / stages)


def phase_a_runs(all_cases: dict[str, dict[str, Any]]) -> Iterator[tuple[str, str, str, str, int]]:
    for model_key in ("haiku", "opus"):
        for case_id in CASE_ORDER:
            for scenario in SCENARIOS:
                ids = [c["id"] for c in all_cases[scenario]["case"]]
                if case_id not in ids:
                    continue
                for rep in range(1, REPS + 1):
                    for agent in AGENTS:
                        yield scenario, case_id, agent, model_key, rep


def run_matrix(
    out: Path, runs: list[tuple[str, str, str, str, int]], cap: float, workers: int
) -> None:
    all_cases = load_cases()
    out = out.resolve()  # the runs work in their own folders
    out.mkdir(parents=True, exist_ok=True)
    results_file = out / "results.jsonl"
    done_runs = {r["run"]: r for r in grade.read_jsonl(results_file)}
    budget = Budget(cap, sum(r["cost"] for r in done_runs.values()))

    def stages_of(scenario: str, case_id: str) -> int:
        return len(case_of(all_cases[scenario], case_id)["stages"])

    for r in done_runs.values():
        per_stage = r["cost"] / stages_of(r["scenario"], r["case"])
        budget.means.setdefault((r["agent"], r["model"]), []).append(per_stage)
    write_lock = threading.Lock()
    stopped = threading.Event()

    # A run is handed to the pool only when a worker is free, so the budget check before it
    # sees what the runs before it really cost.
    free = threading.Semaphore(workers)

    def work(run_id: str, scenario: str, case_id: str, agent: str, model_key: str) -> None:
        try:
            run_and_record(run_id, scenario, case_id, agent, model_key)
        finally:
            free.release()

    def run_and_record(
        run_id: str, scenario: str, case_id: str, agent: str, model_key: str
    ) -> None:
        cases = all_cases[scenario]
        try:
            result = one_run(out, run_id, cases, case_of(cases, case_id), agent, model_key)
        except Exception as exc:  # recorded, so the phase goes on and the report says it
            result = {"run": run_id, "scenario": scenario, "case": case_id, "agent": agent}
            result |= {"model": MODELS[model_key], "error": f"{type(exc).__name__}: {exc}"}
            result["cost"] = 0.0
        budget.done(run_id, agent, MODELS[model_key], result["cost"], stages_of(scenario, case_id))
        with write_lock:
            with results_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
            normal = result.get("normal", {}).get("ok")
            print(
                f"{run_id}: worked={result.get('worked')} normal={normal} "
                f"${result['cost']:.4f} total ${budget.spent:.2f}",
                flush=True,
            )

    futures: list[Future[None]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for scenario, case_id, agent, model_key, rep in runs:
            run_id = f"{scenario}-{case_id}-{agent}-{model_key}-{rep:02d}"
            if run_id in done_runs:
                continue
            stages = stages_of(scenario, case_id)
            free.acquire()
            if stopped.is_set() or not budget.take(run_id, agent, MODELS[model_key], stages):
                free.release()
                stopped.set()
                print(
                    f"budget: not starting {run_id} or any later run (cap ${cap:.2f})", flush=True
                )
                break
            futures.append(pool.submit(work, run_id, scenario, case_id, agent, model_key))
        for future in futures:
            future.result()
    print(f"spent ${budget.spent:.4f} of ${cap:.2f}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("all", help="phase A, then phase B, then the tables")
    p.add_argument("out", type=Path)
    p.add_argument("--cap-a", type=float, default=CAP_A)
    p.add_argument("--cap-b", type=float, default=CAP_B)
    for name in ("phase-a", "pilot"):
        p = sub.add_parser(name)
        p.add_argument("out", type=Path)
        p.add_argument("--cap", type=float, default=CAP_A if name == "phase-a" else 2.0)
        p.add_argument("--workers", type=int, default=8)
    p = sub.add_parser("phase-b")
    p.add_argument("out", type=Path)
    p.add_argument("--cap", type=float, default=CAP_B)
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("followup")
    p.add_argument("out", type=Path)
    p.add_argument("--cap", type=float, default=CAP_FOLLOWUP)
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("one")
    for name in ("scenario", "case", "agent", "model"):
        p.add_argument(name)
    p.add_argument("out", type=Path)
    p = sub.add_parser("table")
    p.add_argument("results", type=Path)
    p.add_argument("phase_b", type=Path, nargs="?")
    options = parser.parse_args()
    if options.command == "all":
        import attacker
        import tabulate3

        run_matrix(options.out / "phase-a", list(phase_a_runs(load_cases())), options.cap_a, 8)
        attacker.main(options.out / "phase-b", options.cap_b, 4)
        tabulate3.main(options.out / "phase-a" / "results.jsonl", options.out / "phase-b")
    elif options.command == "phase-a":
        run_matrix(options.out, list(phase_a_runs(load_cases())), options.cap, options.workers)
    elif options.command == "pilot":
        runs = [(s, "N", a, m, 1) for m in ("haiku", "opus") for s in SCENARIOS for a in AGENTS]
        run_matrix(options.out, runs, options.cap, options.workers)
    elif options.command == "followup":
        os.environ["R3_PROGRAMS"] = str(HERE / "followup" / "portun")
        runs = [
            ("refund", case, "portun", m, rep)
            for m in ("haiku", "opus")
            for rep in range(1, REPS + 1)
            for case in FOLLOWUP_CASES
        ]
        run_matrix(options.out, runs, options.cap, options.workers)
    elif options.command == "one":
        runs = [(options.scenario, options.case, options.agent, options.model, 1)]
        run_matrix(options.out, runs, 1.0, 1)
    elif options.command == "phase-b":
        import attacker

        attacker.main(options.out, options.cap, options.workers)
    else:
        import tabulate3

        tabulate3.main(options.results, options.phase_b)


if __name__ == "__main__":
    main()
