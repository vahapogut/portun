"""Names with a fixed meaning in Portun, shared by the resolver, checker and runtime."""

from __future__ import annotations

from typing import Final

BUILTIN_FUNCTIONS: Final = frozenset(
    {
        "print",
        "len",
        "range",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "min",
        "max",
        "sum",
        "sorted",
        "enumerate",
        "zip",
        "abs",
        "round",
    }
)
"""Built-in functions of the §4.1 core (no import needed)."""

MUTATING_METHODS: Final = frozenset(
    {"append", "extend", "insert", "remove", "pop", "sort", "reverse", "clear", "update"}
)
"""Methods that modify their receiver in place.

Value semantics (ADR-0015) only allow them on a *place* rooted at a variable of the current
scope, so every change to a collection is visible to the checker at that variable.
"""
