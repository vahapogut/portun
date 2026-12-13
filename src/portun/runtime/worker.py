"""The worker process of ``[python] isolation = "process"`` (ADR-0061).

Started by :class:`~portun.runtime.isolation.ProcessModules` (inside bubblewrap on Linux). It
imports the declared pure modules and runs every handle operation through an ordinary
:class:`~portun.runtime.python_bridge.PureModules`, so the pure-call window applies here too.
Objects stay in this process under a number; requests and replies are lines of tagged JSON on
the original standard input and output. Module code that prints writes to ``os.devnull``.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from typing import Any, BinaryIO, Final

from portun.runtime.isolation import decode, encode, operations
from portun.runtime.python_bridge import PureModules
from portun.runtime.values import Fault, Group, Handle

_DONE: Final = object()


class Worker:
    """The objects of one program run, and the requests that use them."""

    def __init__(self, declared: list[str], path: list[str]) -> None:
        self.pure = PureModules(declared, path)
        self.group = Group()
        self.objects: dict[int, Handle] = {}
        self.iterators: dict[int, Iterator[Any]] = {}
        self.operations = operations()
        self.counter = 0

    def _number(self) -> int:
        self.counter += 1
        return self.counter

    def _reference(self, handle: Handle) -> dict[str, Any]:
        number = self._number()
        self.objects[number] = handle
        return {"h": number, "t": handle.python_type}

    def _object(self, ref: dict[str, Any]) -> Handle:
        found = self.objects.get(ref.get("h"))  # type: ignore[arg-type]
        if found is None:
            raise Fault("R303", "a Python object from another run cannot be used here")
        return found

    def handle(self, request: dict[str, Any]) -> Any:
        op = request.get("op")
        if op == "load":
            return self._reference(self.pure.load(str(request["module"])))
        if op == "apply":
            fn = self.operations.get(request.get("fn"))  # type: ignore[arg-type]
            if fn is None:
                raise Fault("R303", "internal error: unknown operation")
            args = [decode(arg, self._object) for arg in request["args"]]
            return encode(self.pure.apply(self.group, fn, args), self._reference)
        if op == "iter":
            iterator = self.pure.iterate(self._object({"h": request.get("h")}))
            number = self._number()
            self.iterators[number] = iterator
            return number
        if op == "next":
            item = next(self.iterators[request["it"]], _DONE)
            return {"done": True} if item is _DONE else {"item": encode(item, self._reference)}
        if op == "drop":
            self.iterators.pop(request.get("it"), None)  # type: ignore[arg-type]
            return None
        raise Fault("R303", "internal error: unknown request")


def serve(worker: Worker, requests: BinaryIO, replies: BinaryIO) -> None:
    for line in requests:
        try:
            reply: dict[str, Any] = {"ok": worker.handle(json.loads(line))}
        except Fault as fault:
            reply = {"fault": [fault.code, fault.message, fault.help]}
        except Exception as error:  # a broken request or a bug: report it, keep serving
            reply = internal_error(error)
        try:
            data = json.dumps(reply, ensure_ascii=True)
        except ValueError as error:  # an integer too long to write as text
            data = json.dumps(internal_error(error))
        replies.write(data.encode("ascii") + b"\n")
        replies.flush()


def internal_error(error: Exception) -> dict[str, Any]:
    return {"fault": ["R317", f"internal error in the isolated process: {error!r}", []]}


def main() -> None:
    config = json.loads(sys.argv[1])
    requests = os.fdopen(os.dup(0), "rb")
    replies = os.fdopen(os.dup(1), "wb")
    # Module code must not write into the protocol: its standard streams go nowhere.
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115 - lives as long as the process
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    serve(Worker(config["declared"], config["path"]), requests, replies)


if __name__ == "__main__":  # pragma: no cover - started through ProcessModules
    main()
