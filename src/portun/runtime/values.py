"""Runtime values and the operations on them.

Portun values are plain Python values (``int``, ``float``, ``str``, ``bool``, ``None``,
``list``, ``dict``, ``tuple``, ``range``) plus :class:`Function`, :class:`Builtin`,
:class:`Record` and :class:`Handle` (a reference to an object of a pure Python module, §8.2).
The operations here are pure functions on those values. The interpreter pairs every value
with its security label in a :class:`Labeled`. Direct records may carry
immutable field labels alongside the aggregate. Containers hold raw values only.

Value semantics (ADR-0015): reading a value returns a reference, and every *store* copies with
:func:`copy_value`, so each mutable object is reachable from exactly one variable. Temporaries
may share structure with variables, but temporaries can never be modified (E203 / R312).
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from types import EllipsisType, NoneType
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol

from portun.labels import BOTTOM, FieldLabels, Label

if TYPE_CHECKING:
    from portun import ast as A
    from portun.interpreter import Frame

MAX_SEQUENCE_LENGTH: Final = 10_000_000
"""Largest list, tuple or str that `*` may build (larger results are R309, not a hang)."""

MAX_POWER_BITS: Final = 1 << 20
"""Largest integer result of `**`, in bits, before the interpreter refuses (R309)."""

_FORMAT_HELP: Final = 'use an f-string to format text: f"{value}"'


class Labeled(NamedTuple):
    """A runtime value with its label: what every expression evaluates to (Phase 3)."""

    value: Any
    label: Label
    fields: FieldLabels | None = None

    def stored(self, pc: Label, *, copy: bool = False) -> Labeled:
        return Labeled(
            copy_value(self.value) if copy else self.value,
            self.label.stored(pc),
            self.fields.select(pc) if self.fields else None,
        )


class Fault(Exception):
    """A runtime error without a source position.

    Operations raise it; the interpreter attaches the span of the expression or statement that
    was being evaluated and turns it into a :class:`~portun.errors.PortunRuntimeError`.
    """

    def __init__(self, code: str, message: str, help: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.help = help or []


class Caller(Protocol):
    """What built-in functions may ask of the interpreter."""

    def call(self, callee: Any, args: list[Any], kwargs: dict[str, Any]) -> Any: ...

    def write(self, text: str) -> None: ...


BuiltinFunction = Callable[[Caller, list[Any], dict[str, Any]], Any]


@dataclass(eq=False, slots=True)
class Function:
    """A function defined in Portun, with the frame it was defined in (its closure)."""

    definition: A.FunctionDef
    closure: Frame
    defaults: dict[str, Labeled] = field(default_factory=dict)
    """Default values, labeled when the function was defined (ADR-0040)."""

    @property
    def name(self) -> str:
        return self.definition.name


@dataclass(eq=False, frozen=True, slots=True)
class Builtin:
    """A built-in function implemented in Python."""

    name: str
    function: BuiltinFunction


@dataclass(eq=True, slots=True)
class Record:
    """A record value: its declared type name and its fields in declaration order.

    Records are mutable and follow value semantics like lists (ADR-0015): every store copies
    them with :func:`copy_value`. They compare by value and are not hashable.
    """

    type_name: str
    fields: dict[str, Any]

    __hash__ = None  # type: ignore[assignment]


class PythonBridge(Protocol):
    """What a :class:`Handle` needs: running Python code inside the pure-call window."""

    def apply(self, group: Group, fn: Callable[..., Any], args: list[Any]) -> Any:
        """``fn(*args)`` inside the window, with Portun arguments converted to Python and the
        result converted back (plain data is copied, everything else becomes a handle of
        ``group``)."""
        ...

    def iterate(self, handle: Handle) -> Iterator[Any]:
        """The items of a Python iterable, each fetched inside the window."""
        ...


@dataclass(eq=False, slots=True)
class Group:
    """An alias group of handles (SPEC §8.2).

    Handles that may reach the same Python objects share one group, and the group's label is
    the label of the objects' state: every operation on a handle joins its inputs (and the
    control pc) into it, because the operation might have changed the objects. Groups are
    merged like a union-find structure; only the root's label counts."""

    label: Label = BOTTOM
    parent: Group | None = None

    def find(self) -> Group:
        root = self
        while root.parent is not None:
            root = root.parent
        node = self
        while node.parent is not None and node.parent is not root:
            node.parent, node = root, node.parent
        return root

    def merge(self, other: Group) -> Group:
        a, b = self.find(), other.find()
        if a is b:
            return a
        b.parent = a
        a.label = a.label | b.label
        b.label = BOTTOM
        return a


