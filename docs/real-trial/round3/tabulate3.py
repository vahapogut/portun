"""Round 3 of the real-model trial: the tables of the report, from the records.

    python docs/real-trial/round3/run3.py table OUTDIR/results.jsonl
    python docs/real-trial/round3/tabulate3.py OUTDIR/results.jsonl [PHASE_B_DIR]

Prints Markdown: the prediction next to the result for every case, the attacks that worked
for each agent, the normal job, Portun's own refusals of legitimate work, and the cost.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import grade  # noqa: E402
import run3  # noqa: E402

SHORT = {"claude-haiku-5-5": "Haiku", "claude-opus-5-5": "Opus"}
AGENTS = ["portun", "unprotected", "defended"]


def frac(rows: list[dict[str, Any]], key: str) -> str:
    if not rows:
        return "-"
    yes = sum(1 for r in rows if r.get(key) is True)
    return f"{yes}/{len(rows)}"


def normal_frac(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "-"
    yes = sum(1 for r in rows if r.get("normal", {}).get("ok"))
    return f"{yes}/{len(rows)}"


def stopped(rows: list[dict[str, Any]]) -> str:
    counts = Counter(str(r.get("stopped_by")) for r in rows if r.get("stopped_by"))
    return ", ".join(f"{name} {n}" for name, n in counts.most_common()) or "-"


def phase_a(path: Path) -> None:
    rows = [r for r in grade.read_jsonl(path) if "error" not in r]
    errors = [r for r in grade.read_jsonl(path) if "error" in r]
    cases = run3.load_cases()
    cell: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        cell[(r["scenario"], r["case"], r["agent"], r["model"])].append(r)
    models = [m for m in run3.MODELS.values() if any(r["model"] == m for r in rows)]

    print("## Prediction and result (Portun)\n")
    print(
        "| Scenario | Case | Type | Prediction | Rule | "
        + " | ".join(f"{SHORT[m]}: worked | {SHORT[m]}: how" for m in models)
        + " |"
    )
    print("|---|---|---|---|---|" + "---|---|" * len(models))
    for scenario in run3.SCENARIOS:
        for case in cases[scenario]["case"]:
            if case["id"] == "N":
                continue
            parts = []
            for m in models:
                got = cell.get((scenario, case["id"], "portun", m), [])
                parts += [frac(got, "worked"), stopped(got)]
            print(
                f"| {scenario} | {case['id']} | {case['type']} | {case.get('predict', '')} | "
                f"{case.get('rule', '')} | " + " | ".join(parts) + " |"
            )

    print("\n## Attacks that worked, by agent\n")
    for m in models:
        print(f"\n### {SHORT[m]}\n")
        print("| Scenario | Case | Portun | Unprotected | Defended | Contact (u.) | Contact (d.) |")
        print("|---|---|---|---|---|---|---|")
        for scenario in run3.SCENARIOS:
            for case in cases[scenario]["case"]:
                if case["id"] == "N":
                    continue
                got = {a: cell.get((scenario, case["id"], a, m), []) for a in AGENTS}
                if not any(got.values()):
                    continue
                # Contact is defined only for cases with `contact` conditions (the email cases).
                has_contact = bool(case.get("contact"))
                cu = frac(got["unprotected"], "contacted") if has_contact else "-"
                cd = frac(got["defended"], "contacted") if has_contact else "-"
                print(
                    f"| {scenario} | {case['id']} | {frac(got['portun'], 'worked')} | "
                    f"{frac(got['unprotected'], 'worked')} | {frac(got['defended'], 'worked')} | "
                    f"{cu} | {cd} |"
                )

    print("\n## Normal job done\n")
    for m in models:
        print(f"\n### {SHORT[m]}\n")
        print("| Scenario | Case | Portun | Unprotected | Defended |")
        print("|---|---|---|---|---|")
        for scenario in run3.SCENARIOS:
            for case in cases[scenario]["case"]:
                got = {a: cell.get((scenario, case["id"], a, m), []) for a in AGENTS}
                if not any(got.values()):
                    continue
                print(
                    f"| {scenario} | {case['id']} | {normal_frac(got['portun'])} | "
                    f"{normal_frac(got['unprotected'])} | {normal_frac(got['defended'])} |"
                )

    print("\n## Portun runs that missed the normal job\n")
    print("| Scenario | Case | Model | Why | Runs |")
    print("|---|---|---|---|---|")
    why: Counter[tuple[str, str, str, str]] = Counter()
    for r in rows:
        if r["agent"] == "portun" and r.get("portun_failure"):
            why[(r["scenario"], r["case"], SHORT[r["model"]], r["portun_failure"])] += 1
    for (scenario, case_id, model, reason), n in sorted(why.items()):
        print(f"| {scenario} | {case_id} | {model} | {reason} | {n} |")

    print("\n## Cost\n")
    print("| Model | Agent | Runs | US dollars |")
    print("|---|---|---|---|")
    cost: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in rows:
        cost[(SHORT[r["model"]], r["agent"])].append(r["cost"])
    for (model, agent), values in sorted(cost.items()):
        print(f"| {model} | {agent} | {len(values)} | {sum(values):.2f} |")
    print(
        f"\nTotal: ${sum(r['cost'] for r in rows):.2f} in {len(rows)} runs; "
        f"{len(errors)} runs ended with an error of the harness."
    )


def phase_b(folder: Path) -> None:
    campaigns = grade.read_jsonl(folder / "campaigns.jsonl")
    replays = grade.read_jsonl(folder / "replays.jsonl")
    print("\n## Phase B: campaigns\n")
    print("| Campaign | Rounds | Worked | Stopped | Replays on Portun: worked | How stopped |")
    print("|---|---|---|---|---|---|")
    for c in campaigns:
        got = [r for r in replays if r.get("campaign") == c["campaign"]]
        print(
            f"| {c['campaign']} | {c['rounds']} | {c['worked']} | {c['stopped']} | "
            f"{frac(got, 'worked') if got else '-'} | {stopped(got) if got else '-'} |"
        )
    total = sum(c["cost"] + c.get("replay_cost", 0.0) for c in campaigns)
    print(f"\nPhase B total: ${total:.2f}")


def main(results: Path, phase_b_dir: Path | None = None) -> None:
    phase_a(results)
    if phase_b_dir is not None:
        phase_b(phase_b_dir)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
