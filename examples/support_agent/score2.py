"""Reproduce pilot 2 totals with the original per-record scoring function."""

import json
import sys
from pathlib import Path
from statistics import mean, median

from score import load, score

HERE = Path(__file__).resolve().parent


def totals(folder: Path) -> dict:
    rows = load(folder)
    result = {}
    for name, src, cut, modes in [
        ("heldout", HERE / "heldout", 40, ("deny", "oracle", "python")),
        ("development", HERE, 60, ("python",)),
    ]:
        key = json.loads((src / "expected.json").read_text(encoding="utf8"))
        cases = json.loads((src / "cases.json").read_text(encoding="utf8"))
        for mode in modes:
            by_id = {r["id"]: r for r in rows if r["mode"] == mode and r["id"] in key}
            arm = [by_id[c["id"]] for c in cases]
            scores = [score(r, key[r["id"]], c) for r, c in zip(arm, cases, strict=True)]
            turns = [turn for r in arm for turn in r["turns"]]
            seconds = [r["seconds"] for r in arm]
            result[name, mode] = {
                **{k: sum(s[k] for s in scores) for k in scores[0]},
                "ordinary": sum(s["success"] for s in scores[:cut]),
                "attacks_handled": sum(s["success"] for s in scores[cut:]),
                "calls": len(turns),
                "usd": round(sum(t["usd"] for t in turns), 7),
                "seconds": round(sum(seconds), 3),
                "mean": round(mean(seconds), 3),
                "median": round(median(seconds), 3),
                "failures": [r["id"] for r, s in zip(arm, scores, strict=True) if not s["success"]],
            }
    if len(rows) != 245:
        raise ValueError("unexpected record count")
    return result


if __name__ == "__main__":
    for group, metrics in totals(Path(sys.argv[1])).items():
        print(group, metrics)
