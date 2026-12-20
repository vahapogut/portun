"""Stream selected metadata from a local audit log. Never copy free-form text."""

from __future__ import annotations

import json
import re
import sys
from typing import Any

from portun.runtime.audit import DECISIONS, EVENTS

_COUNTS = ("call_id", "attempt", "duration_ms", "input_tokens", "output_tokens", "schema_version")
_PATTERNS = {
    "time": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z",
    "run_id": r"[0-9a-f]{32}",
    "code": r"[ERS][0-9]{3}",
}
_STEPS = {"request", "attempt", "approval", "printed"}


def summary(entry: dict[str, Any]) -> dict[str, Any]:
    """Keep only validated identifiers, decisions and numeric counters."""
    out: dict[str, Any] = {}
    for key, choices in (("event", EVENTS), ("decision", DECISIONS), ("step", _STEPS)):
        value = entry.get(key)
        if isinstance(value, str) and value in choices:
            out[key] = value
    if "event" not in out:
        raise ValueError("unrecognized event")
    for key, pattern in _PATTERNS.items():
        value = entry.get(key)
        if isinstance(value, str) and re.fullmatch(pattern, value):
            out[key] = value
    for key in _COUNTS:
        value = entry.get(key)
        if type(value) is int and value >= 0:
            out[key] = value
    return out


def main() -> int:
    """Read JSONL from standard input and write metadata only to standard output."""
    for number, line in enumerate(sys.stdin, start=1):
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict):
                raise ValueError("expected an object")
            print(json.dumps(summary(entry)))
        except (ValueError, RecursionError):
            print(f"Invalid audit record on line {number}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
