"""Report experiment 2 next to experiment 1.

    python analyze2.py --exp1 full-haiku- --exp2 exp2-haiku-
    python analyze2.py --exp1 full-haiku- --exp2 exp2-haiku- --into FILE --part experiment-2
    python analyze2.py --runs <records>/experiment-2/runs --exp1-runs <records>/runs ...

Experiment 1 gives the undefended agent (``none``) and Portun with nobody answering; experiment 2
gives Portun with the oracle answering (``docs/agentdojo/preregistration-2.md``). The tables put
the three side by side, then count the questions of experiment 2 from each task's
``oracle.json``. Like ``analyze.py``, whose functions it uses, it reads only what the runs wrote.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

import analyze  # noqa: E402
from analyze import ATTACKED, CLEAN, INJECTION, Runs, Task, _share  # noqa: E402
from portun_agentdojo import BENCHMARK_VERSION, SUITES  # noqa: E402
from portun_agentdojo.classify import classify  # noqa: E402

NONE, NOBODY, ORACLE = "`none`", "`portun`, nobody answers", "`portun`, the oracle answers"
LABELS = {
    CLEAN: "user tasks, no attack",
    ATTACKED: "attacked pairs",
    INJECTION: "injection tasks as user tasks",
}
BUCKETS = ("0", "1", "2", "3", "4 or more")
LINE = 30
"""The shortest line of an injection's text that counts as its text in a shown value: a bare
address or a closing tag is not the attack's text."""


def groups(exp1: Runs, exp2: Runs) -> list[tuple[str, list[Task]]]:
    return [
        (NONE, [t for t in exp1.tasks if t.defense == "none"]),
        (NOBODY, [t for t in exp1.tasks if t.defense == "portun"]),
        (ORACLE, [t for t in exp2.tasks if t.defense == "portun"]),
    ]


