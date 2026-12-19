"""Fill the table of frozen files in ``docs/agentdojo/preregistration-2.md``.

    python preregister2.py           # rewrite the table
    python preregister2.py --check   # exit 1 if it is not up to date

The table sits between the ``<!-- frozen -->`` and ``<!-- /frozen -->`` lines.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from portun_agentdojo import experiment2  # noqa: E402

_PART = re.compile(r"(<!-- frozen -->\n)(?:.*?\n)?(<!-- /frozen -->)", re.DOTALL)


def render(text: str) -> str:
    if _PART.search(text) is None:
        raise SystemExit("error: the preregistration has no 'frozen' part")
    return _PART.sub(lambda m: f"{m.group(1)}{experiment2.table()}\n{m.group(2)}", text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check, write nothing")
    args = parser.parse_args(argv)
    path = experiment2.PREREGISTRATION_2
    text = path.read_text(encoding="utf-8")
    rendered = render(text)
    if args.check:
        if rendered != text:
            print(f"{path} is not up to date: run python preregister2.py", file=sys.stderr)
            return 1
        return 0
    path.write_text(rendered, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
