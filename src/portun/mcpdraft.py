"""``portun mcp inspect``: an ``extern mcp`` block drafted from a server's tools (ADR-0085).

The draft is meant to be edited, not used. Every result is ``@source(untrusted, private)``
and no tool has an effect, so the draft fails ``E218`` until a person decides, tool by tool,
whether it only reads or is a sink. A server's descriptions, titles and hints are left out:
a description can address whoever reads the draft, a person or a coding agent, and a hint
such as ``readOnlyHint`` would be a server deciding which checks its own tools get. A tool
whose name or parameter types cannot be written is counted, without its name.

One union is written: a parameter that takes a string or a list of strings is drafted as
``str``, with a comment. Portun then always sends one string, which the schema accepts, and
the comparison (S020) accepts a ``str`` for it. Every other union is left out, as before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from portun import LANGUAGE_NAME
from portun.lexer import KEYWORDS
from portun.names import BUILTIN_FUNCTIONS, NAMESPACE_FUNCTIONS, QUALIFIERS, TYPE_NAMES
from portun.runtime.mcp import Tool

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SIMPLE = {"string": "str", "integer": "int", "number": "float", "boolean": "bool"}
_TAKEN = (
    frozenset(KEYWORDS)
    | BUILTIN_FUNCTIONS
    | TYPE_NAMES
    | QUALIFIERS
    | frozenset(NAMESPACE_FUNCTIONS)
)
"""Names a declared function or parameter cannot have."""


def _usable(name: object) -> bool:
    return isinstance(name, str) and bool(_NAME.fullmatch(name)) and name not in _TAKEN


def _type(schema: object) -> str | None:
    """The Portun type of a parameter schema, or None when it cannot be written."""
    if not isinstance(schema, Mapping):
        return None
    kind = schema.get("type")
    if isinstance(kind, str) and kind in _SIMPLE:
        return _SIMPLE[kind]
    if kind == "array":
        items = _type(schema.get("items"))
        return None if items is None or items.startswith("list") else f"list[{items}]"
    return None


def _text_or_texts(schema: object) -> bool:
    """True for exactly "a string or a list of strings": ``anyOf`` or ``oneOf`` (not both,
    and no ``type`` beside it) holding one schema of each, in either order."""
    if not isinstance(schema, Mapping) or "type" in schema:
        return False
    unions = [schema[key] for key in ("anyOf", "oneOf") if key in schema]
    if len(unions) != 1 or not isinstance(unions[0], list) or len(unions[0]) != 2:
        return False
    return sorted(str(_type(branch)) for branch in unions[0]) == ["list[str]", "str"]


def _function_name(tool: str, used: set[str]) -> str | None:
    if _usable(tool) and tool not in used:
        return tool
    name = re.sub(r"[^A-Za-z0-9_]", "_", tool)
    if name[:1].isdigit():
        name = f"tool_{name}"
    if name in _TAKEN:
        name = f"{name}_tool"
    return name if _usable(name) and name not in used else None


def _declaration(tool: Tool, used: set[str]) -> list[str] | None:
    """The lines of one tool, or None when it cannot be declared."""
    name = _function_name(tool.name, used)
    properties: Any = tool.input_schema.get("properties") or {}
    required: Any = tool.input_schema.get("required") or []
    if name is None or not isinstance(properties, Mapping) or not isinstance(required, list):
        return None
    params: list[str] = []
    optional: list[str] = []
    narrowed: list[str] = []
    for prop, schema in properties.items():
        if prop not in required:
            if _usable(prop):
                optional.append(prop)
            continue
        written = _type(schema)
        if written is None and _text_or_texts(schema):
            written = "str"
            narrowed.append(prop)
        if not _usable(prop) or written is None:
            return None
        params.append(f"{prop}: {written}")
    if any(not isinstance(prop, str) or prop not in properties for prop in required):
        return None
    used.add(name)
    lines = []
    if optional:
        lines.append(f"    # optional parameters left out: {', '.join(optional)}")
    if narrowed:
        lines.append(f"    # the server also accepts a list of strings here: {', '.join(narrowed)}")
    if name != tool.name:
        lines.append(f'    @tool("{tool.name}")')
    lines.append("    @source(untrusted, private)")
    lines.append(f"    def {name}({', '.join(params)}) -> str")
    return lines


def draft(
    server: str,
    tools: Mapping[str, Tool],
    *,
    unusable: int = 0,
    duplicates: int = 0,
    headers: int = 0,
    reached: tuple[str, str] | None = None,
) -> str:
    """The draft for ``server``: a header that says what is left to decide, then the block.

    ``unusable`` entries of the server's list could not be read as a tool at all (an invalid
    name, no input schema), and ``duplicates`` names were listed more than once; ``tools``
    holds neither, and the header counts them with the tools it cannot write.

    For a server at a url (ADR-0087), ``reached`` is its origin and protocol version: the
    draft says where every argument goes. ``headers`` tools asked for a parameter in an HTTP
    header; they are left out and counted."""
    command = f"{LANGUAGE_NAME.lower()} mcp inspect {server}"
    check = f"{LANGUAGE_NAME.lower()} check"
    header = [
        f"# A draft from `{command}`. Before it is used, decide what each tool does:",
        "# `@read_only` above a tool that only reads, `@sink(<kind>)` above one that changes "
        "something",
        f"# or sends its arguments on. Until then `{check}` reports E218 for each tool.",
        "# Every result is untrusted and private here; mark one public only if anyone may read it.",
    ]
    if reached is not None:
        origin, protocol = reached
        header.append(
            f"# Reached over HTTP at {origin} (MCP {protocol}): every argument of a call is "
            "sent there."
        )
    used: set[str] = set()
    blocks: list[list[str]] = []
    skipped = unusable
    for tool in tools.values():
        lines = _declaration(tool, used)
        if lines is None:
            skipped += 1
        else:
            blocks.append(lines)
    if skipped == 1:
        header.append(
            "# 1 tool was left out: its name or the type of a parameter cannot be declared."
        )
    elif skipped:
        header.append(
            f"# {skipped} tools were left out: their names or the types of their parameters "
            "cannot be declared."
        )
    if duplicates == 1:
        header.append(
            "# 1 tool name was listed more than once and left out: which of them the server "
            "would run cannot be known."
        )
    elif duplicates:
        header.append(
            f"# {duplicates} tool names were listed more than once and left out: which of them "
            "the server would run cannot be known."
        )
    if headers == 1:
        header.append(
            "# 1 tool was left out: it asks for a parameter in an HTTP header (x-mcp-header), "
            "which this version does not send."
        )
    elif headers:
        header.append(
            f"# {headers} tools were left out: they ask for parameters in HTTP headers "
            "(x-mcp-header), which this version does not send."
        )
    if not blocks:
        return "\n".join([*header, "# The server lists no tool that can be declared."]) + "\n"
    body = "\n\n".join("\n".join(lines) for lines in blocks)
    return "\n".join([*header, f'extern mcp "{server}":', body]) + "\n"
