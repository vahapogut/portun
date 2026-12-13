"""The label lattice (SPEC §5).

A label has three parts:

* **integrity**: ``trusted`` ⊑ ``untrusted`` (who could have influenced the value);
* **confidentiality**: ``public`` ⊑ ``private`` (who may see the value);
* **provenance**: the set of sources the value came from. Provenance explains decisions in
  diagnostics and audit logs; it never changes a decision.

``join`` (``|``) takes the higher integrity, the higher confidentiality and the union of the
provenance. Literals are ``(trusted, public)``, the bottom of the lattice. Labels only go up:
the only way down is a declassifier (invariant I5), which builds a new label explicitly.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import IntEnum


class Integrity(IntEnum):
    TRUSTED = 0
    UNTRUSTED = 1


class Confidentiality(IntEnum):
    PUBLIC = 0
    PRIVATE = 1


@dataclass(frozen=True, slots=True, order=True)
class SourceRef:
    """Where labeled data entered the program, for example ``read_inbox()`` on line 22."""

    name: str
    file: str
    line: int


@dataclass(frozen=True, slots=True)
class Label:
    integrity: Integrity = Integrity.TRUSTED
    confidentiality: Confidentiality = Confidentiality.PUBLIC
    provenance: frozenset[SourceRef] = field(default=frozenset())

    @property
    def untrusted(self) -> bool:
        return self.integrity is Integrity.UNTRUSTED

    @property
    def private(self) -> bool:
        return self.confidentiality is Confidentiality.PRIVATE

    def join(self, other: Label) -> Label:
        if other is self or (
            other.integrity <= self.integrity
            and other.confidentiality <= self.confidentiality
            and other.provenance <= self.provenance
        ):
            return self  # nothing new: the runtime joins labels on every operation
        if (
            self.integrity <= other.integrity
            and self.confidentiality <= other.confidentiality
            and self.provenance <= other.provenance
        ):
            return other
        return Label(
            max(self.integrity, other.integrity),
            max(self.confidentiality, other.confidentiality),
            self.provenance | other.provenance,
        )

    __or__ = join

    def flows_to(self, other: Label) -> bool:
        """``self ⊑ other``, ignoring provenance."""
        return self.integrity <= other.integrity and self.confidentiality <= other.confidentiality

    def without_provenance(self) -> Label:
        return Label(self.integrity, self.confidentiality)

    def describe(self) -> str:
        """``"untrusted, private"``: the label as shown in diagnostics."""
        return f"{self.integrity.name.lower()}, {self.confidentiality.name.lower()}"


BOTTOM = Label()
"""``(trusted, public)``: literals and values built only from literals."""

TOP = Label(Integrity.UNTRUSTED, Confidentiality.PRIVATE)
"""``(untrusted, private)``: the safe fallback when an analysis cannot be precise."""

UNTRUSTED = Label(Integrity.UNTRUSTED)
PRIVATE = Label(confidentiality=Confidentiality.PRIVATE)


def join_all(labels: Iterable[Label]) -> Label:
    result = BOTTOM
    for label in labels:
        result = result | label
    return result
