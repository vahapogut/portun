"""``portun explain <CODE>``: the page ``docs/errors/<CODE>.md`` (SPEC §9, Phase 6).

Every diagnostic code has a page with an explanation, a bad example, a fixed example and the
reasoning.
"""

from __future__ import annotations

import re

from portun.diagnostics import ERROR_CODES
from portun.loading import SHIPPED, SHIPPED_HELP, Refused, shipped_text
from portun.shipped import shipped

_DEFINITION = re.compile(rf"({'|'.join(SHIPPED)})\.(\w+)")


class UnknownCode(ValueError):
    pass


class UnknownDefinition(ValueError):
    """``std.<name>`` or ``demo.<name>`` that does not ship with Portun."""


def definition(name: str) -> str | None:
    """The definition file that ``use <name>`` loads, with a line that says so, or ``None``
    if ``name`` is not of that form. ``portun init`` copies no definitions (ADR-0077): this
    is where a person reads what a shipped function returns and what it may be given."""
    match = _DEFINITION.fullmatch(name.strip())
    if match is None:
        return None
    namespace, short = match.groups()
    try:
        text = shipped_text(namespace, short)
    except Refused as exc:
        raise UnknownDefinition("\n".join([str(exc), *SHIPPED_HELP])) from None
    return f"# use {namespace}.{short}\n#\n{text}"


def explanation(code: str) -> str | None:
    """The page for ``code`` (any case), or ``None`` if it is not installed.

    Raises :class:`UnknownCode` for a code that does not exist."""
    found = definition(code)
    if found is not None:
        return found
    code = code.strip().upper()
    if code not in ERROR_CODES:
        raise UnknownCode(code)
    page = shipped(f"docs/errors/{code}.md")
    if page is None or not page.is_file():
        return None
    return page.read_text(encoding="utf-8")
