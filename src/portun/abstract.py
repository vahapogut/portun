"""Abstract values for the static label checker.

An :class:`AValue` describes every value an expression can have at run time:

* an aggregate label and optional direct-field labels (ADR-0115);
* its :class:`Shape`, a small static summary of what the value can be. The checker needs it
  to know which functions a call can reach (functions are values in Portun), which record
  types a field access can see (``private[...]`` fields) and what a loop iterates over;
* three *flows*: the def-use chains that explain why the value is untrusted, why it is
  private and which ``allowlist.match`` it depends on. Flows only feed diagnostics (SPEC §9);
  they never change a decision, so they are excluded from equality and hashing and the
  analysis converges on aggregate labels, field labels and shapes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from portun import ast as A
from portun.labels import BOTTOM, FieldLabels, Label, combine

MAX_SHAPE_DEPTH = 4
MAX_FLOW_STEPS = 12


@dataclass(frozen=True, slots=True)
class Step:
    """One step of a flow chain, such as ``read_inbox() [untrusted] (line 22)``."""

    expr: str
    line: int
    label: str
    kind: str
    """``source``, ``var``, ``call``, ``cond`` or ``final``."""


Flow = tuple[Step, ...]


def extend(flow: Flow, step: Step) -> Flow:
    if not flow:
        return flow
    flow = (*flow, step)
    if len(flow) > MAX_FLOW_STEPS:
        flow = (flow[0], *flow[-(MAX_FLOW_STEPS - 1) :])
    return flow


@dataclass(frozen=True, slots=True)
class Target:
    """A function value: a ``def`` closed over a scope instance, or a built-in function."""

    defn: A.FunctionDef | None = None
    scope: int = 0
    defaults: tuple[AValue, ...] = ()
    builtin: str | None = None

    @property
    def name(self) -> str:
        if self.builtin is not None:
            return self.builtin
        return self.defn.name if self.defn is not None else "?"


@dataclass(frozen=True, slots=True)
class Shape:
    funcs: frozenset[Target] = frozenset()
    records: frozenset[str] = frozenset()
    kinds: frozenset[str] = frozenset()
    """Static kinds the value may have: ``str``, ``int``, ``list``, ``record``, ``func``..."""
    items: Shape | None = None
    """Shape of the elements (lists, tuples), keys and values (dicts) or fields (records)."""
    deep: bool = False
    """Nesting was cut at :data:`MAX_SHAPE_DEPTH`: the elements have this same shape."""
    top: bool = False
    """Unknown value (parameters of functions that are never called)."""

    def element(self) -> Shape:
        if self.deep:
            return self
        if self.top:
            return TOP_SHAPE
        if "str" in self.kinds and self.items is None:
            return STR
        return self.items if self.items is not None else EMPTY

    def join(self, other: Shape) -> Shape:
        if other is self or other == EMPTY:
            return self
        if self == EMPTY:
            return other
        if self.deep or other.deep:
            return _flatten(self, other)
        items = self.items
        if other.items is not None:
            items = other.items if items is None else items.join(other.items)
        return _cap(
            Shape(
                self.funcs | other.funcs,
                self.records | other.records,
                self.kinds | other.kinds,
                items,
                False,
                self.top or other.top,
            )
        )


def _flatten(*shapes: Shape) -> Shape:
    funcs: set[Target] = set()
    records: set[str] = set()
    kinds: set[str] = set()
    top = False
    stack = list(shapes)
    while stack:
        shape = stack.pop()
        funcs |= shape.funcs
        records |= shape.records
        kinds |= shape.kinds
        top = top or shape.top
        if shape.items is not None and not shape.deep:
            stack.append(shape.items)
    return Shape(frozenset(funcs), frozenset(records), frozenset(kinds), None, True, top)


def _depth(shape: Shape) -> int:
    depth = 0
    while shape.items is not None and not shape.deep:
        depth += 1
        shape = shape.items
    return depth


def _cap(shape: Shape) -> Shape:
    """Keep shapes finite so that fixed points terminate (``x = [x]`` in a loop)."""
    return _flatten(shape) if _depth(shape) > MAX_SHAPE_DEPTH else shape


def container(kind: str, items: Shape | None) -> Shape:
    return _cap(Shape(kinds=frozenset({kind}), items=items))


EMPTY = Shape()
TOP_SHAPE = Shape(top=True)
STR = Shape(kinds=frozenset({"str"}))
INT = Shape(kinds=frozenset({"int"}))
FLOAT = Shape(kinds=frozenset({"float"}))
BOOL = Shape(kinds=frozenset({"bool"}))
NONE = Shape(kinds=frozenset({"none"}))
NUMBER = Shape(kinds=frozenset({"int", "float"}))


def kind_shape(*kinds: str) -> Shape:
    return Shape(kinds=frozenset(kinds))


@dataclass(frozen=True, slots=True)
class AValue:
    label: Label = BOTTOM
    shape: Shape = EMPTY
    integrity_flow: Flow = field(default=(), compare=False, hash=False)
    privacy_flow: Flow = field(default=(), compare=False, hash=False)
    choice_flow: Flow = field(default=(), compare=False, hash=False)
    """From an ``allowlist.match`` to this value, for ``S016`` (ADR-0067)."""

    fields: FieldLabels | None = None

    def with_fields(self, fields: FieldLabels | None) -> AValue:
        return self._with(self, self.label, self.shape, fields)

    def _with(
        self, other: AValue, label: Label, shape: Shape, fields: FieldLabels | None = None
    ) -> AValue:
        """``label`` and ``shape`` with the flows of ``self``, or of ``other`` for the parts of
        the label that ``self`` does not explain."""
        return AValue(
            label,
            shape,
            self.integrity_flow if self.label.untrusted else other.integrity_flow,
            self.privacy_flow if self.label.private else other.privacy_flow,
            self.choice_flow if self.label.influenced else other.choice_flow,
            fields,
        )

    def join(self, other: AValue) -> AValue:
        if other is self:
            return self
        if self is BOTTOM_VALUE:
            return other
        if other is BOTTOM_VALUE:
            return self
        fields = self.fields.joined(other.fields) if self.fields else None
        return self._with(other, self.label | other.label, self.shape.join(other.shape), fields)

    __or__ = join

    def taint(self, other: AValue) -> AValue:
        """Join only the label (and flows) of ``other``, keeping this shape."""
        return self._with(
            other,
            self.label | other.label,
            self.shape,
            self.fields.select(other.label) if self.fields else None,
        )

    def with_shape(self, shape: Shape) -> AValue:
        return self._with(self, self.label, shape)

    def with_label(self, label: Label) -> AValue:
        return AValue(label, self.shape, self.integrity_flow, self.privacy_flow, self.choice_flow)

    def stored(self, pc: AValue, names: frozenset[str] | None = None) -> AValue:
        """:meth:`taint` for a value kept, returned or selected under ``pc``
        (:meth:`Label.stored`)."""
        return self._with(
            pc,
            self.label.stored(pc.label),
            self.shape,
            self.fields.select(pc.label, names) if self.fields else None,
        )

    def revealed(self, pc: AValue, names: frozenset[str] | None = None) -> AValue:
        """:meth:`taint` for a variable that shows how ``pc`` went (:meth:`Label.revealed`)."""
        return self._with(
            pc,
            self.label.revealed(pc.label),
            self.shape,
            self.fields.select(pc.label, names) if self.fields else None,
        )

    def operated(self, *others: AValue) -> AValue:
        """This value as the result of one operation on itself and ``others``, keeping this
        shape (:func:`portun.labels.combine`)."""
        result = self
        for other in others:
            result = result.taint(other)
        return result.with_label(combine([self.label, *(o.label for o in others)]))

    def pooled(self) -> AValue:
        return self.with_label(self.label.pooled())

    def without_choice(self) -> AValue:
        return AValue(
            self.label.without_choice(), self.shape, self.integrity_flow, self.privacy_flow
        )

    def step(self, expr: str, line: int, kind: str) -> AValue:
        """Record that the value passed through ``expr`` (a variable, call or condition)."""
        step = Step(expr, line, self.label.describe(), kind)
        return AValue(
            self.label,
            self.shape,
            extend(self.integrity_flow, step),
            extend(self.privacy_flow, step),
            extend(self.choice_flow, step),
            self.fields,
        )

    def element(self) -> AValue:
        return self.with_shape(self.shape.element())

    def one(self) -> AValue:
        """This value as the container one item is taken out of (:meth:`Label.one`)."""
        return self.with_label(self.label.one())


BOTTOM_VALUE = AValue()


def join_values(values: Iterable[AValue]) -> AValue:
    result = BOTTOM_VALUE
    for value in values:
        result = result | value
    return result


def labels_only(values: Iterable[AValue]) -> AValue:
    """The join of the labels and flows of ``values`` with an empty shape."""
    result = BOTTOM_VALUE
    for value in values:
        result = result.taint(value)
    return result


def combined(values: Iterable[AValue]) -> AValue:
    """The label and flows of one operation on ``values`` (:func:`portun.labels.combine`),
    with an empty shape."""
    values = list(values)
    return labels_only(values).with_label(combine(value.label for value in values))
