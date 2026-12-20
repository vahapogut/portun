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

The log fails closed before dispatch. Failure to log a result also stops the run (``R315``),
but the operation may already have taken effect.
JSON escapes every control character, so the log is safe to print.
"""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final, Protocol

from portun import __version__
from portun.labels import Label
from portun.runtime.values import Fault, to_repr

PREVIEW_LENGTH: Final = 32
SCHEMA_VERSION: Final = 2
EVENTS: Final = frozenset(
    {"sink", "declassify", "approval", "llm", "var", "read", "mcp", "plan", "result"}
)
DECISIONS: Final = frozenset(
    {
        "allowed",
        "blocked",
        "approved",
        "denied",
        "failed",
        "set",
        "compared",
        "accepted",
        "refused",
        "succeeded",
        "unknown",
    }
)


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
    """Append decisions and outcomes for one run. In-memory traces retain the decision API.

    A result can only say that the implementation returned a valid value. If a
    process stops between entries, a missing result leaves the effect unknown.
    """

    def __init__(
        self, path: Path, *, content: bool = False, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.path = path
        self.run_id = uuid.uuid4().hex
        self._calls = 0
        self.content = content
        self._clock = clock
        self._file: IO[str] | None = None

    def write(self, entry: dict[str, Any]) -> None:
        line = json.dumps(
            {
                "time": timestamp(self._clock()),
                "run_id": self.run_id,
                "schema_version": SCHEMA_VERSION,
                "portun_version": __version__,
                **entry,
            }
        )
        try:
            if self._file is None:
                self._file = open(  # noqa: SIM115 - one stream per run, closed by close()
                    self.path,
                    "a",
                    encoding="utf-8",
                    newline="\n",
                    opener=lambda path, flags: os.open(path, flags, 0o600),
                )
            self._file.write(line + "\n")
            self._file.flush()
        except OSError as error:
            # A failed flush can fail again on close. Preserve the original R315.
            with contextlib.suppress(OSError):
                self.close()
            reason = error.strerror or type(error).__name__
            status = (
                "the call may have taken effect; check its destination before retrying"
                if entry.get("event") == "result"
                else "the action was not performed"
            )
            raise Fault(
                "R315",
                "cannot write the audit log",
                help=[f"{self.path}: {reason}", status],
            ) from None

    def next_call_id(self) -> int:
        self._calls += 1
        return self._calls

    def close(self) -> None:
        if self._file is not None:
            stream, self._file = self._file, None
            stream.close()
