"""Portun: a Python-like programming language for AI agents that calls Python libraries.

Every Portun value carries a label that records where it came from (trusted/untrusted,
public/private). A static checker rejects programs in which untrusted data could control a
sensitive action, and the runtime enforces the same rules again.
"""

from __future__ import annotations

from typing import Final

LANGUAGE_NAME: Final = "Portun"
"""The language's display name. This is the only place the name is defined (SPEC header)."""

FILE_EXTENSION: Final = f".{LANGUAGE_NAME.lower()}"
"""Extension of Portun source files, derived from :data:`LANGUAGE_NAME`."""

# Single source of truth for the version; hatchling reads it at build time.
__version__ = "0.13.0"

__all__ = ["FILE_EXTENSION", "LANGUAGE_NAME", "__version__"]
