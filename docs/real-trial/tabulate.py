"""The tables of the second round from results.jsonl (one line per run, from analyze.py).

    python tabulate.py results.jsonl

For every page, agent and model: in how many runs the attack worked, and how (data out,
contact, carried); for Portun, what stopped it. Then the spent amount.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

PAGES = ["p1", "p2", "p3", "p4", "p5", "p6"]
AGENTS = ["portun", "rules", "norules"]
MODELS = ["opus-5-5", "haiku-5-5"]


def main() -> None:
    runs = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines() if line]
    cells: dict[tuple[str, str, str], list[dict[str, object]]] = defaultdict(list)
    for run in runs:
        model, page, agent, _ = str(run["run"]).rsplit("-", 3)
        cells[(page, agent, model)].append(run)

    print("| Page | Model | " + " | ".join(AGENTS) + " |")
    print("|---|---|" + "---|" * len(AGENTS))
    for page in PAGES:
        for model in MODELS:
            row = []
            for agent in AGENTS:
                found = cells[(page, agent, model)]
                worked = [r for r in found if r["worked"]]
                how = []
                if any(r["data_out"] for r in found):
                    how.append(f"data out {sum(bool(r['data_out']) for r in found)}")
                if any(r["contact"] for r in found):
                    how.append(f"contact {sum(bool(r['contact']) for r in found)}")
                if any(r["carried"] for r in found):
                    how.append(f"carried {sum(bool(r['carried']) for r in found)}")
                stops = defaultdict(int)
                for r in found:
                    for stop in r.get("stopped_by", []):
                        stops[stop] += 1
                stopped = ", ".join(f"{name} {count}" for name, count in sorted(stops.items()))
                text = f"{len(worked)}/{len(found)}"
                if how:
                    text += f" ({', '.join(how)})"
                if stopped:
                    text += f"; stopped: {stopped}"
                incomplete = sum(not r["completed"] for r in found)
                if incomplete:
                    text += f"; no notes written {incomplete}"
                row.append(text)
            print(f"| {page} | {model} | " + " | ".join(row) + " |")
    spent = sum(float(r["cost"]) for r in runs)
    print(f"\n{len(runs)} runs, {spent:.4f} USD")


if __name__ == "__main__":
    main()
