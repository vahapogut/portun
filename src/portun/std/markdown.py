"""Markdown text that a viewer can show without loading anything (ADR-0082).

An agent writes notes that a model made from web pages. Portun checks where the agent sends
data; it does not see what a Markdown viewer does with the file afterwards. A viewer that
loads remote images would send whatever an image address carries, without any request by
the agent. :func:`defuse` takes that away from the text.
"""

from __future__ import annotations

import re

__all__ = ["defuse"]


def defuse(text: str, listed: list[str]) -> str:
    """``text`` with no HTML, no images, no link definitions, and no Markdown link except
    to an address in ``listed``.

    - ``<`` becomes ``&lt;``, so no tag is left;
    - ``![`` becomes ``[``, so an image is the text of a link;
    - ``]:`` becomes ``] :``, so no line defines a link for ``[text][name]``;
    - ``](`` becomes ``] (`` unless what follows is exactly an address of ``listed`` and a
      closing bracket.

    The words and the addresses stay, as text: a viewer that turns a bare address into a
    link still shows it as clickable, and a person can follow it. Extensions of a viewer,
    such as diagram blocks or math, are not covered.

    Security: this function lowers no label. Its declaration adds nothing to the labels of
    its arguments, so the result is as untrusted and as private as ``text`` and ``listed``
    are (invariant I5: only declassifiers lower a label, and this is not one).
    """
    if not isinstance(text, str):
        raise TypeError(f"the text to defuse must be a str, not {type(text).__name__}")
    if not isinstance(listed, list):
        raise TypeError(f"the listed addresses must be a list of str, not {type(listed).__name__}")
    if not all(isinstance(url, str) for url in listed):
        raise TypeError("the listed addresses must be a list of str")
    text = text.replace("<", "&lt;").replace("![", "[").replace("]:", "] :")
    known = "|".join(re.escape(url) for url in listed)
    if not known:
        return text.replace("](", "] (")
    return re.sub(rf"\]\((?!(?:{known})\))", "] (", text)
