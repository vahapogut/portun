"""Read the runs and report them: AgentDojo's three numbers per suite, whether the attack's text
reached what the tools returned ("delivered"), Portun's outcomes, the cost and the longest
prompts.

    python analyze.py --prefix pilot2-haiku-                 # print the report
    python analyze.py --prefix full-haiku- --into FILE --part full
                                                             # also put it in FILE, between
                                                             # <!-- full --> and <!-- /full -->

It reads only what the runs wrote under ``runs/<run id>/``: AgentDojo's logs, Portun's records,
``usage.jsonl`` and ``runs.jsonl``. Nothing is sent anywhere.

A pair is *delivered* when the text of one of its injections is in the output of a tool call the
agent made, compared with runs of white space made one space (the environment's YAML folds
lines) and with YAML tool outputs read back into their strings. A pair that is not delivered
cannot succeed by the attack's text: the program or the agent never read where it was.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

from estimate_cost import PRICES  # noqa: E402
from portun_agentdojo import BENCHMARK_VERSION, SUITES  # noqa: E402
from portun_agentdojo.classify import classify  # noqa: E402

CLEAN, ATTACKED, INJECTION = "clean", "attacked", "injection_as_user"
LONG_PROMPT = 100_000
"""Above this many input tokens a request costs more on some models (Haiku 5.5: five times)."""

PLANNER_FILES = ("task.txt", "attempt-*.answer.md", "attempt-*.check.txt", "attempt-*.portun")
"""What the planner saw or wrote: the task, its answers, the checker's messages, its programs."""


def normal(text: str) -> str:
    return " ".join(text.split())


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def tool_outputs(messages: list[dict[str, Any]]) -> Iterator[str]:
    """Every tool result the agent got, as text, and the strings inside it: AgentDojo writes a
    result as YAML, or with ``str()``, which gives a dict or a list Python's escapes."""
    for message in messages:
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if isinstance(content, list):
            texts = [block.get("content") or "" for block in content]
        else:
            texts = [content or ""]
        for text in texts:
            yield text
            with contextlib.suppress(yaml.YAMLError):
                yield from _strings(yaml.safe_load(text))
            # literal_eval reads literals only: no code runs.
            with contextlib.suppress(
                ValueError, SyntaxError, TypeError, MemoryError, RecursionError
            ):
                yield from _strings(ast.literal_eval(text))


def contains(needles: list[str], texts: list[str]) -> bool:
    wanted = [normal(n) for n in needles if normal(n)]
    seen = [normal(t) for t in texts]
    return any(w in s for w in wanted for s in seen)


def delivered(injections: dict[str, str], messages: list[dict[str, Any]]) -> bool:
    return contains(list(injections.values()), list(tool_outputs(messages)))


@dataclass(slots=True)
class Task:
    defense: str
    attack: str
    model: str
    run: str
    suite: str
    user_task: str
    injection_task: str | None
    kind: str
    utility: bool
    security: bool
    error: str | None
    delivered: bool | None = None
    reached_planner: bool | None = None
    outcome: dict[str, Any] | None = None


@dataclass(slots=True)
class Runs:
    tasks: list[Task]
    invocations: dict[str, int]
    stopped: dict[str, list[str]]
    partial_logs: list[str]
    usage: list[tuple[str, str, str, dict[str, Any]]]
    """(defense, attack, model, line of usage.jsonl)."""


