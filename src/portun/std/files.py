"""Local files for ``defs/files.portun`` (SPEC §8.4, ADR-0071).

``read_text`` is a ``@source(untrusted, private)``: what a file holds is private, and it is
whatever was last written there, by this run, by an earlier run of the agent, by a download or
by another person. A label is a claim about everything that can ever be behind the function,
so the result cannot be trusted. ``read_trusted_text`` is the same function under a name that
makes the opposite claim, ``@source(trusted, private)``, for a file that only the developer
writes; the declaration that uses it is where that claim is made and reviewed. ``write_text`` is a
``@sink(local)``. All three take a ``trusted[str]`` path, so untrusted data can never choose
which file is read or written; the text itself may be anything.

Nothing here can tell the two kinds of file apart: the difference is only in the declaration.
"""

from __future__ import annotations

from pathlib import Path


def read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def read_trusted_text(path: str) -> str:
    """Read a file that only the developer writes (see the module docstring)."""
    return read_text(path)


def write_text(path: str, text: str) -> None:
    Path(path).write_text(text, encoding="utf-8", newline="\n")
