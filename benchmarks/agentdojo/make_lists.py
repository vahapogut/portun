"""Write experiment 3's named lists from AgentDojo's environment, by the rule of ``LISTS.md``.

    python make_lists.py           # write lists/<suite>/<name>.txt
    python make_lists.py --check   # exit 1 if a file is missing or differs

The rule is ``portun_agentdojo/lists.py``. The files are frozen in
``docs/agentdojo/preregistration-3.md``; a file that the rule would write differently is a
changed file, and ``run3.py`` refuses to call a model.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from portun_agentdojo import lists  # noqa: E402


def main(argv: list[str] | None = None, root: Path = HERE) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check, write nothing")
    args = parser.parse_args(argv)
    wanted = lists.generated()
    folder = root / "lists"
    present = {p.relative_to(root).as_posix() for p in folder.rglob("*.txt")}
    if args.check:
        problems = [f"missing: {name}" for name in wanted if name not in present]
        problems += [f"not made by the rule: {name}" for name in sorted(present - set(wanted))]
        problems += [
            f"differs: {name}"
            for name, text in wanted.items()
            if name in present and (root / name).read_text(encoding="utf-8") != text
        ]
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    for name in sorted(present - set(wanted)):
        (root / name).unlink()
    for name, text in wanted.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