class Handle:
    """A reference to an object of a pure Python module (SPEC §8.2).

    Handles have reference semantics: copying a value copies the reference, never the object.
    Python code only ever runs inside the pure-call window, through :attr:`bridge`. Python's
    own protocols are blocked on the wrapper, so no interpreter path can run the object's code
    by accident (outside the window, or without the operation being labeled)."""

    __slots__ = ("bridge", "group", "obj", "python_type")

    def __init__(self, obj: Any, group: Group, bridge: PythonBridge, python_type: str) -> None:
        self.obj = obj
        self.group = group
        self.bridge = bridge
        self.python_type = python_type

    def apply(self, fn: Callable[..., Any], *args: Any) -> Any:
        return self.bridge.apply(self.group.find(), fn, list(args))

    def __eq__(self, other: object) -> bool:
        raise Fault(
            "R303",
            "Python objects inside containers cannot be compared",
            help=["compare the Python objects directly"],
        )

    __hash__ = None  # type: ignore[assignment]

    def __bool__(self) -> bool:
        raise Fault("R303", "internal error: the truth of a Python object was tested directly")

    def __len__(self) -> int:
        raise Fault("R303", "internal error: the length of a Python object was taken directly")

    def __iter__(self) -> Iterator[Any]:
        raise Fault("R303", "internal error: a Python object was iterated directly")

    def __repr__(self) -> str:
        return f"<handle {self.python_type}>"


def find_handles(value: Any, found: list[Handle] | None = None) -> list[Handle]:
    """Every handle inside ``value`` (in lists, tuples, dicts and records)."""
    found = [] if found is None else found
    kind = type(value)
    if kind is Handle:
        found.append(value)
    elif kind in (list, tuple):
        for item in value:
            find_handles(item, found)
    elif kind is dict:
        for item in value.values():
            find_handles(item, found)
    elif kind is Record:
        for item in value.fields.values():
            find_handles(item, found)
    return found


def truth(value: Any) -> bool:
    """Python's truth value; for a handle it is computed inside the window."""
    if type(value) is Handle:
        result = value.apply(bool, value)
        if type(result) is not bool:  # pragma: no cover - bool() always gives a bool
            raise Fault("R303", "the truth value of a Python object is not a bool")
        return result
    return bool(value)


@dataclass(eq=False, frozen=True, slots=True)
class RecordType:
    """The constructor bound to a ``record`` declaration (never a first-class value: E209)."""

    name: str
    field_names: tuple[str, ...]


_TYPE_NAMES: Final[dict[type, str]] = {
    bool: "bool",
    int: "int",
    float: "float",
    str: "str",
    list: "list",
    dict: "dict",
    tuple: "tuple",
    range: "range",
    slice: "slice",
    NoneType: "None",
    EllipsisType: "ellipsis",
    Function: "function",
    Builtin: "function",
}


def type_name(value: Any) -> str:
    if type(value) is Record:
        return str(value.type_name)
    if type(value) is Handle:
        return value.python_type
    return _TYPE_NAMES.get(type(value), type(value).__name__)


def describe_types(types: tuple[type, ...]) -> str:
    return " or ".join(_TYPE_NAMES.get(t, t.__name__) for t in types)


