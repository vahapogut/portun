"""Shared names for the Python bridge tests (the module isolation fixture is global)."""

from __future__ import annotations

from pathlib import Path

PYLIB = Path(__file__).parent / "pylib"
"""Pure Python modules written for the tests (also used by the security suites)."""
