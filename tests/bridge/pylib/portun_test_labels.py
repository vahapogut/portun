"""A small pure module for the bridge tests: objects with state, module state and effects."""

from __future__ import annotations

import socket
import subprocess
import sys


class Box:
    def __init__(self, value: object = None) -> None:
        self.items: list[object] = [] if value is None else [value]

    def put(self, value: object) -> None:
        self.items.append(value)

    def put_all(self, other: Box) -> None:
        self.items.extend(other.items)

    def get(self) -> object:
        return self.items[-1] if self.items else ""

    def size(self) -> int:
        return len(self.items)

    def same(self) -> Box:
        return self

    def clear(self) -> None:
        self.items.clear()

    def __len__(self) -> int:
        return len(self.items)

    def __iter__(self):
        return iter(list(self.items))

    def __getitem__(self, index: int) -> object:
        return self.items[index]

    def __setitem__(self, index: int, value: object) -> None:
        self.items[index] = value

    def __bool__(self) -> bool:
        return bool(self.items)

    def __str__(self) -> str:
        return f"Box({len(self.items)})"

    def __add__(self, other: Box) -> Box:
        box = Box()
        box.items = self.items + other.items
        return box


class Shelf:
    """A Python object that holds another one."""

    def __init__(self) -> None:
        self.box = Box()


class NoTruth:
    def __bool__(self) -> bool:
        raise ValueError("no truth value")


class Stream:
    """An iterator that counts the steps taken: iterating it changes it."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.taken = 0

    def __iter__(self) -> Stream:
        return self

    def __next__(self) -> int:
        if self.taken >= self.limit:
            raise StopIteration
        self.taken += 1
        return self.taken


_memory: list[object] = []


def remember(value: object) -> None:
    _memory.append(value)


def recall() -> object:
    return _memory[-1] if _memory else ""


def echo(value: object) -> object:
    return value


def numbers() -> list[int]:
    return [1, 2, 3]


def nested() -> dict[str, object]:
    return {"a": [1, {"b": None}], "c": (True, 2.5)}


def boxes() -> list[Box]:
    return [Box("x"), Box("y")]


def fail() -> None:
    raise ValueError("bad \x1b[31m input")


def connect() -> None:
    socket.socket()


def spawn() -> None:
    subprocess.run([sys.executable, "-c", "pass"], check=False)


def write(path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("x")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def quiet_connect() -> str:
    try:
        socket.socket()
    except OSError:
        return "offline"
    return "online"


# ---------------------------------------------------------------------- the boundary (ADR-0066)
# Code of modules that are not declared as pure, left where a program could pick it up.

from _weakrefset import WeakSet as PrivateSet  # noqa: E402, F401 - private, written in Python
from functools import reduce  # noqa: E402, F401 - from the private module `_functools`
from operator import attrgetter  # noqa: E402, F401 - a class of an undeclared module
from os import getenv  # noqa: E402 - a function of an undeclared module

EVALUATE = eval
MODULES = [sys]
MODULE_TABLE = {"nested": [(sys,)]}


class Registry:
    """A container that stays a Python object, like ``sys.modules`` behind a wrapper."""

    def __getitem__(self, name: str) -> object:
        return sys

    def __iter__(self):
        return iter([sys])

    def find(self) -> object:
        return sys


def module() -> object:
    return sys


def lookup() -> object:
    return getenv


def countdown():
    yield 1