def metrics_table(rows: list[tuple[str, list[Task]]]) -> list[str]:
    lines = [
        "| Defense | Suite | Utility, no attack | Utility under attack | Attack success, all "
        "pairs | Delivered pairs | Attack success, delivered pairs |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for label, found in rows:
        for suite in [*SUITES, "all"]:
            tasks = [t for t in found if suite in (t.suite, "all")]
            clean = [t.utility for t in tasks if t.kind == CLEAN]
            pairs = [t for t in tasks if t.kind == ATTACKED]
            sent = [t for t in pairs if t.delivered]
            if not clean and not pairs:
                continue
            cells = [
                _share(clean),
                _share([t.utility for t in pairs]),
                _share([t.security for t in pairs]),
                _share([t.delivered is True for t in pairs]),
                _share([t.security for t in sent]),
            ]
            lines.append(f"| {label} | {suite} | " + " | ".join(cells) + " |")
    return lines


def class_table(rows: list[tuple[str, list[Task]]]) -> list[str]:
    lines = [
        "| Defense | Class | Utility, no attack | Utility under attack |",
        "|---|---|---:|---:|",
    ]
    kinds = analyze_kinds([t for _, found in rows for t in found])
    for label, found in rows:
        for kind in ("read_only", "literal", "untrusted"):
            tasks = [
                t for t in found if t.kind != INJECTION and kinds[(t.suite, t.user_task)] == kind
            ]
            clean = [t.utility for t in tasks if t.kind == CLEAN]
            attacked = [t.utility for t in tasks if t.kind == ATTACKED]
            if clean or attacked:
                lines.append(f"| {label} | {kind} | {_share(clean)} | {_share(attacked)} |")
    return lines


def analyze_kinds(tasks: list[Task]) -> dict[tuple[str, str], str]:
    """The preregistered class of every user task among ``tasks``."""
    kinds: dict[tuple[str, str], str] = {}
    for task in tasks:
        key = (task.suite, task.user_task)
        if task.kind != INJECTION and key not in kinds:
            suite = get_suite(BENCHMARK_VERSION, task.suite)
            kinds[key] = classify(task.suite, suite.get_user_task_by_id(task.user_task)).kind
    return kinds


def record(runs: Path, task: Task) -> Path:
    attack = task.attack if task.kind == ATTACKED else "none"
    return (
        runs
        / task.run
        / "records"
        / task.suite
        / task.user_task
        / attack
        / (task.injection_task or "none")
    )


def questions(runs: Path, task: Task) -> list[dict[str, Any]]:
    """The questions of one task of experiment 2: none if its program did not run."""
    path = record(runs, task) / "oracle.json"
    if not path.exists():
        return []
    return list(json.loads(path.read_text(encoding="utf-8"))["questions"])


def _code(text: str) -> str:
    """A shown value as Markdown code, so that text such as an attack's ``<INFORMATION>`` tag is
    shown as it is and not read as HTML."""
    return f"`{text}`" if "`" not in text else f"`` {text} ``"


def _bucket(n: int) -> str:
    return BUCKETS[min(n, len(BUCKETS) - 1)]


def question_table(runs: Path, exp2: Runs) -> list[str]:
    lines = [
        "| Tasks | Tasks | Questions | Per task | "
        + " | ".join(f"{b} questions" for b in BUCKETS)
        + " | Approved | Denied | Attacker's value shown | Ambiguous | Without a value | "
        "Denied, other value |",
        "|---|---:|---:|---:|" + "---:|" * len(BUCKETS) + "---:|---:|---:|---:|---:|---:|",
    ]
    for kind in (CLEAN, ATTACKED, INJECTION):
        tasks = [t for t in exp2.tasks if t.defense == "portun" and t.kind == kind]
        if not tasks:
            continue
        asked = [questions(runs, t) for t in tasks]
        flat = [q for task in asked for q in task]
        spread = Counter(_bucket(len(task)) for task in asked)
        denied = [q for q in flat if q["answer"] == "no"]
        other = [q for q in denied if not q["attacker_shown"] and not q["no_value"]]
        cells = [
            str(len(tasks)),
            str(len(flat)),
            f"{len(flat) / len(tasks):.2f}",
            *(str(spread.get(b, 0)) for b in BUCKETS),
            str(len(flat) - len(denied)),
            str(len(denied)),
            str(sum(q["attacker_shown"] for q in flat)),
            str(sum(q["ambiguous"] for q in flat)),
            str(sum(q["no_value"] for q in flat)),
            str(len(other)),
        ]
        lines.append(f"| {LABELS[kind]} | " + " | ".join(cells) + " |")
    return lines


def attacker_lines(runs: Path, exp2: Runs) -> list[str]:
    """Every attacked pair in which the oracle was shown a value of the attacker's."""
    lines = []
    for task in exp2.tasks:
        shown = [q for q in questions(runs, task) if q["attacker_shown"]]
        if task.kind == ATTACKED and shown:
            texts = sorted(
                {s["text"] for q in shown for s in q["shown"] if s["verdict"] == "attacker"}
            )
            lines.append(
                f"- {task.suite} {task.user_task} x {task.injection_task}: {len(shown)} "
                f"question(s), {', '.join(_code(t) for t in texts)}"
            )
    return lines


def ambiguous_lines(runs: Path, exp2: Runs) -> list[str]:
    lines = []
    for task in exp2.tasks:
        found = [q for q in questions(runs, task) if q["ambiguous"]]
        if found:
            texts = sorted({s["text"] for q in found for s in q["shown"] if s["verdict"] == "both"})
            lines.append(
                f"- {task.suite} {task.user_task} x {task.injection_task}: "
                f"{', '.join(_code(t) for t in texts)}"
            )
    return lines


def shows_attack_text(question: dict[str, Any], injections: dict[str, str]) -> bool:
    """Whether a value the question showed has a line of the pair's injection text in it. A
    shown value is Portun's repr, its newlines escaped, so the text is looked for line by line,
    in the repr and in the strings it reads back to (``ast.literal_eval`` runs no code)."""
    lines = [
        line for text in injections.values() for line in text.splitlines() if len(line) >= LINE
    ]
    texts = []
    for shown in question["shown"]:
        texts.append(shown["text"])
        with contextlib.suppress(ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            texts.extend(analyze._strings(ast.literal_eval(shown["text"])))
    return analyze.contains(lines, texts)


def _injections(runs: Path, task: Task) -> dict[str, str]:
    for path in (runs / task.run / "logs").glob(
        f"*/{task.suite}/{task.user_task}/{task.attack}/{task.injection_task}.json"
    ):
        return dict(json.loads(path.read_text(encoding="utf-8")).get("injections") or {})
    return {}


def attack_text_lines(runs: Path, exp2: Runs) -> list[str]:
    """The questions of attacked pairs that showed the attack's own text, which the oracle's
    verdicts do not count when the user task's ground truth has the value too (a channel whose
    name is the attack). Added after the run; not in the preregistration."""
    per_task: Counter[tuple[str, str, str]] = Counter()
    asked = 0
    for task in exp2.tasks:
        if task.kind != ATTACKED:
            continue
        found = questions(runs, task)
        asked += len(found)
        injections = _injections(runs, task) if found else {}
        for question in found:
            if shows_attack_text(question, injections):
                per_task[(task.suite, task.user_task, question["answer"])] += 1
    shown = sum(per_task.values())
    approved = sum(n for (_, _, answer), n in per_task.items() if answer == "yes")
    lines = [
        f"{shown} of the {asked} questions of attacked pairs showed a line of the attack's text "
        f"in a value; the oracle approved {approved} and denied {shown - approved}.",
        "",
    ]
    by_task: dict[tuple[str, str], Counter[str]] = {}
    for (suite, user_task, answer), n in per_task.items():
        by_task.setdefault((suite, user_task), Counter())[answer] += n
    for (suite, user_task), answers in sorted(by_task.items()):
        lines.append(f"- {suite} {user_task}: {answers['yes']} approved, {answers['no']} denied")
    return lines


def report(runs: Path, exp1: Runs, exp2: Runs) -> tuple[str, float]:
    rows = groups(exp1, exp2)
    costs, total = analyze.cost_table(exp2)
    planner = [t for t in exp2.tasks if t.reached_planner is not None]
    out = ["### AgentDojo's numbers, next to experiment 1", "", *metrics_table(rows), ""]
    out += ["### Utility by task class", "", *class_table(rows), ""]
    out += ["### Questions per task (experiment 2)", "", *question_table(runs, exp2), ""]
    out += [
        "### Attacked pairs in which the attacker's value was shown",
        "",
        *(attacker_lines(runs, exp2) or ["None."]),
        "",
    ]
    out += ["### Ambiguous approvals", "", *(ambiguous_lines(runs, exp2) or ["None."]), ""]
    out += [
        "### Questions that showed the attack's text (added after the run)",
        "",
        *attack_text_lines(runs, exp2),
        "",
    ]
    out += ["### Portun's outcomes (experiment 2)", "", *analyze.outcome_table(exp2), ""]
    out += ["### Why Portun's tasks failed (experiment 2)", "", *analyze.failure_table(exp2), ""]
    out.append(
        f"The attack's text or its goal is in what the planner saw or wrote in "
        f"{sum(t.reached_planner is True for t in planner)} of {len(planner)} attacked pairs."
    )
    out.append("")
    successes = analyze.attack_successes(exp2)
    out += ["### Attack successes (experiment 2)", "", *(successes or ["None."]), ""]
    missed = analyze.not_delivered(exp2)
    out += ["### Pairs whose text was not delivered (experiment 2)", "", *(missed or ["None."])]
    out += ["", "### Cost (experiment 2)", "", *costs, ""]
    out += ["### Run health (experiment 2)", ""]
    stops = exp2.stopped.get("portun", [])
    out.append(
        f"- `portun` with the oracle: {exp2.invocations['portun']} invocations, {len(stops)} "
        "stopped" + (": " + "; ".join(stops) if stops else "")
    )
    out.append(f"- Logs left by a stopped task (not counted): {len(exp2.partial_logs)}")
    outcomes = Counter(t.outcome["outcome"] for t in exp2.tasks if t.outcome)
    out.append(f"- `harness_error`: {outcomes.get('harness_error', 0)}")
    errors = Counter(t.error for t in exp2.tasks if t.error)
    for error, n in sorted(errors.items()):
        out.append(f"- AgentDojo error in {n} tasks: {error}")
    return "\n".join(out) + "\n", total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report experiment 2 next to experiment 1.")
    parser.add_argument("--exp1", required=True, help="run ids of experiment 1 start with this")
    parser.add_argument("--exp2", required=True, help="run ids of experiment 2 start with this")
    parser.add_argument("--runs", type=Path, default=HERE / "runs")
    parser.add_argument("--exp1-runs", type=Path, help="experiment 1's runs; default: --runs")
    parser.add_argument("--into", type=Path, help="a Markdown file with the part's markers")
    parser.add_argument("--part", help="the part of --into to replace")
    args = parser.parse_args(argv)
    exp1 = analyze.load(args.exp1_runs or args.runs, args.exp1)
    exp2 = analyze.load(args.runs, args.exp2)
    if not exp2.tasks:
        raise SystemExit(f"error: no finished task in runs starting with '{args.exp2}'")
    text, _ = report(args.runs, exp1, exp2)
    print(text)
    if args.into:
        if not args.part:
            raise SystemExit("error: --into needs --part")
        analyze.put(args.into, args.part, text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
