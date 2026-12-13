"""Exceptions that stop a Portun program.

Portun has no ``try``/``except``, so none of these can be caught by Portun code. Each carries
the :class:`~portun.diagnostics.Diagnostic` that explains what went wrong.
"""

from __future__ import annotations

from portun.diagnostics import Diagnostic


class PortunError(Exception):
    """Base class: an error with a diagnostic attached."""

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(f"{diagnostic.code}: {diagnostic.message}")
        self.diagnostic = diagnostic


class PortunSyntaxError(PortunError):
    """The source text is not a valid Portun program (``E1xx``)."""


class PortunRuntimeError(PortunError):
    """A runtime error that is not a security violation (``R3xx``)."""


class PortunSecurityError(PortunError):
    """A security rule was violated at runtime (invariant I7: fail closed)."""


class PortunLLMError(PortunRuntimeError):
    """An LLM call failed (``R319``), or the model's answer never matched the record after
    every retry (``R318``). Like every runtime error, it stops the program."""


class PortunApprovalDenied(PortunError):
    """A person (or the approval policy) said no (``R314``). Like a security error, it stops
    the program before the action happens; it is not a violation of a rule."""
