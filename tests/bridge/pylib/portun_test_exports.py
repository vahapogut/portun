"""A module that exports a function it did not define (ADR-0066)."""

from os import fsencode, getenv

__all__ = ["getenv"]

IMPORTED_ONLY = fsencode
