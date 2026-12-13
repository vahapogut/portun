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

NamespaceParams = tuple[tuple[str, bool], ...]
"""Parameter names of a namespace function, each with whether it has a default."""

NAMESPACE_FUNCTIONS: Final[dict[str, dict[str, NamespaceParams]]] = {
    "llm": {
        "ask": (("prompt", False), ("model", True)),
        "extract": (("data", False), ("record_type", False), ("instructions", True)),
    },
    "human": {
        "approve": (("value", False), ("reason", False)),
        "confirm": (("question", False), ("show", True)),
    },
    "allowlist": {
        "match": (("value", False), ("options", False), ("ignore_case", True)),
    },
}
"""The built-in namespaces of SPEC §4.2 and §7.1 with their functions (no import needed).

They hold the declassifiers (``human``, ``allowlist``) and the LLM calls, so their names can
never be rebound or used as values (``E205``, ``E209``): every call to them is visible to the
checker by name.
"""

TYPE_NAMES: Final = frozenset(
    {"str", "int", "float", "bool", "None", "list", "dict", "tuple", "any"}
)
"""Built-in type names for annotations. Records add their own names."""

QUALIFIERS: Final = frozenset({"trusted", "dest", "private"})
"""Type qualifiers with a security meaning (SPEC §4.2)."""
