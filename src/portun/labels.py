"""The label lattice (SPEC §5).

A label has five parts:

* **integrity**: ``trusted`` ⊑ ``untrusted`` (who could have influenced the value);
* **confidentiality**: ``public`` ⊑ ``private`` (who may see the value);
* **provenance**: the set of sources the value came from. Provenance explains decisions in
  diagnostics and audit logs; it never changes a decision.

* **choice**: how the value depends on the choices that ``allowlist.match`` lets untrusted
  data make (ADR-0067, ADR-0079), ``none`` ⊑ ``picked`` ⊑ ``derived`` ⊑ ``several`` ⊑
  ``assembled``.
* **row_control**: untrusted mixed-row content also restricts permissive sinks
  when it drives control flow (ADR-0120).

``join`` (``|``) takes the higher integrity, the higher confidentiality, the higher choice
level and the union of the provenance. Literals are ``(trusted, public)``, the bottom of the
lattice. Labels only go up: the only way down is a declassifier (invariant I5), which builds a
new label explicitly.

The choice level (ADR-0067). An allow list lets untrusted data pick one of its options, and
the result is trusted: that is its purpose. A value put together from several picks is one of
many values that no list holds, so the level records what a value can be:

* ``none``: nothing was picked;
* ``picked``: one of the whole values of the program (an option, a constant), selected by
  picks;
* ``derived``: computed from one such value;
* ``several``: the list that ``allowlist.filter`` returns: each item is one pick, and the
  list as a whole is several (ADR-0079). One item taken out of it is ``derived``; anything
  else done with it is ``assembled``. A parameter that needs a trusted value refuses the
  list itself (``S016``);
* ``assembled``: may combine several picks. A parameter that needs a trusted value refuses it
  (``S016``).

Three operations move it, and the checker and the runtime use the same three (I8):

* ``join`` for alternatives and for the labels of decisions: the higher level;
* :func:`combine` for the operands of one operation: one operand that depends on a pick gives
  at least ``derived``, two give ``assembled``, and so does one that is ``several``;
* :meth:`Label.one` for the container an item is taken out of: a ``several`` list counts as
  one pick there, and only there;
* :meth:`Label.stored` for a value kept, returned or selected under a decision: when the
  decision depends on a pick, a constant becomes ``picked`` and a ``derived`` value becomes
  ``assembled``, because it now depends on the pick it came from and on the one that decided.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import IntEnum


class Integrity(IntEnum):
    TRUSTED = 0
    UNTRUSTED = 1


class Confidentiality(IntEnum):
    PUBLIC = 0
    PRIVATE = 1


class Choice(IntEnum):
    NONE = 0
    PICKED = 1
    DERIVED = 2
    SEVERAL = 3
    ASSEMBLED = 4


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
    choice: Choice = Choice.NONE
    row_control: bool = False

    def iteration_control(self, row: FieldLabels | None) -> Label:
        """ADR-0120: only the row content restriction is absent on plain iteration."""
        if row and self.row_control and not row.selector.row_control:
            return replace(self, row_control=False)
        return self

    @property
    def influenced(self) -> bool:
        """A pick of ``allowlist.match`` had a part in the value."""
        return self.choice is not Choice.NONE

    @property
    def assembled(self) -> bool:
        """More than one pick may be in the value: it was put together from picks, or it is
        the whole list of an ``allowlist.filter`` (``S016`` where a trusted value is
        needed)."""
        return self.choice >= Choice.SEVERAL

    def one(self) -> Label:
        """This label for the operation that takes **one item** out of the value: a loop
        variable, ``xs[0]``, the variable of a comprehension (ADR-0079).

        The list of ``allowlist.filter`` is ``several`` picks as a whole and one pick per
        item, so there it counts as one (``derived``, like a part of any picked value).
        Every other level is unchanged, and so is every other operation on the list:
        joining it, slicing it, sorting it or counting it is ``assembled``."""
        return self.with_choice(Choice.DERIVED) if self.choice is Choice.SEVERAL else self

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
            and other.choice <= self.choice
            and other.row_control <= self.row_control
            and other.provenance <= self.provenance
        ):
            return self  # nothing new: the runtime joins labels on every operation
        if (
            self.integrity <= other.integrity
            and self.confidentiality <= other.confidentiality
            and self.choice <= other.choice
            and self.row_control <= other.row_control
            and self.provenance <= other.provenance
        ):
            return other
        return Label(
            max(self.integrity, other.integrity),
            max(self.confidentiality, other.confidentiality),
            self.provenance | other.provenance,
            max(self.choice, other.choice),
            self.row_control or other.row_control,
        )

    __or__ = join

    def flows_to(self, other: Label) -> bool:
        """``self ⊑ other``, ignoring provenance."""
        return (
            self.integrity <= other.integrity
            and self.confidentiality <= other.confidentiality
            and self.choice <= other.choice
            and self.row_control <= other.row_control
        )

    def without_provenance(self) -> Label:
        return Label(
            self.integrity, self.confidentiality, choice=self.choice, row_control=self.row_control
        )

    def with_choice(self, choice: Choice) -> Label:
        if choice is self.choice:
            return self
        return Label(
            self.integrity, self.confidentiality, self.provenance, choice, self.row_control
        )

    def without_choice(self) -> Label:
        """For labels that only decide whether a sink may run (the abort label)."""
        return self.with_choice(Choice.NONE)

    def stored(self, pc: Label) -> Label:
        """This value kept, returned or selected under the decision ``pc`` (ADR-0067).

        Integrity, confidentiality and provenance join as always. When ``pc`` depends on a
        pick, the value now depends on it too: a value without picks becomes ``picked`` (one
        of the alternatives written in the program), a ``picked`` value stays one, and a
        ``derived`` value becomes ``assembled``: the pick it was computed from and the pick
        that decided may be two."""
        joined = self.without_choice() | pc.without_choice()
        choice = self.choice
        if pc.choice is not Choice.NONE:
            choice = Choice.PICKED if choice <= Choice.PICKED else Choice.ASSEMBLED
        return joined.with_choice(choice)

    def revealed(self, pc: Label) -> Label:
        """This value, unchanged, where reading it shows how the decision ``pc`` went: a
        variable that another path would have written. It was not computed under ``pc``, so
        it keeps its level, and is at least ``picked`` when ``pc`` depends on a pick."""
        joined = self.without_choice() | pc.without_choice()
        choice = self.choice
        if pc.choice is not Choice.NONE:
            choice = max(choice, Choice.PICKED)
        return joined.with_choice(choice)

    def pooled(self) -> Label:
        """As part of a label shared by many values (Python objects, ADR-0050): everything a
        pick touched may meet there, so any dependence on picks counts as ``assembled``."""
        return self.with_choice(Choice.ASSEMBLED) if self.influenced else self

    def endorsed(self) -> Label:
        """A person vouches for the value without publishing it (ADR-0108)."""
        return Label(confidentiality=self.confidentiality)

    def describe(self) -> str:
        """``"untrusted, private"``: the label as shown in diagnostics."""
        return f"{self.integrity.name.lower()}, {self.confidentiality.name.lower()}"


BOTTOM = Label()
"""``(trusted, public)``: literals and values built only from literals."""

TOP = Label(Integrity.UNTRUSTED, Confidentiality.PRIVATE, choice=Choice.ASSEMBLED, row_control=True)
"""``(untrusted, private)``: the safe fallback when an analysis cannot be precise."""

UNTRUSTED = Label(Integrity.UNTRUSTED)
PRIVATE = Label(confidentiality=Confidentiality.PRIVATE)


def join_all(labels: Iterable[Label]) -> Label:
    result = BOTTOM
    for label in labels:
        result = result | label
    return result


def combine(labels: Iterable[Label]) -> Label:
    """The label of one operation on operands with these labels (ADR-0067).

    Integrity, confidentiality and provenance join. The result of an operation is no longer
    one of the whole values: with one operand that depends on a pick it is at least
    ``derived``, and with two it is ``assembled``, whatever the operands were. An operand
    that is ``several`` picks already (ADR-0079) gives ``assembled`` on its own."""
    result = BOTTOM
    influenced = 0
    highest = Choice.NONE
    for label in labels:
        result = result | label.without_choice()
        if label.choice is not Choice.NONE:
            influenced += 1
            highest = max(highest, label.choice)
    if influenced == 0:
        return result
    several = influenced > 1 or highest >= Choice.SEVERAL
    choice = Choice.ASSEMBLED if several else max(highest, Choice.DERIVED)
    return result.with_choice(choice)


@dataclass(frozen=True, slots=True)
class FieldLabels:
    """Immutable direct fields. The selector also constrains later replacements.

    Whole-value operations retain the aggregate label. Only projection consults
    this detail, never a raw Python or MCP value (ADR-0114/0115).
    """

    record: str
    entries: tuple[tuple[str, Label], ...]
    private: frozenset[str]
    selector: Label = BOTTOM
    split_integrity: bool = False
    template: bool = False
    row: bool = False

    def iteration_row(self) -> FieldLabels | None:
        """Only a direct list template can supply a row (ADR-0118)."""
        return replace(self, template=False, row=True) if self.template else None

    def project(self, name: str, whole: Label) -> Label:
        if self.template:
            return combine([whole])
        for key, label in self.entries:
            if key == name:
                # Even when a projection is precise, it cannot separate assembled picks.
                held = label | self.selector
                if not self.split_integrity and whole.untrusted:
                    held = held | Label(Integrity.UNTRUSTED, provenance=whole.provenance)
                return combine([held.with_choice(max(held.choice, whole.choice))])
        return combine([whole])

    def select(self, pc: Label, names: frozenset[str] | None = None) -> FieldLabels:
        if pc is BOTTOM:
            return self
        if names is None:
            return replace(self, selector=self.selector | pc)
        return replace(
            self, entries=tuple((k, v | pc if k in names else v) for k, v in self.entries)
        )

    def replace(self, name: str, label: Label) -> FieldLabels:
        if name in self.private:
            label = label | Label(confidentiality=Confidentiality.PRIVATE)
        return replace(self, entries=tuple((k, label if k == name else v) for k, v in self.entries))

    def joined(self, other: FieldLabels | None) -> FieldLabels | None:
        if (
            other is None
            or other.record != self.record
            or self.template != other.template
            or self.row != other.row
        ):
            return None
        entries = tuple(
            (k, x | y) for (k, x), (_, y) in zip(self.entries, other.entries, strict=True)
        )
        return replace(self, entries=entries, selector=self.selector | other.selector)

    def approved(self, publish: bool) -> FieldLabels:
        return replace(
            self,
            entries=tuple((k, BOTTOM if publish else v.endorsed()) for k, v in self.entries),
            selector=BOTTOM if publish else self.selector.endorsed(),
        )
