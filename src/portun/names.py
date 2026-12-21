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
        "extract": (
            ("data", False),
            ("record_type", False),
            ("instructions", True),
            ("model", True),
        ),
        "script": (("answers", False),),
    },
    "human": {
        "approve": (("value", False), ("reason", False), ("remember", True), ("publish", True)),
        "choose": (("options", False), ("reason", False), ("other", True)),
        "confirm": (("question", False), ("show", True)),
        "script": (("answers", False),),
    },
    "allowlist": {
        "match": (("value", False), ("options", False), ("ignore_case", True)),
        "filter": (("values", False), ("options", False), ("limit", False)),
        "named": (("name", False),),
    },
    "extern": {
        "script": (("function", False), ("answers", True)),
    },
    "vars": {
        "get": (("name", False),),
        "project_dir": (),
    },
}
"""The built-in namespaces of SPEC §4.2 and §7.1 with their functions (no import needed).

They hold the declassifiers (``human``, ``allowlist``), the LLM calls and what a test puts
in the place of the outside world (``extern.script``), so their names can never be rebound
or used as values (``E205``, ``E209``): every call to them is visible to the checker by
name. ``extern`` also starts a declaration block; the parser tells the two apart by what
follows the word.

``allowlist.named`` reads a list file that ``[allowlists]`` names (ADR-0090): a trusted
source, not a declassifier. ``human.approve(..., remember=...)`` names the list that an
"always" answer adds the value to.

``vars`` reads what the developer wrote under ``[vars]`` in ``portun.toml`` (ADR-0083).
It has no function that writes, so the values are read-only by construction.
"""

TEST_FUNCTIONS: Final = frozenset({"llm.script", "human.script", "extern.script"})
"""Namespace functions that replace the model, the person or an extern function with fixed
answers. They may only be called inside a ``test`` block, with literal answers (``E214``,
``E208``, ADR-0058, ADR-0080)."""

TYPE_NAMES: Final = frozenset(
    {"str", "int", "float", "bool", "None", "list", "dict", "tuple", "any"}
)
"""Built-in type names for annotations. Records add their own names."""

QUALIFIERS: Final = frozenset({"trusted", "dest", "private"})
"""Type qualifiers with a security meaning (SPEC §4.2)."""
