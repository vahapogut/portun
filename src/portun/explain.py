"""``portun explain <CODE>``: the page ``docs/errors/<CODE>.md`` (SPEC §9, Phase 6).

Every diagnostic code has a page with an explanation, a bad example, a fixed example and the
reasoning.
"""

from __future__ import annotations

from portun.diagnostics import ERROR_CODES
from portun.shipped import shipped


class UnknownCode(ValueError):
    pass


def explanation(code: str) -> str | None:
    """The page for ``code`` (any case), or ``None`` if it is not installed.

    Raises :class:`UnknownCode` for a code that does not exist."""
    code = code.strip().upper()
    if code not in ERROR_CODES:
        raise UnknownCode(code)
    page = shipped(f"docs/errors/{code}.md")
    if page is None or not page.is_file():
        return None
    return page.read_text(encoding="utf-8")
