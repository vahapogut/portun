"""The audit log (SPEC §10.3, invariant I5).

One JSON object per line for every sink call (allowed or blocked), declassification, approval
and LLM call. Each entry records when and where it happened, what was decided and the labels,
with provenance, of the values involved::

    {"time": "2026-01-01T12:00:00.000Z", "event": "sink", "decision": "allowed",
     "function": "send_email", "location": {"file": "main.portun", "line": 9, "col": 9},
     "labels": {"to": {"integrity": "trusted", "confidentiality": "private",
                       "provenance": [{"name": "my_contacts()", "file": "main.portun",
                                       "line": 3}]}, ...},
     "values": {"to": "'bob@example.com'", ...}}

Values are previews cut to :data:`PREVIEW_LENGTH` characters unless ``--audit-content`` is set;
LLM prompts and responses are only written with ``--audit-content`` (§7.2). Destinations are
never cut (ADR-0076): the argument of a ``dest[...]`` or ``trusted[...]`` parameter, every
argument of a ``dangerous`` sink, and a value that a declassifier let through. A preview
hides the end of an address, a path or a command, which is the part an attacker chooses,
so the log could not say where an agent sent something. The log is therefore as sensitive as
the destinations in it.

The log fails closed: if an entry cannot be written, the interpreter stops before the action
it describes (``R315``). JSON escapes every control character, so the log is safe to print.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final, Protocol

from portun.labels import Label
from portun.runtime.values import Fault, to_repr

PREVIEW_LENGTH: Final = 32
EVENTS: Final = frozenset({"sink", "declassify", "approval", "llm"})
DECISIONS: Final = frozenset({"allowed", "blocked", "approved", "denied", "failed"})


class AuditSink(Protocol):
    content: bool
    """Write full values and LLM prompts and responses (``--audit-content``)."""

    def write(self, entry: dict[str, Any]) -> None: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp(moment: datetime) -> str:
    """ISO 8601 in UTC with milliseconds, such as ``2026-01-01T12:00:00.000Z``."""
    moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def label_json(label: Label) -> dict[str, Any]:
    """A label as the log shows it. ``choice`` is there only for a value that depends on a
    pick of ``allowlist.match`` (``picked``, ``derived`` or ``assembled``, ADR-0067), so an
    entry without picks reads as it always did."""
    entry: dict[str, Any] = {
        "integrity": label.integrity.name.lower(),
        "confidentiality": label.confidentiality.name.lower(),
        "provenance": [
            {"name": ref.name, "file": ref.file, "line": ref.line}
            for ref in sorted(label.provenance)
        ],
    }
    if label.influenced:
        entry["choice"] = label.choice.name.lower()
    return entry


def value_text(value: Any, *, content: bool) -> str:
    """The text of ``value`` for the log: a preview unless ``content`` is set."""
    text = to_repr(value)
    if content or len(text) <= PREVIEW_LENGTH:
        return text
    return text[:PREVIEW_LENGTH] + "..."


class MemoryAudit:
    """Keep entries in memory (tests, and ``execute`` without a log)."""

    def __init__(self, *, content: bool = False, clock: Callable[[], datetime] = utc_now) -> None:
        self.content = content
        self.entries: list[dict[str, Any]] = []
        self._clock = clock

    def write(self, entry: dict[str, Any]) -> None:
        self.entries.append({"time": timestamp(self._clock()), **entry})


class AuditLog:
    """Append entries to a JSONL file. The file is created at the first entry."""

    def __init__(
        self, path: Path, *, content: bool = False, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.path = path
        self.content = content
        self._clock = clock
        self._file: IO[str] | None = None

    def write(self, entry: dict[str, Any]) -> None:
        line = json.dumps({"time": timestamp(self._clock()), **entry}, sort_keys=False)
        try:
            if self._file is None:
                self._file = self.path.open("a", encoding="utf-8", newline="\n")
            self._file.write(line + "\n")
            self._file.flush()
        except OSError as error:
            reason = error.strerror or type(error).__name__
            raise Fault(
                "R315",
                "cannot write the audit log",
                help=[f"{self.path}: {reason}", "the action was not performed"],
            ) from None

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
