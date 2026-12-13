"""Files that ship with Portun: the error pages and the starter definitions.

An installed package has them inside it (``portun/docs/errors``, ``portun/defs``; see the
wheel's ``force-include`` in ``pyproject.toml``). A source checkout has them at the top of the
repository (``docs/errors``, ``defs``).
"""

from __future__ import annotations

from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

_CHECKOUT = Path(__file__).resolve().parents[2]


def shipped(relative: str) -> Traversable | None:
    """The shipped file or folder at ``relative`` (``/``-separated), or ``None``."""
    packaged = files("portun").joinpath(*relative.split("/"))
    if packaged.is_file() or packaged.is_dir():
        return packaged
    checkout = _CHECKOUT.joinpath(*relative.split("/"))
    if checkout.exists():
        return checkout
    return None