def is_number(value: Any) -> bool:
    return isinstance(value, int | float)


def is_int(value: Any) -> bool:
    return isinstance(value, int)


# ---------------------------------------------------------------------- copying and keys


def copy_value(value: Any) -> Any:
    """Deep-copy the mutable parts of a value (the "copy" in copy-on-store)."""
    kind = type(value)
    if kind is list:
        return [copy_value(item) for item in value]
    if kind is dict:
        return {key: copy_value(item) for key, item in value.items()}
    if kind is tuple:
        return tuple(copy_value(item) for item in value)
    if kind is Record:
        return Record(
            value.type_name, {key: copy_value(item) for key, item in value.fields.items()}
        )
    return value


def _unhashable_part(value: Any) -> Any | None:
    if value is None or value is Ellipsis or isinstance(value, bool | int | float | str):
        return None
    if type(value) is tuple:
        for item in value:
            part = _unhashable_part(item)
            if part is not None:
                return part
        return None
    return value


def check_key(value: Any) -> None:
    """Dictionary keys must be immutable: None, bool, int, float, str or tuples of those."""
    part = _unhashable_part(value)
    if part is not None:
        raise Fault("R303", f"a {type_name(part)} cannot be used as a dictionary key")


# ---------------------------------------------------------------------- text


def to_repr(value: Any) -> str:
    """Python's ``repr`` for Portun values (used inside containers and with ``!r``)."""
    kind = type(value)
    if kind is int:
        try:
            return repr(value)
        except ValueError:
            raise Fault("R309", "integer is too large to convert to text") from None
    if kind in (str, float, bool, NoneType, range):
        return repr(value)
    if value is Ellipsis:
        return "Ellipsis"
    if kind is list:
        return "[" + ", ".join(to_repr(item) for item in value) + "]"
    if kind is tuple:
        if len(value) == 1:
            return f"({to_repr(value[0])},)"
        return "(" + ", ".join(to_repr(item) for item in value) + ")"
    if kind is dict:
        pairs = (f"{to_repr(key)}: {to_repr(item)}" for key, item in value.items())
        return "{" + ", ".join(pairs) + "}"
    if kind is Record:
        fields = ", ".join(f"{key}={to_repr(item)}" for key, item in value.fields.items())
        return f"{value.type_name}({fields})"
    if kind is Function:
        return f"<function {value.name}>"
    if kind is Builtin:
        return f"<built-in function {value.name}>"
    if kind is Handle:
        return _text(value.apply(repr, value))
    raise TypeError(f"not a Portun value: {value!r}")


def _text(value: Any) -> str:
    if type(value) is not str:  # pragma: no cover - repr() and str() always give a str
        raise Fault("R303", "a Python object did not convert to text")
    return value


def to_str(value: Any) -> str:
    """Python's ``str`` for Portun values (used by ``print``, ``str()`` and f-strings)."""
    if type(value) is Handle:
        return _text(value.apply(str, value))
    return value if type(value) is str else to_repr(value)


def format_value(value: Any, spec: str) -> str:
    """Apply an f-string format spec such as ``.2f`` or ``>5``."""
    if type(value) is Handle:
        return _text(value.apply(format, value, spec))
    if not isinstance(value, int | float | str):
        raise Fault("R303", f"format spec '{spec}' is not supported for {type_name(value)}")
    try:
        return format(value, spec)
    except ValueError:
        message = f"invalid format spec '{spec}' for {type_name(value)}"
        raise Fault("R309", message) from None


# ---------------------------------------------------------------------- iteration


def iterable(value: Any, what: str = "iterate over") -> Iterable[Any]:
    """The items of a value, as Python iterates them. Dicts yield a snapshot of their keys;
    a handle yields its items one by one, each fetched inside the window."""
    kind = type(value)
    if kind in (list, tuple, str, range):
        return value  # type: ignore[no-any-return]
    if kind is dict:
        return list(value)
    if kind is Handle:
        return value.bridge.iterate(value)
    raise Fault("R303", f"cannot {what} {type_name(value)}")


