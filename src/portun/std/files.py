"""Local files for ``defs/files.portun`` (SPEC §8.4).

``read_text`` is a ``@source(private)``: what a file holds is private. ``write_text`` is a
``@sink(local)``. Both take a ``trusted[str]`` path, so untrusted data can never choose which
file is read or written; the text itself may be anything.
"""

from __future__ import annotations

from pathlib import Path


def read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def write_text(path: str, text: str) -> None:
    Path(path).write_text(text, encoding="utf-8", newline="\n")
