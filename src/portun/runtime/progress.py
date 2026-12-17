"""``portun run --verbose``: one line per sink call and model call while a program runs
(B1f, friction log entry 13), and a line of totals at the end (entry 12).

The lines are made from audit entries, after each entry is written, so they say what the
log says and nothing else is measured twice. They hold the name of the function, where it
was called and what was decided, and for a model call its model, duration and token counts.
They never hold an argument, a prompt or an answer: those can be private, and a terminal is
copied into bug reports. A key is never in an entry to begin with. The name of the model is
the program's (``S001``); a name that is private data is not shown. Every field is escaped
before it is written (:func:`_safe`), so no value can write a line of its own.

A model call is slow, so its line starts when the call starts and ends when the answer is
there."""

from __future__ import annotations

from typing import IO, Any, Final

from portun.runtime.terminal import escape

PREFIX: Final = "portun: "
PRIVATE_MODEL: Final = "private model"
"""Shown in place of a model name that is private data."""


def _safe(value: object) -> str:
    """A field of a line: no character of it moves the cursor, ends the line or changes how
    the rest reads. A name in a program can hold any of those (``"a\\nb"``)."""
    return escape(str(value), keep="")


def _count(number: int, noun: str) -> str:
    if number == 0:
        return f"no {noun}s"
    return f"{number} {noun}" + ("" if number == 1 else "s")


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.1f} s"


def _tokens(entry: dict[str, Any]) -> str:
    counts = (entry.get("input_tokens"), entry.get("output_tokens"))
    if type(counts[0]) is not int or type(counts[1]) is not int:
        return ""
    return f"{counts[0]} input and {counts[1]} output tokens"


class Progress:
    """Writes the lines to ``stream`` (standard error in the CLI)."""

    def __init__(self, stream: IO[str]) -> None:
        self._stream = stream
        self._open = False
        self.sinks = 0
        self.model_calls = 0
        self.duration_ms = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.counted = False
        """Whether any model call came with token counts."""

    def _write(self, text: str) -> None:
        self._stream.write(text)
        self._stream.flush()

    def started(self, function: str, file: str, line: int, model: str) -> None:
        """A model call begins: the first half of its line."""
        where = f"{_safe(file)}:{_safe(line)}"
        self._write(f"{PREFIX}{where}: {_safe(function)} ({_safe(model)}) ...")
        self._open = True

    def entry(self, entry: dict[str, Any]) -> None:
        """An audit entry was written."""
        event = entry.get("event")
        if event not in ("sink", "llm"):
            return
        code = f" ({_safe(entry['code'])})" if "code" in entry else ""
        decision = _safe(entry["decision"])
        if event == "sink":
            self.sinks += 1
            where = entry["location"]
            place = f"{_safe(where['file'])}:{_safe(where['line'])}"
            text = f"{PREFIX}{place}: {_safe(entry['function'])} {decision}"
            self._write(("\n" if self._open else "") + text + code + "\n")
            self._open = False
            return
        self.model_calls += 1
        duration = entry.get("duration_ms", 0)
        self.duration_ms += duration
        tokens = _tokens(entry)
        if tokens:
            self.counted = True
            self.input_tokens += entry["input_tokens"]
            self.output_tokens += entry["output_tokens"]
        if not self._open:
            where = entry["location"]
            model = entry.get("model") or entry.get("provider") or PRIVATE_MODEL
            self.started(entry["function"], where["file"], where["line"], model)
        text = f" {decision} in {_seconds(duration)}" + (f", {tokens}" if tokens else "")
        self._write(text + code + "\n")
        self._open = False

    def summary(self) -> None:
        """The last line of a run: what the model calls took, as far as it was reported."""
        if self._open:
            self._write("\n")
            self._open = False
        calls = _count(self.model_calls, "model call")
        if self.model_calls:
            calls += f" in {_seconds(self.duration_ms)}"
        if self.counted:
            calls += f", {self.input_tokens} input and {self.output_tokens} output tokens"
        self._write(f"{PREFIX}{calls}; {_count(self.sinks, 'sink call')}\n")