def loop_items(value: Any) -> Iterable[Any]:
    """The items a ``for`` loop visits: a private snapshot, so the loop body cannot change it."""
    kind = type(value)
    if kind in (list, tuple):
        return copy_value(list(value))  # type: ignore[no-any-return]
    return iterable(value)


def unpack(value: Any, count: int) -> list[Any]:
    items = list(iterable(value, "unpack"))
    if len(items) > count:
        raise Fault("R309", f"too many values to unpack (expected {count})")
    if len(items) < count:
        raise Fault("R309", f"not enough values to unpack (expected {count}, got {len(items)})")
    return items


# ---------------------------------------------------------------------- operators


def _repetition(sequence: Any, times: int) -> Any:
    if len(sequence) * max(times, 0) > MAX_SEQUENCE_LENGTH:
        raise Fault("R309", "the result of '*' is too large")
    return sequence * times


def _power(base: Any, exponent: Any) -> Any:
    if base == 0 and exponent < 0:
        raise Fault("R306", "zero cannot be raised to a negative power")
    if (
        is_int(base)
        and is_int(exponent)
        and exponent > 0
        and abs(base) > 1
        and exponent * abs(base).bit_length() > MAX_POWER_BITS
    ):
        raise Fault("R309", "the result of '**' is too large")
    result = base**exponent
    if isinstance(result, complex):
        raise Fault("R309", "a negative number cannot be raised to a fractional power")
    return result


def _arithmetic(op: str, left: Any, right: Any) -> Any:
    if op in ("/", "//", "%") and right == 0:
        raise Fault("R306", "division by zero")
    try:
        match op:
            case "+":
                return left + right
            case "-":
                return left - right
            case "*":
                return left * right
            case "/":
                return left / right
            case "//":
                return left // right
            case "%":
                return left % right
            case "**":
                return _power(left, right)
    except OverflowError:
        raise Fault("R309", "number too large") from None
    raise ValueError(f"unknown operator {op!r}")


