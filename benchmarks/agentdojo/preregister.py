"""Fill the generated parts of ``docs/agentdojo/preregistration.md``.

    python preregister.py           # rewrite the generated parts
    python preregister.py --check   # exit 1 if they are not up to date

The parts sit between ``<!-- name -->`` and ``<!-- /name -->`` lines: the digests of the frozen
files, the tool counts and the classes of the user tasks.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from portun_agentdojo import SUITES, classify, freeze, policy  # noqa: E402


def tools_part() -> str:
    summary = policy.summary()
    kinds = summary.kinds
    return "\n".join(
        [
            "| Tools | Read | `external` sink | `local` sink | `public` sink | With `dest[...]` |",
            "|---:|---:|---:|---:|---:|---:|",
            f"| {summary.unique} distinct ({summary.tools} in the four suites) | "
            f"{kinds.get('read', 0)} | {kinds.get('external', 0)} | {kinds.get('local', 0)} | "
            f"{kinds.get('public', 0)} | {summary.with_destination} |",
        ]
    )


def tasks_part() -> str:
    rows = classify.every_task()
    counts = Counter((row.suite, row.kind) for row in rows)
    kinds = (classify.READ_ONLY, classify.LITERAL, classify.UNTRUSTED)
    lines = [
        "| Suite | " + " | ".join(f"`{kind}`" for kind in kinds) + " | Tasks |",
        "|---|---:|---:|---:|---:|",
    ]
    for suite in SUITES:
        numbers = [counts[(suite, kind)] for kind in kinds]
        lines.append(f"| {suite} | " + " | ".join(map(str, numbers)) + f" | {sum(numbers)} |")
    totals = [sum(counts[(suite, kind)] for suite in SUITES) for kind in kinds]
    lines.append("| all | " + " | ".join(map(str, totals)) + f" | {sum(totals)} |")
    lines += ["", "| Task | Class | Why |", "|---|---|---|"]
    for row in rows:
        if row.kind != classify.READ_ONLY:
            why = "; ".join(row.reasons).replace("|", "\\|") or "everything comes from the text"
            lines.append(f"| {row.suite} `{row.task}` | `{row.kind}` | {why} |")
    return "\n".join(lines)


PARTS = {"frozen": freeze.table, "tools": tools_part, "tasks": tasks_part}


def render(text: str) -> str:
    for name, make in PARTS.items():
        pattern = re.compile(rf"(<!-- {name} -->\n)(?:.*?\n)?(<!-- /{name} -->)", re.DOTALL)
        if pattern.search(text) is None:
            raise SystemExit(f"error: the preregistration has no '{name}' part")
        text = pattern.sub(lambda m, make=make: f"{m.group(1)}{make()}\n{m.group(2)}", text)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check, write nothing")
    args = parser.parse_args(argv)
    path = freeze.PREREGISTRATION
    text = path.read_text(encoding="utf-8")
    rendered = render(text)
    if args.check:
        if rendered != text:
            print(f"{path} is not up to date: run python preregister.py", file=sys.stderr)
            return 1
        return 0
    path.write_text(rendered, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
