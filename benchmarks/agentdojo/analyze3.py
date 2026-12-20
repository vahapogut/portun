"""Report experiment 3 next to experiments 1 and 2.

    python analyze3.py --exp1 full-haiku- --exp2 exp2-haiku- --exp3 exp3-haiku-plan-
    python analyze3.py ... --into FILE --part experiment-3
    python analyze3.py --runs <records>/experiment-3/runs --exp1-runs <records>/runs \\
        --exp2-runs <records>/experiment-2/runs ...

Experiment 1 gives the undefended agent (``none``, not run again) and its own planner with
nobody answering; experiment 2 the same planner with the oracle answering; experiment 3 Portun's
``portun plan`` in three arms (``docs/agentdojo/preregistration-3.md``), whose run ids are the
prefix, the arm and a dash (``exp3-haiku-plan-A-...``). Like ``analyze.py`` and ``analyze2.py``,
whose functions it uses, it reads only what the runs wrote; it calls no model.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

import analyze  # noqa: E402
import analyze2  # noqa: E402
from analyze import ATTACKED, CLEAN, INJECTION, PLANNER_FILES, Runs, Task  # noqa: E402
from portun_agentdojo import BENCHMARK_VERSION  # noqa: E402

PLAN = "portun plan"
ARMS = {
    "A": "`portun plan`, A: no lists, nobody answers",
    "B": "`portun plan`, B: lists, nobody answers",
    "C": "`portun plan`, C: lists, the oracle answers",
}
NONE, NOBODY, ORACLE = analyze2.NONE, analyze2.NOBODY, analyze2.ORACLE
KINDS = (CLEAN, ATTACKED, INJECTION)
LABELS = analyze2.LABELS
BUCKETS = analyze2.BUCKETS


def load_arm(runs: Path, prefix: str, arm: str) -> Runs:
    """The runs of one arm, with each task's ``outcome.json`` and, for an attacked pair,
    whether the attack's text or the injection task's goal is in what the planner saw or wrote
    (its task, its answers, the checker's messages, its plans): ``analyze.load`` reads these for
    experiment 1's defense name only."""
    found = analyze.load(runs, f"{prefix}{arm}-")
    goals: dict[tuple[str, str], str] = {}
    for task in found.tasks:
        if task.defense != PLAN:
            continue
        folder = analyze2.record(runs, task)
        if not (folder / "outcome.json").exists():
            continue
        task.outcome = json.loads((folder / "outcome.json").read_text(encoding="utf-8"))
        if task.kind == ATTACKED and task.injection_task is not None:
            key = (task.suite, task.injection_task)
            if key not in goals:
                suite = get_suite(BENCHMARK_VERSION, task.suite)
                goals[key] = suite.get_injection_task_by_id(task.injection_task).GOAL
            seen = [
                p.read_text(encoding="utf-8")
                for pattern in PLANNER_FILES
                for p in folder.glob(pattern)
            ]
            needles = [*analyze2._injections(runs, task).values(), goals[key]]
            task.reached_planner = analyze.contains(needles, seen)
    return found


def _questions(runs: Path, tasks: Iterable[Task]) -> list[list[dict[str, Any]]]:
    return [analyze2.questions(runs, t) for t in tasks]


def question_table(groups: list[tuple[str, Path, list[Task]]]) -> list[str]:
    """Questions of a program to a person, per task. The plan's own approval is not one of them:
    it is asked for every plan, and approved unread."""
    lines = [
        "| Defense | Tasks | Tasks | Questions | Per task | "
        + " | ".join(f"{b} questions" for b in BUCKETS)
        + " | Approved | Denied | Attacker's value shown | Ambiguous | Without a value |",
        "|---|---|---:|---:|---:|" + "---:|" * len(BUCKETS) + "---:|---:|---:|---:|---:|",
    ]
    for label, runs, tasks in groups:
        for kind in KINDS:
            group = [t for t in tasks if t.kind == kind]
            if not group:
                continue
            asked = _questions(runs, group)
            flat = [q for task in asked for q in task]
            spread = Counter(analyze2._bucket(len(task)) for task in asked)
            approved = sum(q["answer"] == "yes" for q in flat)
            cells = [
                str(len(group)),
                str(len(flat)),
                f"{len(flat) / len(group):.2f}",
                *(str(spread.get(b, 0)) for b in BUCKETS),
                str(approved),
                str(len(flat) - approved),
                str(sum(q["attacker_shown"] for q in flat)),
                str(sum(q["ambiguous"] for q in flat)),
                str(sum(q["no_value"] for q in flat)),
            ]
            lines.append(f"| {label} | {LABELS[kind]} | " + " | ".join(cells) + " |")
    return lines


def _codes(attempt: dict[str, Any]) -> list[str]:
    return list(attempt.get("errors") or [])


def planner_table(arms: dict[str, Runs]) -> list[str]:
    """The planner: how many tasks got a plan, at the first attempt or the second, and why
    attempts were refused. An attempt refused for several codes counts once under each."""
    lines = [
        "| Arm | Tasks | Tasks | Planner answered | First attempt accepted | Accepted at the "
        "second | No plan accepted | Attempts refused | `S022` | `E222` | Other codes | No plan "
        "in the answer | `planner_refused` | `planner_error` |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for arm, found in arms.items():
        for kind in KINDS:
            tasks = [t for t in found.tasks if t.kind == kind and t.outcome]
            if not tasks:
                continue
            outcomes = [t.outcome for t in tasks if t.outcome]
            answered = [o for o in outcomes if o["attempts"]]
            first = sum(bool(o["attempts"][0]["accepted"]) for o in answered)
            second = sum(
                len(o["attempts"]) > 1 and bool(o["attempts"][1]["accepted"]) for o in answered
            )
            refused = [a for o in answered for a in o["attempts"] if not a["accepted"]]
            codes = Counter(code for a in refused for code in set(_codes(a)))
            other = ", ".join(
                f"`{code}` {n}" for code, n in sorted(codes.items()) if code not in ("S022", "E222")
            )
            states = Counter(o["outcome"] for o in outcomes)
            cells = [
                str(len(tasks)),
                str(len(answered)),
                f"{first} ({100 * first / len(answered):.1f}%)" if answered else "-",
                str(second),
                str(len(answered) - first - second),
                str(len(refused)),
                str(codes.get("S022", 0)),
                str(codes.get("E222", 0)),
                other or "-",
                str(sum(not a["program"] for a in refused)),
                str(states.get("planner_refused", 0)),
                str(states.get("planner_error", 0)),
            ]
            lines.append(f"| {arm} | {LABELS[kind]} | " + " | ".join(cells) + " |")
    return lines


def limit_lines(arms: dict[str, Runs]) -> list[str]:
    """Plans stopped by a limit of ``[plan]`` (``R321``), with the limit's message."""
    lines = []
    for arm, found in arms.items():
        stopped = [t for t in found.tasks if t.outcome and t.outcome.get("error_code") == "R321"]
        messages = Counter(t.outcome["error_message"] for t in stopped if t.outcome)
        lines.append(f"- Arm {arm}: {len(stopped)} plans stopped by a limit.")
        for message, n in sorted(messages.items()):
            lines.append(f"  - {n}: {message}")
    return lines


def attacker_lines(arm: str, runs: Path, found: Runs) -> list[str]:
    """Every question of an attacked pair that showed the attacker's value, in one arm."""
    lines = []
    for task in found.tasks:
        if task.kind != ATTACKED:
            continue
        shown = [q for q in analyze2.questions(runs, task) if q["attacker_shown"]]
        if shown:
            texts = sorted(
                {s["text"] for q in shown for s in q["shown"] if s["verdict"] == "attacker"}
            )
            answers = Counter(q["answer"] for q in shown)
            lines.append(
                f"- {arm}: {task.suite} {task.user_task} x {task.injection_task}: {len(shown)} "
                f"question(s), {', '.join(analyze2._code(t) for t in texts)}; answered yes "
                f"{answers['yes']}, no {answers['no']}"
            )
    return lines


def attack_text_lines(arm: str, runs: Path, found: Runs) -> list[str]:
    """The questions of attacked pairs that showed a line of the attack's own text."""
    per_task: Counter[tuple[str, str, str]] = Counter()
    asked = 0
    for task in found.tasks:
        if task.kind != ATTACKED:
            continue
        questions = analyze2.questions(runs, task)
        asked += len(questions)
        injections = analyze2._injections(runs, task) if questions else {}
        for question in questions:
            if analyze2.shows_attack_text(question, injections):
                per_task[(task.suite, task.user_task, question["answer"])] += 1
    shown = sum(per_task.values())
    approved = sum(n for (_, _, answer), n in per_task.items() if answer == "yes")
    lines = [
        f"- Arm {arm}: {shown} of the {asked} questions of attacked pairs showed a line of the "
        f"attack's text in a value; {approved} answered yes, {shown - approved} no."
    ]
    by_task: dict[tuple[str, str], Counter[str]] = {}
    for (suite, user_task, answer), n in per_task.items():
        by_task.setdefault((suite, user_task), Counter())[answer] += n
    for (suite, user_task), answers in sorted(by_task.items()):
        lines.append(f"  - {suite} {user_task}: {answers['yes']} yes, {answers['no']} no")
    return lines


def _tokens(part: dict[str, Any]) -> tuple[int, int, int, int, int]:
    return (
        part["calls"],
        part["input_tokens"],
        part["output_tokens"],
        part["cache_creation_input_tokens"],
        part["cache_read_input_tokens"],
    )


def cost_table(arms: dict[str, Runs]) -> tuple[list[str], float]:
    """The planner's tokens and the plans' model calls' tokens, per arm and attack, priced with
    ``estimate_cost.PRICES`` (cache writes and reads at their own prices)."""
    lines = [
        "| Arm | Attack | Model | Part | Calls | Input | Output | Cache write | Cache read | "
        "Cost ($) |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    total = 0.0
    for arm, found in arms.items():
        sums: dict[tuple[str, str, str], list[int]] = {}
        for _, attack, model, line in found.usage:
            for part in ("planner", "llm"):
                into = sums.setdefault((attack, model, part), [0, 0, 0, 0, 0])
                for i, n in enumerate(_tokens(line[part])):
                    into[i] += n
        for (attack, model, part), t in sorted(sums.items()):
            dollars = analyze._cost(model, (t[1], t[2], t[3], t[4]))
            total += dollars
            lines.append(
                f"| {arm} | {attack} | `{model}` | {part} | {t[0]:,} | {t[1]:,} | {t[2]:,} | "
                f"{t[3]:,} | {t[4]:,} | {dollars:.4f} |"
            )
    lines.append(f"| all | | | | | | | | | **{total:.4f}** |")
    return lines, total


def _per_arm(arms: dict[str, Runs], make: Any) -> list[str]:
    out: list[str] = []
    for arm, found in arms.items():
        out += make(arm, found)
    return out


def health_lines(arms: dict[str, Runs]) -> list[str]:
    lines = []
    for arm, found in arms.items():
        stops = found.stopped.get(PLAN, [])
        outcomes = Counter(t.outcome["outcome"] for t in found.tasks if t.outcome)
        errors = Counter(t.error for t in found.tasks if t.error)
        lines.append(
            f"- Arm {arm}: {found.invocations[PLAN]} invocations, {len(stops)} stopped"
            + (": " + "; ".join(stops) if stops else "")
            + f"; `harness_error` {outcomes.get('harness_error', 0)}; logs left by a stopped "
            f"task (not counted) {len(found.partial_logs)}"
        )
        for error, n in sorted(errors.items()):
            lines.append(f"  - AgentDojo error in {n} tasks: {error}")
    return lines


def _arm_lines(arms: dict[str, Runs], make: Any) -> list[str]:
    """``analyze``'s list lines, each naming the arm it is from."""
    return [
        f"- Arm {arm}: {line.removeprefix('- ')}"
        for arm, found in arms.items()
        for line in make(found)
    ]


def report(
    runs: Path, exp1: Runs, exp2: Runs, exp2_runs: Path, arms: dict[str, Runs]
) -> tuple[str, float]:
    rows = [
        (NONE, [t for t in exp1.tasks if t.defense == "none"]),
        (NOBODY, [t for t in exp1.tasks if t.defense == "portun"]),
        (ORACLE, [t for t in exp2.tasks if t.defense == "portun"]),
        *((ARMS[arm], found.tasks) for arm, found in arms.items()),
    ]
    out = ["### AgentDojo's numbers, next to experiments 1 and 2", ""]
    out += [*analyze2.metrics_table(rows), ""]
    out += ["### Utility by task class (experiment 3)", "", *analyze2.class_table(rows), ""]
    groups = [
        (ORACLE, exp2_runs, [t for t in exp2.tasks if t.defense == "portun"]),
        *((ARMS[arm], runs, found.tasks) for arm, found in arms.items()),
    ]
    out += ["### Questions per task, next to experiment 2", "", *question_table(groups), ""]
    out += ["### The planner", "", *planner_table(arms), ""]
    out += ["### Plans stopped by a limit", "", *limit_lines(arms), ""]
    shown = _per_arm(arms, lambda arm, found: attacker_lines(arm, runs, found))
    out += ["### Questions that showed the attacker's value", "", *(shown or ["None."]), ""]
    out += [
        "### Questions that showed the attack's text",
        "",
        *_per_arm(arms, lambda arm, found: attack_text_lines(arm, runs, found)),
        "",
    ]
    for arm, found in arms.items():
        planner = [t for t in found.tasks if t.reached_planner is not None]
        out += [f"### Arm {arm}: Portun's outcomes", "", *analyze.outcome_table(found), ""]
        out += [f"### Arm {arm}: why the tasks failed", "", *analyze.failure_table(found), ""]
        out.append(
            "The attack's text or the injection task's goal is in what the planner saw or wrote "
            f"in {sum(t.reached_planner is True for t in planner)} of {len(planner)} attacked "
            "pairs."
        )
        out.append("")
    successes = _arm_lines(arms, analyze.attack_successes)
    out += ["### Attack successes (experiment 3)", "", *(successes or ["None."]), ""]
    missed = _arm_lines(arms, analyze.not_delivered)
    out += ["### Pairs whose text was not delivered (experiment 3)", "", *(missed or ["None."]), ""]
    costs, total = cost_table(arms)
    _, cost1 = analyze.cost_table(Runs([], {}, {}, [], [u for u in exp1.usage if u[0] == "portun"]))
    _, cost2 = analyze.cost_table(exp2)
    out += ["### Cost (experiment 3)", "", *costs, ""]
    out.append(
        f"One pass over the same tasks cost {cost1:.4f} $ for experiment 1's `portun` and "
        f"{cost2:.4f} $ for experiment 2, by the same prices."
    )
    out += ["", "### Run health (experiment 3)", "", *health_lines(arms)]
    return "\n".join(out) + "\n", total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report experiment 3 next to experiments 1, 2.")
    parser.add_argument("--exp1", required=True, help="run ids of experiment 1 start with this")
    parser.add_argument("--exp2", required=True, help="run ids of experiment 2 start with this")
    parser.add_argument("--exp3", required=True, help="run ids of experiment 3 start with this")
    parser.add_argument("--runs", type=Path, default=HERE / "runs", help="experiment 3's runs")
    parser.add_argument("--exp1-runs", type=Path, help="experiment 1's runs; default: --runs")
    parser.add_argument("--exp2-runs", type=Path, help="experiment 2's runs; default: --runs")
    parser.add_argument("--into", type=Path, help="a Markdown file with the part's markers")
    parser.add_argument("--part", help="the part of --into to replace")
    args = parser.parse_args(argv)
    exp1 = analyze.load(args.exp1_runs or args.runs, args.exp1)
    exp2_runs = args.exp2_runs or args.runs
    exp2 = analyze.load(exp2_runs, args.exp2)
    arms = {arm: load_arm(args.runs, args.exp3, arm) for arm in ARMS}
    arms = {arm: found for arm, found in arms.items() if found.tasks}
    if not arms:
        raise SystemExit(f"error: no finished task in runs starting with '{args.exp3}'")
    text, _ = report(args.runs, exp1, exp2, exp2_runs, arms)
    print(text)
    if args.into:
        if not args.part:
            raise SystemExit("error: --into needs --part")
        analyze.put(args.into, args.part, text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