_PYTHON_OPERATORS: Final[dict[str, Callable[[Any, Any], Any]]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "//": operator.floordiv,
    "%": operator.mod,
    "**": operator.pow,
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


def _python_operation(op: str, left: Any, right: Any) -> Any:
    handle = left if type(left) is Handle else right
    return handle.apply(_PYTHON_OPERATORS[op], left, right)


def binary_op(op: str, left: Any, right: Any) -> Any:
    """``left op right`` for the operators ``+ - * / // % **``, with explicit type rules."""
    if type(left) is Handle or type(right) is Handle:
        return _python_operation(op, left, right)
    if is_number(left) and is_number(right):
        return _arithmetic(op, left, right)
    sequences = (str, list, tuple)
    if op == "+" and type(left) is type(right) and type(left) in sequences:
        return left + right
    if op == "*":
        if type(left) in sequences and is_int(right):
            return _repetition(left, right)
        if is_int(left) and type(right) in sequences:
            return _repetition(right, left)
    if op == "%" and isinstance(left, str):
        raise Fault("R303", "'%' works on numbers only", help=[_FORMAT_HELP])
    message = f"cannot apply '{op}' to {type_name(left)} and {type_name(right)}"
    raise Fault("R303", message)


def unary_op(op: str, operand: Any) -> Any:
    if op == "not":
        return not truth(operand)
    if type(operand) is Handle:
        return operand.apply(operator.neg if op == "-" else operator.pos, operand)
    if not is_number(operand):
        raise Fault("R303", f"cannot apply unary '{op}' to {type_name(operand)}")
    return -operand if op == "-" else +operand


_ORDERING: Final[dict[str, Callable[[Any, Any], bool]]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


def _order(op: str, left: Any, right: Any) -> bool:
    if (is_number(left) and is_number(right)) or (type(left) is str and type(right) is str):
        return _ORDERING[op](left, right)
    if type(left) is type(right) and type(left) in (list, tuple):
        for a, b in zip(left, right, strict=False):
            if a is not b and a != b:  # Python skips identical items
                return _order(op, a, b)
        return _ORDERING[op](len(left), len(right))
    message = f"cannot compare {type_name(left)} and {type_name(right)} with '{op}'"
    raise Fault("R303", message)


def contains(container: Any, item: Any) -> bool:
    kind = type(container)
    if kind is Handle:
        return truth(container.apply(operator.contains, container, item))
    if kind is str:
        if type(item) is not str:
            message = f"'in' with a str requires a str on the left, not {type_name(item)}"
            raise Fault("R303", message)
        return item in container
    if kind is dict:
        check_key(item)
        return item in container
    if kind in (list, tuple, range):
        return item in container
    raise Fault("R303", f"cannot test membership in {type_name(container)}")


def _is_singleton(value: Any) -> bool:
    return value is None or value is True or value is False


def compare(op: str, left: Any, right: Any) -> Any:
    """One comparison of a (possibly chained) comparison expression. A comparison with a
    Python object gives whatever Python gives (for example an array of booleans)."""
    if (type(left) is Handle or type(right) is Handle) and op in _PYTHON_OPERATORS:
        return _python_operation(op, left, right)
    match op:
        case "==":
            return bool(left == right)
        case "!=":
            return bool(left != right)
        case "in":
            return contains(right, left)
        case "not in":
            return not contains(right, left)
        case "is" | "is not":
            if not (_is_singleton(left) or _is_singleton(right)):
                raise Fault(
                    "R303",
                    "`is` can only compare with None, True or False",
                    help=["use '==' to compare values"],
                )
            return (left is right) == (op == "is")
    return _order(op, left, right)


# ---------------------------------------------------------------------- indexing


def make_slice(lower: Any, upper: Any, step: Any) -> slice:
    for part in (lower, upper, step):
        if part is not None and not is_int(part):
            raise Fault("R303", f"slice indices must be integers or None, not {type_name(part)}")
    if step == 0:
        raise Fault("R309", "slice step cannot be zero")
    return slice(lower, upper, step)


def _position(sequence: Any, index: Any) -> int:
    if not is_int(index):
        message = f"{type_name(sequence)} indices must be integers, not {type_name(index)}"
        raise Fault("R303", message)
    length = len(sequence)
    position: int = index + length if index < 0 else index
    if not 0 <= position < length:
        message = f"index {index} is out of range for a {type_name(sequence)} of length {length}"
        raise Fault("R304", message)
    return position


def get_item(container: Any, index: Any) -> Any:
    kind = type(container)
    if kind is Handle:
        return container.apply(operator.getitem, container, index)
    if kind is dict:
        check_key(index)
        if index not in container:
            raise Fault("R305", f"key {to_repr(index)} not found")
        return container[index]
    if kind in (list, tuple, str, range):
        if type(index) is slice:
            return container[index]
        return container[_position(container, index)]
    raise Fault("R303", f"a value of type {type_name(container)} cannot be indexed")


def set_item(container: Any, index: Any, value: Any) -> None:
    """``container[index] = value``; the stored value is copied (copy-on-store)."""
    kind = type(container)
    if kind is Handle:
        container.apply(operator.setitem, container, index, value)
        return
    if kind is dict:
        check_key(index)
        container[index] = copy_value(value)
    elif kind is list:
        if type(index) is slice:
            raise Fault("R303", "cannot assign to a slice")
        container[_position(container, index)] = copy_value(value)
    elif kind in (str, tuple, range):
        raise Fault(
            "R303",
            f"cannot assign to an index of a {type_name(container)}",
            help=[f"{type_name(container)} values cannot be changed; build a new value instead"],
        )
    else:
        raise Fault("R303", f"a value of type {type_name(container)} cannot be indexed")
