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
_PACKAGE = __name__.partition(".")[0]
_OWN = (_PACKAGE, f"{_PACKAGE}_demo")


def own_module(name: str) -> bool:
    """Whether ``name`` is a Python module of Portun itself: the package, the demo package
    or anything below them. Such a module is only reached through a shipped definition
    (``S017``, ADR-0073): it is never a pure module, and never an extern module that the
    program describes on its own."""
    return any(name == own or name.startswith(own + ".") for own in _OWN)


def shipped(relative: str) -> Traversable | None:
    """The shipped file or folder at ``relative`` (``/``-separated), or ``None``."""
    packaged = files("portun").joinpath(*relative.split("/"))
    if packaged.is_file() or packaged.is_dir():
        return packaged
    checkout = _CHECKOUT.joinpath(*relative.split("/"))
    if checkout.exists():
        return checkout
    return None