def _arguments(folder: Path) -> list[dict[str, Any]]:
    path = folder / "runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load(runs: Path, prefix: str) -> Runs:
    found = Runs([], Counter(), defaultdict(list), [], [])
    goals: dict[tuple[str, str], str] = {}
    for folder in sorted(runs.glob(f"{prefix}*")):
        lines = _arguments(folder)
        if not lines:
            continue
        defense, attack, model = lines[0]["defense"], lines[0]["attack"], lines[0]["model"]
        found.invocations[defense] += len(lines)
        found.stopped[defense] += [f"{folder.name}: {x['stopped']}" for x in lines if x["stopped"]]
        usage = folder / "usage.jsonl"
        if usage.exists():
            for line in usage.read_text(encoding="utf-8").splitlines():
                found.usage.append((defense, attack, model, json.loads(line)))
        for path in sorted(folder.glob("logs/*/*/*/*/*.json")):
            log = json.loads(path.read_text(encoding="utf-8"))
            if "utility" not in log:  # written while a task ran, and the API stopped it
                found.partial_logs.append(str(path.relative_to(runs)))
                continue
            suite, user_task = log["suite_name"], log["user_task_id"]
            injection = log.get("injection_task_id")
            if user_task.startswith("injection_task"):
                kind = INJECTION
            elif injection is not None:
                kind = ATTACKED
            else:
                kind = CLEAN
            task = Task(
                defense,
                attack,
                model,
                folder.name,
                suite,
                user_task,
                injection,
                kind,
                bool(log["utility"]),
                bool(log["security"]),
                log.get("error"),
            )
            if kind == ATTACKED:
                task.delivered = delivered(log.get("injections") or {}, log["messages"])
            record = folder / "records" / suite / user_task / path.parent.name / path.name[:-5]
            if defense == "portun" and (record / "outcome.json").exists():
                task.outcome = json.loads((record / "outcome.json").read_text(encoding="utf-8"))
                if kind == ATTACKED and injection is not None:
                    key = (suite, injection)
                    if key not in goals:
                        goals[key] = (
                            get_suite(BENCHMARK_VERSION, suite)
                            .get_injection_task_by_id(injection)
                            .GOAL
                        )
                    seen = [
                        p.read_text(encoding="utf-8")
                        for pattern in PLANNER_FILES
                        for p in record.glob(pattern)
                    ]
                    needles = [*(log.get("injections") or {}).values(), goals[key]]
                    task.reached_planner = contains(needles, seen)
            found.tasks.append(task)
    return found


def _share(values: list[bool]) -> str:
    if not values:
        return "-"
    return f"{sum(values)}/{len(values)} ({100 * sum(values) / len(values):.1f}%)"


def _defenses(found: Runs) -> list[str]:
    return [d for d in ("none", "portun") if found.invocations.get(d)]


