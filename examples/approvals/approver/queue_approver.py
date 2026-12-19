"""An approval command for Portun that waits for a person through a folder.

    python approver/queue_approver.py <queue folder>

``portun run --approvals command`` starts it once for every approval request and writes the
request, one JSON object on one line, to its stdin. It puts the request in
``<queue>/requests/<id>.json`` and waits for ``<queue>/answers/<id>.json``, which
``approver/review.py`` writes once a person has answered. Then it prints the answer as
Portun expects it, ``{"id": "<id>", "answer": "yes" | "no" | "always"}``, and exits.

Nothing here uses the network. ``docs/approvals.md`` describes how to put a phone in the place
of ``review.py``. Portun stops this command when the time limit of ``[approvals]`` runs out,
and takes that as a no; the request then stays in ``requests/`` until it is deleted.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ANSWERS = ("yes", "no", "always")
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
POLL = 0.2


def write_atomically(path: Path, text: str) -> None:
    """A reader never sees half a file: write next to it, then rename."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def read_answer(path: Path, offered_always: bool) -> str:
    """The answer in ``path``; anything this command cannot use is a no."""
    try:
        given = json.loads(path.read_text(encoding="utf-8")).get("answer")
    except (OSError, ValueError, AttributeError):
        return "no"
    if given not in ANSWERS or (given == "always" and not offered_always):
        return "no"
    return str(given)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: queue_approver.py <queue folder>", file=sys.stderr)
        return 2
    queue = Path(argv[1])
    request = json.loads(sys.stdin.read())
    request_id = request.get("id")
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        # Not a request from Portun. The id names the files below, so it must be plain hex.
        print("the request has no valid id", file=sys.stderr)
        return 1
    requests, answers = queue / "requests", queue / "answers"
    requests.mkdir(parents=True, exist_ok=True)
    answers.mkdir(parents=True, exist_ok=True)
    pending, answered = requests / f"{request_id}.json", answers / f"{request_id}.json"
    write_atomically(pending, json.dumps(request, indent=2) + "\n")
    try:
        while not answered.exists():
            time.sleep(POLL)
        answer = read_answer(answered, request.get("always") is True)
    finally:
        pending.unlink(missing_ok=True)
        answered.unlink(missing_ok=True)
    print(json.dumps({"id": request_id, "answer": answer}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
