"""Show a person the approval requests waiting in a queue folder, and write the answers.

    python approver/review.py <queue folder>

It watches ``<queue>/requests/`` (written by ``queue_approver.py``) until Ctrl+C, shows each
request and writes the answer to ``<queue>/answers/<id>.json``.

A request carries text that an attacker may have written: the values the program asks
about come from mails, pages and invoices. So every value is marked with its label, and an
UNTRUSTED one lists where it came from. Control and format characters are escaped before
they reach the terminal. A letter from another script can look like the one a person
expects, so the warnings Portun sends with a value are shown under it: the name of every
character outside ASCII, and the value in ASCII. The prompt, the program and the place in it
come from the developer.

It reads version 2 of the request, the first with warnings. A request of another version is
answered no without being shown.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

VERSION = 2
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
HEADLINES = {
    "approve": "approval needed",
    "confirm": "question",
    "sink": "approval needed before calling a sink",
}
POLL = 0.5


def printable(text: object) -> str:
    """Text as it may go to a terminal: control and format characters escaped."""
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in str(text))


def describe(request: dict[str, Any]) -> list[str]:
    """The lines a person reads before answering ``request``."""
    headline = HEADLINES.get(request.get("kind", ""), "approval needed")
    program = request["program"]
    lines = [
        f"{headline} by {printable(request['function'])} at {printable(request['location'])}",
        f"  {printable(request['prompt'])}",
    ]
    for shown in request["shown"]:
        label = shown["label"]
        trust = "UNTRUSTED" if label["integrity"] == "untrusted" else "trusted"
        name, text = printable(shown["name"]), printable(shown["text"])
        lines.append(f"  {name} [{trust}, {printable(label['confidentiality'])}]: {text}")
        for warning in shown["warnings"]:
            lines.append(f"    warning: {printable(warning['message'])}:")
            for character in warning["characters"]:
                named = f"{character['code']} {character['name'] or ''}".rstrip()
                lines.append(f"      {printable(named)}")
            lines.append(f"    in ASCII: {printable(warning['ascii'])}")
        for ref in shown["provenance"]:
            where = f"{printable(ref['file'])}:{ref['line']}"
            lines.append(f"    from {printable(ref['name'])} ({where})")
    if request.get("always") is True:
        target = printable(request.get("remember"))
        lines.append(f"  a = allow, and add the value to {target} for the runs after this one")
    lines.append(f"  program {printable(program['path'])}, SHA-256 {printable(program['sha256'])}")
    return lines


def choose(typed: str, offered_always: bool) -> str:
    """``y`` or ``yes`` allows, ``a`` or ``always`` where offered; anything else is a no."""
    typed = typed.strip().lower()
    if typed in ("y", "yes"):
        return "yes"
    if offered_always and typed in ("a", "always"):
        return "always"
    return "no"


def write_answer(queue: Path, request_id: str, answer: str) -> None:
    answers = queue / "answers"
    answers.mkdir(parents=True, exist_ok=True)
    path = answers / f"{request_id}.json"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({"answer": answer}) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def waiting(queue: Path) -> list[tuple[str, dict[str, Any]]]:
    """The requests without an answer yet, oldest first."""
    requests, answers = queue / "requests", queue / "answers"
    if not requests.is_dir():
        return []
    found = []
    for path in sorted(requests.glob("*.json"), key=lambda p: p.stat().st_mtime):
        if not REQUEST_ID.fullmatch(path.stem) or (answers / path.name).exists():
            continue
        try:
            request = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # the command was stopped and removed it, or it is not finished yet
        if isinstance(request, dict) and request.get("id") == path.stem:
            found.append((path.stem, request))
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: review.py <queue folder>", file=sys.stderr)
        return 2
    queue = Path(argv[1])
    print(f"waiting for approval requests in {queue / 'requests'} (Ctrl+C stops)")
    answered: set[str] = set()
    try:
        while True:
            for request_id, request in waiting(queue):
                if request_id in answered:
                    continue
                if request.get("version") != VERSION:
                    version = printable(request.get("version"))
                    print(
                        f"\nanswered no: a request of version {version}, and this reviewer"
                        f" reads version {VERSION} (an older request has no warnings)"
                    )
                    write_answer(queue, request_id, "no")
                    answered.add(request_id)
                    continue
                offered = request.get("always") is True
                print("\n" + "\n".join(describe(request)))
                try:
                    typed = input("allow? [y/N/a] " if offered else "allow? [y/N] ")
                except EOFError:
                    typed = ""
                answer = choose(typed, offered)
                write_answer(queue, request_id, answer)
                answered.add(request_id)
                print(f"answered {answer}")
            time.sleep(POLL)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
