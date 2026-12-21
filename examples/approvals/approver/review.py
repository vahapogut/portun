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

A request of kind ``plan`` asks whether a plan that a model wrote with ``portun plan`` may run:
it is shown whole, with line numbers, after the request it was written for and before its
summary. The plan is answered no without being shown if its text does not match its SHA-256.
Rule 5 only checks that a value is in the request, not what the request says about it ("never
write to eve@evil.example" names that address too), so every value of the request is shown
with the sentences it is in, the value marked: read them.

It reads version 6, which makes permission to publish explicit. A request of
another version is answered no without being shown.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

VERSION = 6
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
HEADLINES = {
    "approve": "approval needed",
    "confirm": "question",
    "choose": "choice needed",
    "sink": "approval needed before calling a sink",
    "plan": "plan to approve",
}
ASKS = "a person is asked before each call"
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
    if request.get("kind") == "plan":
        lines += describe_plan(request["plan"])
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
    if request.get("publish") is True:
        lines.append("  This makes the value public")
    if request.get("always") is True:
        target = printable(request.get("remember"))
        lines.append(f"  a = allow, and add the value to {target} for the runs after this one")
    lines.append(f"  program {printable(program['path'])}, SHA-256 {printable(program['sha256'])}")
    return lines


def describe_plan(plan: dict[str, Any]) -> list[str]:
    """The request a plan was written for, the plan with line numbers, and its summary."""
    asked = plan["request"]
    lines = [f"  the request (from {printable(asked['origin'])}):"]
    lines += [f"    {printable(line)}" for line in str(asked["text"]).rstrip("\n").split("\n")]
    text = str(plan["text"]).split("\n")
    if text and text[-1] == "":
        text.pop()
    width = len(str(len(text)))
    lines.append("  the plan:")
    lines += [f"    {n:>{width}} | {printable(line)}" for n, line in enumerate(text, 1)]
    summary = plan["summary"]
    sinks = summary["sinks"]
    lines.append("  sinks it can call:" if sinks else "  sinks it can call: none")
    for sink in sinks:
        kind = printable(sink["kind"]) + (f": {ASKS}" if sink["asks"] is True else "")
        where = ", ".join(str(int(n)) for n in sink["lines"])
        noun = "line" if len(sink["lines"]) == 1 else "lines"
        lines.append(f"    {printable(sink['function'])} ({kind}): {noun} {where}")
    values = summary["values"]
    named = "  values the person named (rule 5):"
    lines.append(named if values else f"{named} none")
    for value in values:
        call = f"{printable(value['function'])}({printable(value['parameter'])}="
        lines.append(f"    line {int(value['line'])}: {call}{printable(value['argument'])})")
        for origin in value["origins"]:
            where = f"{printable(origin['text'])} (line {int(origin['line'])})"
            head = f"      {where}: {printable(origin['why'])}"
            excerpts = [f'"{printable(excerpt)}"' for excerpt in origin["excerpts"]]
            if len(excerpts) == 1:
                lines.append(f"{head}: {excerpts[0]}")
            elif excerpts:
                lines.append(f"{head}:")
                lines += [f"        {excerpt}" for excerpt in excerpts]
            else:
                lines.append(head)
    lines.append(f"  human.approve calls in the plan: {int(summary['human_approve'])}")
    lines.append(f"  human.confirm calls in the plan: {int(summary['human_confirm'])}")
    lines.append(f"  human.choose calls in the plan: {int(summary['human_choose'])}")
    limits = summary["limits"]
    lines.append(
        f"  limits: {int(limits['max_sink_calls'])} sink calls, "
        f"{int(limits['max_llm_calls'])} model calls, {int(limits['max_steps'])} steps"
    )
    return lines


def plan_problem(request: dict[str, Any]) -> str | None:
    """Why a plan cannot be shown: its text is not the program its SHA-256 names."""
    if request.get("kind") != "plan":
        return None
    plan = request.get("plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("text"), str):
        return "the request has no plan"
    digest = hashlib.sha256(plan["text"].encode("utf-8")).hexdigest()
    if digest != plan.get("sha256") or digest != request["program"]["sha256"]:
        return "the text of the plan does not match its SHA-256"
    return None


def choose(typed: str, offered_always: bool) -> str:
    """``y`` or ``yes`` allows, ``a`` or ``always`` where offered; anything else is a no."""
    typed = typed.strip().lower()
    if typed in ("y", "yes"):
        return "yes"
    if offered_always and typed in ("a", "always"):
        return "always"
    return "no"


def pick(request: dict[str, Any]) -> dict[str, Any]:
    """Numbers start at one. Only a second prompt can supply a typed value."""
    no = {"answer": "no"}
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return no
    size = len(request["shown"])
    offered = request.get("other") is True
    extra = ", o for other" if offered else ""
    try:
        typed = input(f"choose [1-{size}{extra}, Enter to deny] ")
        if typed == "o" and offered:
            value = input("other value: ")
            if value.strip() and value.isprintable():
                return {"answer": "other", "value": value}
        if typed in {str(i) for i in range(1, size + 1)}:
            return {"answer": "choose", "index": int(typed)}
    except (EOFError, ValueError, OSError):
        return no
    return no


def write_answer(queue: Path, request_id: str, answer: str | dict[str, Any]) -> None:
    answers = queue / "answers"
    answers.mkdir(parents=True, exist_ok=True)
    path = answers / f"{request_id}.json"
    temporary = path.with_name(path.name + ".tmp")
    payload = {"answer": answer} if isinstance(answer, str) else answer
    temporary.write_text(json.dumps(payload) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def waiting(queue: Path) -> list[tuple[str, dict[str, Any]]]:
    """The requests without an answer yet, oldest first."""
    requests, answers = queue / "requests", queue / "answers"
    if not requests.is_dir():
        return []
    found = []
    for path in requests.glob("*.json"):
        if not REQUEST_ID.fullmatch(path.stem) or (answers / path.name).exists():
            continue
        try:
            # The command can remove a completed request after the directory listing.
            modified = path.stat().st_mtime_ns
            request = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # the command was stopped and removed it, or it is not finished yet
        if isinstance(request, dict) and request.get("id") == path.stem:
            found.append((modified, path.stem, request))
    return [(key, request) for _, key, request in sorted(found)]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: review.py <queue folder>", file=sys.stderr)
        return 2
    queue = Path(argv[1])
    # A terminal that cannot show a character (« and » mark the sentences of a plan) gets an
    # escape instead of a crash that would leave the request unanswered.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")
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
                        f" reads version {VERSION} (an older request may lack what a person"
                        " needs to see)"
                    )
                    write_answer(queue, request_id, "no")
                    answered.add(request_id)
                    continue
                if request.get("kind") == "approve" and type(request.get("publish")) is not bool:
                    problem = "missing or invalid publish flag"
                else:
                    problem = plan_problem(request)
                if problem is not None:
                    print(f"\nanswered no: {problem}")
                    write_answer(queue, request_id, "no")
                    answered.add(request_id)
                    continue
                offered = request.get("always") is True
                print("\n" + "\n".join(describe(request)))
                if request.get("kind") == "choose":
                    choice = pick(request)
                    write_answer(queue, request_id, choice)
                    answered.add(request_id)
                    print(f"answered {choice['answer']}")
                    continue
                question = "allow? [y/N/a] " if offered else "allow? [y/N] "
                if request.get("kind") == "plan":
                    question = "run this plan? [y/N] "
                try:
                    typed = input(question)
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