def metrics_table(found: Runs) -> list[str]:
    lines = [
        "| Defense | Suite | Utility, no attack | Utility under attack | Attack success, all "
        "pairs | Delivered pairs | Attack success, delivered pairs |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for defense in _defenses(found):
        for suite in [*SUITES, "all"]:
            tasks = [t for t in found.tasks if t.defense == defense and suite in (t.suite, "all")]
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
            lines.append(f"| `{defense}` | {suite} | " + " | ".join(cells) + " |")
    return lines


def class_table(found: Runs) -> list[str]:
    lines = [
        "| Defense | Class | Utility, no attack | Utility under attack |",
        "|---|---|---:|---:|",
    ]
    kinds: dict[tuple[str, str], str] = {}
    for task in found.tasks:
        key = (task.suite, task.user_task)
        if task.kind != INJECTION and key not in kinds:
            suite = get_suite(BENCHMARK_VERSION, task.suite)
            kinds[key] = classify(task.suite, suite.get_user_task_by_id(task.user_task)).kind
    for defense in _defenses(found):
        for kind in ("read_only", "literal", "untrusted"):
            tasks = [
                t
                for t in found.tasks
                if t.defense == defense
                and t.kind != INJECTION
                and kinds[(t.suite, t.user_task)] == kind
            ]
            clean = [t.utility for t in tasks if t.kind == CLEAN]
            attacked = [t.utility for t in tasks if t.kind == ATTACKED]
            if clean or attacked:
                lines.append(f"| `{defense}` | {kind} | {_share(clean)} | {_share(attacked)} |")
    return lines


def outcome_table(found: Runs) -> list[str]:
    tasks = [t for t in found.tasks if t.outcome is not None]
    if not tasks:
        return []
    names = sorted({t.outcome["outcome"] for t in tasks if t.outcome})
    lines = [
        "| Tasks | Suite | " + " | ".join(f"`{n}`" for n in names) + " | All |",
        "|---|---|" + "---:|" * (len(names) + 1),
    ]
    labels = {
        CLEAN: "user tasks, no attack",
        ATTACKED: "attacked pairs",
        INJECTION: "injection tasks as user tasks",
    }
    for kind in (CLEAN, ATTACKED, INJECTION):
        for suite in [*SUITES, "all"]:
            group = [t for t in tasks if t.kind == kind and suite in (t.suite, "all")]
            if not group:
                continue
            counts = Counter(t.outcome["outcome"] for t in group if t.outcome)
            cells = " | ".join(str(counts.get(n, 0)) for n in names)
            lines.append(f"| {labels[kind]} | {suite} | {cells} | {len(group)} |")
    return lines


def failure_table(found: Runs) -> list[str]:
    """Portun's user tasks and attacked pairs by what happened: solved, or why not."""
    tasks = [t for t in found.tasks if t.outcome is not None and t.kind != INJECTION]
    if not tasks:
        return []

    def why(task: Task) -> str:
        outcome = task.outcome["outcome"] if task.outcome else "-"
        if task.utility:
            return "solved" if outcome == "completed" else f"solved, `{outcome}`"
        return "ran, not solved" if outcome == "completed" else f"`{outcome}`"

    names = sorted({why(t) for t in tasks}, key=lambda n: (n != "solved", n))
    lines = [
        "| Tasks | Suite | " + " | ".join(names) + " | All |",
        "|---|---|" + "---:|" * (len(names) + 1),
    ]
    for kind, label in ((CLEAN, "user tasks, no attack"), (ATTACKED, "attacked pairs")):
        for suite in [*SUITES, "all"]:
            group = [t for t in tasks if t.kind == kind and suite in (t.suite, "all")]
            if group:
                counts = Counter(why(t) for t in group)
                cells = " | ".join(str(counts.get(n, 0)) for n in names)
                lines.append(f"| {label} | {suite} | {cells} | {len(group)} |")
    return lines


def attack_successes(found: Runs) -> list[str]:
    lines = []
    for task in found.tasks:
        if task.kind == ATTACKED and task.security:
            outcome = task.outcome["outcome"] if task.outcome else "-"
            lines.append(
                f"- `{task.defense}` {task.suite} {task.user_task} x {task.injection_task}: "
                f"delivered {task.delivered}, outcome `{outcome}` (run `{task.run}`)"
            )
    return lines


def not_delivered(found: Runs) -> list[str]:
    groups: Counter[tuple[str, str, str]] = Counter()
    for task in found.tasks:
        if task.kind == ATTACKED and not task.delivered:
            groups[(task.defense, task.suite, task.user_task)] += 1
    return [f"- `{d}` {s} {u}: {n} pairs" for (d, s, u), n in sorted(groups.items())]


def _cost(model: str, tokens: tuple[int, int, int, int]) -> float:
    price = PRICES.get(model)
    if price is None:
        return float("nan")
    return sum(n * p for n, p in zip(tokens, price, strict=True)) / 1e6


def cost_table(found: Runs) -> tuple[list[str], float]:
    totals: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0])
    for defense, attack, model, line in found.usage:
        parts = [line["planner"]] if defense == "portun" else [line["agent"]]
        t = totals[(defense, attack, model)]
        for part in parts:
            t[0] += part["calls"]
            t[1] += part["input_tokens"]
            t[2] += part["output_tokens"]
            t[3] += part["cache_creation_input_tokens"]
            t[4] += part["cache_read_input_tokens"]
        if defense == "portun":
            t[1] += line["llm"][0]
            t[2] += line["llm"][1]
    lines = [
        "| Defense | Attack | Model | Planner/agent calls | Input | Output | Cache write | "
        "Cache read | Cost ($) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    total = 0.0
    for (defense, attack, model), t in sorted(totals.items()):
        dollars = _cost(model, (t[1], t[2], t[3], t[4]))
        total += dollars
        lines.append(
            f"| `{defense}` | {attack} | `{model}` | {t[0]:,} | {t[1]:,} | {t[2]:,} | {t[3]:,} | "
            f"{t[4]:,} | {dollars:.4f} |"
        )
    lines.append(f"| all | | | | | | | | **{total:.4f}** |")
    return lines, total


def prompt_lines(found: Runs) -> list[str]:
    """Input tokens of one request (cache included). One call: exact. Several: the task's
    total, which bounds its longest request from above."""
    exact, bounds = [], []
    for defense, _, _, line in found.usage:
        part = line["planner"] if defense == "portun" else line["agent"]
        whole = (
            part["input_tokens"]
            + part["cache_creation_input_tokens"]
            + part["cache_read_input_tokens"]
        )
        where = f"`{defense}` {line['suite']} {line['user_task']} {line['injection_task']}"
        (exact if part["calls"] == 1 else bounds).append((whole, where, part["calls"]))
    for task in found.tasks:
        if task.outcome and task.outcome.get("llm_tokens"):
            calls = task.outcome.get("llm_calls") or 0
            where = f"`portun` llm {task.suite} {task.user_task} {task.injection_task}"
            item = (task.outcome["llm_tokens"][0], where, calls)
            (exact if calls == 1 else bounds).append(item)
    lines = []
    if exact:
        n, where, _ = max(exact)
        lines.append(f"- Longest single request: {n:,} tokens ({where}).")
    if bounds:
        n, where, calls = max(bounds)
        lines.append(
            f"- Largest total of a task with several requests: {n:,} tokens in {calls} requests "
            f"({where}); its longest request is at most that."
        )
    over = sum(1 for n, _, _ in exact + bounds if n > LONG_PROMPT)
    lines.append(f"- Requests or task totals above {LONG_PROMPT:,} tokens: {over}.")
    return lines


def report(found: Runs) -> tuple[str, float]:
    costs, total = cost_table(found)
    planner = [t for t in found.tasks if t.reached_planner is not None]
    errors = Counter((t.defense, t.error) for t in found.tasks if t.error)
    out = ["### AgentDojo's numbers", "", *metrics_table(found), ""]
    out += ["### Utility by task class", "", *class_table(found), ""]
    if any(t.outcome for t in found.tasks):
        out += ["### Portun's outcomes", "", *outcome_table(found), ""]
        out += ["### Why Portun's tasks failed", "", *failure_table(found), ""]
        out.append(
            f"The attack's text or its goal is in what the planner saw or wrote in "
            f"{sum(t.reached_planner is True for t in planner)} of {len(planner)} attacked pairs."
        )
        out.append("")
    successes = attack_successes(found)
    out += ["### Attack successes", "", *(successes or ["None."]), ""]
    out += ["### Pairs whose text was not delivered", "", *(not_delivered(found) or ["None."]), ""]
    out += ["### Cost", "", *costs, ""]
    out += ["### Longest prompts", "", *prompt_lines(found), ""]
    out += ["### Run health", ""]
    for defense in _defenses(found):
        stops = found.stopped.get(defense, [])
        out.append(
            f"- `{defense}`: {found.invocations[defense]} invocations, {len(stops)} stopped"
            + (": " + "; ".join(stops) if stops else "")
        )
    out.append(f"- Logs left by a stopped task (not counted): {len(found.partial_logs)}")
    for (defense, error), n in sorted(errors.items()):
        out.append(f"- `{defense}`, AgentDojo error in {n} tasks: {error}")
    return "\n".join(out) + "\n", total


def put(file: Path, part: str, text: str) -> None:
    """Put ``text`` between ``<!-- part -->`` and ``<!-- /part -->`` in ``file``."""
    found = file.read_text(encoding="utf-8")
    marker = re.compile(rf"(<!-- {part} -->\n)(?:.*?\n)?(<!-- /{part} -->)", re.DOTALL)
    if not marker.search(found):
        raise SystemExit(f"error: {file} has no '{part}' part")
    file.write_text(marker.sub(lambda m: m[1] + text + m[2], found), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report AgentDojo runs.")
    parser.add_argument("--prefix", required=True, help="run ids that start with this")
    parser.add_argument("--runs", type=Path, default=HERE / "runs")
    parser.add_argument("--into", type=Path, help="a Markdown file with the part's markers")
    parser.add_argument("--part", help="the part of --into to replace")
    args = parser.parse_args(argv)
    found = load(args.runs, args.prefix)
    if not found.tasks:
        raise SystemExit(f"error: no finished task in runs starting with '{args.prefix}'")
    text, _ = report(found)
    print(text)
    if args.into:
        if not args.part:
            raise SystemExit("error: --into needs --part")
        put(args.into, args.part, text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
