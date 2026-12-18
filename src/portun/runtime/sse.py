"""Server-Sent Events, read as the HTML standard says (ADR-0087).

An MCP server over Streamable HTTP may answer a request with an event stream: notifications,
then the answer. The server chooses how its bytes are split into chunks, so the parser keeps
whatever it has not finished and gives back whole events only. Every byte it holds counts
towards a limit: an event, or a line that never ends, cannot grow without a bound.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

_BOM: Final = b"\xef\xbb\xbf"
_FIELD_ROOM: Final = 64
"""Bytes a line may have beyond the limit: its field name and colon."""


class SSEError(Exception):
    """The stream cannot be read. The message is Portun's own text, never the server's."""


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    data: str


class SSEParser:
    """Feed it bytes as they arrive; it returns the events they complete.

    Lines end with CR, LF or CRLF. A line that starts with ``:`` is a comment. ``data``
    lines are joined with line breaks; ``event`` sets the type (``message`` by default);
    ``id``, ``retry`` and unknown fields change nothing here, since Portun never resumes a
    stream. An event is dispatched at an empty line, and only if it had a ``data`` line.
    A byte order mark is skipped at the start of the stream only. ``limit`` bounds the data
    of one event in bytes."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._buffer = bytearray()
        self._scanned = 0
        """How much of the buffer is known to hold no line end."""
        self._started = False
        self._skip_lf = False
        """The last line ended with CR: an LF right after it ends nothing."""
        self._data: list[str] = []
        self._size = 0
        self._type = ""

    def feed(self, chunk: bytes) -> list[Event]:
        self._buffer.extend(chunk)
        if not self._started:
            if len(self._buffer) < len(_BOM) and _BOM.startswith(bytes(self._buffer)):
                return []
            if self._buffer.startswith(_BOM):
                del self._buffer[: len(_BOM)]
            self._started = True
        events: list[Event] = []
        start = 0
        buffer = self._buffer
        while True:
            if self._skip_lf and start < len(buffer):
                if buffer[start] == 0x0A:
                    start += 1
                self._skip_lf = False
            scan = max(start, self._scanned)
            ends = [i for i in (buffer.find(b"\r", scan), buffer.find(b"\n", scan)) if i >= 0]
            if not ends:
                self._scanned = len(buffer)
                break
            end = min(ends)
            self._line(bytes(buffer[start:end]), events)
            self._skip_lf = buffer[end] == 0x0D
            start = end + 1
            self._scanned = start
        if start:
            del buffer[:start]
            self._scanned -= start
        if len(buffer) > self.limit + _FIELD_ROOM:
            raise SSEError("an event longer than the limit")
        return events

    def _line(self, raw: bytes, events: list[Event]) -> None:
        if not raw:
            self._dispatch(events)
            return
        if raw.startswith(b":"):
            return
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise SSEError("text that is not UTF-8") from None
        field, colon, value = line.partition(":")
        if colon and value.startswith(" "):
            value = value[1:]
        if field == "data":
            self._size += len(raw) + 1
            if self._size > self.limit:
                raise SSEError("an event longer than the limit")
            self._data.append(value)
        elif field == "event":
            self._type = value

    def _dispatch(self, events: list[Event]) -> None:
        if self._data:
            events.append(Event(self._type or "message", "\n".join(self._data)))
        self._data = []
        self._size = 0
        self._type = ""


__all__ = ["Event", "SSEError", "SSEParser"]
