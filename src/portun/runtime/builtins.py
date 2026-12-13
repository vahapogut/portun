"""Built-in functions and the methods of str, list and dict.

Every built-in is a pure function on raw values (see :mod:`portun.runtime.values`), called as
``function(caller, args, kwargs)``. Arguments are checked explicitly so that errors read the
same on every Python version: ``R311`` for wrong arguments, ``R303`` for wrong types.

Mutating methods (:data:`portun.names.MUTATING_METHODS`) copy every value they store, and the
interpreter only lets them run on a place owned by the current scope (ADR-0015).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import NoneType
from typing import Any, Final

from portun.runtime.values import (
    Builtin,
    BuiltinFunction,
    Caller,
    Fault,
    Handle,
    binary_op,
    check_key,
    compare,
    copy_value,
    describe_types,
    is_int,
    iterable,
    to_repr,
    to_str,
    truth,
    type_name,
)

_REQUIRED: Final = object()
_MISSING: Final = object()  # an optional argument that was not given
_NUMBER: Final = (int, float)
_OPT_STR: Final = (str, NoneType)


@dataclass(frozen=True, slots=True)
class P:
    """One parameter of a built-in: its name, accepted types (None = any) and default."""

    name: str
    types: tuple[type, ...] | None = None
    default: Any = _REQUIRED


def arity_message(name: str, required: int, total: int, given: int) -> str:
    """``f() takes 1 argument but 2 were given``, as for Python positional arguments."""
    if total == 0:
        takes = "takes no arguments"
    elif required == total:
        takes = f"takes {total} argument{'s' if total != 1 else ''}"
    else:
        takes = f"takes from {required} to {total} arguments"
    return f"{name}() {takes} but {given} {'was' if given == 1 else 'were'} given"


def bind(name: str, params: Sequence[P], args: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    """Match arguments to parameters, fill defaults and check types."""
    if len(args) > len(params):
        required = sum(1 for p in params if p.default is _REQUIRED)
        raise Fault("R311", arity_message(name, required, len(params), len(args)))
    values = [*args, *([_REQUIRED] * (len(params) - len(args)))]
    for key, value in kwargs.items():
        index = next((i for i, p in enumerate(params) if p.name == key), None)
        if index is None:
            raise Fault("R311", f"{name}() got an unexpected keyword argument '{key}'")
        if values[index] is not _REQUIRED:
            raise Fault("R311", f"{name}() got multiple values for argument '{key}'")
        values[index] = value
    for i, param in enumerate(params):
        if values[i] is _REQUIRED:
            if param.default is _REQUIRED:
                raise Fault("R311", f"{name}() missing required argument '{param.name}'")
            values[i] = param.default
        elif param.types is not None and not isinstance(values[i], param.types):
            message = (
                f"{name}() argument '{param.name}' must be {describe_types(param.types)}, "
                f"not {type_name(values[i])}"
            )
            raise Fault("R303", message)
    return values


def _no_keywords(name: str, kwargs: dict[str, Any]) -> None:
    if kwargs:
        raise Fault("R311", f"{name}() takes no keyword arguments")


# ---------------------------------------------------------------------- shared helpers


def _sort(caller: Caller, items: list[Any], key: Any, reverse: bool) -> list[Any]:
    keys = items if key is None else [caller.call(key, [item], {}) for item in items]

    def order(i: int, j: int) -> int:
        if truth(compare("<", keys[i], keys[j])):
            return -1
        return 1 if truth(compare("<", keys[j], keys[i])) else 0

    indices = sorted(range(len(items)), key=functools.cmp_to_key(order), reverse=reverse)
    return [items[i] for i in indices]


def _update_dict(name: str, target: dict[Any, Any], source: Any) -> None:
    if type(source) is dict:
        for key, value in source.items():
            target[key] = copy_value(value)
        return
    for item in iterable(source):
        if type(item) not in (list, tuple) or len(item) != 2:
            raise Fault("R309", f"{name} needs (key, value) pairs, got {to_repr(item)}")
        key, value = item
        check_key(key)
        target[key] = copy_value(value)


def _python_result(value: Any, kind: type, what: str) -> Any:
    """The result of a built-in applied to a Python object must have the promised type."""
    if type(value) is not kind:
        raise Fault(
            "R303", f"{what} of a Python object gave {type_name(value)}, not {kind.__name__}"
        )
    return value


# ---------------------------------------------------------------------- functions


def _print(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> None:
    options = {"sep": " ", "end": "\n"}
    for key, value in kwargs.items():
        if key not in options:
            raise Fault("R311", f"print() got an unexpected keyword argument '{key}'")
        if value is not None and type(value) is not str:
            message = f"print() argument '{key}' must be str or None, not {type_name(value)}"
            raise Fault("R303", message)
        if value is not None:
            options[key] = value
    caller.write(options["sep"].join(to_str(arg) for arg in args) + options["end"])


def _len(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> int:
    (value,) = bind("len", [P("value")], args, kwargs)
    if type(value) is Handle:
        return _python_result(value.apply(len, value), int, "len()")
    if type(value) not in (str, list, tuple, dict, range):
        raise Fault("R303", f"{type_name(value)} has no length")
    return len(value)


def _range(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> range:
    _no_keywords("range", kwargs)
    if not 1 <= len(args) <= 3:
        raise Fault("R311", arity_message("range", 1, 3, len(args)))
    for arg in args:
        if not is_int(arg):
            raise Fault("R303", f"range() arguments must be integers, not {type_name(arg)}")
    if len(args) == 3 and args[2] == 0:
        raise Fault("R309", "range() step must not be zero")
    return range(*args)


def _str(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> str:
    (value,) = bind("str", [P("value", default="")], args, kwargs)
    return to_str(value)


def _int(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> int:
    value, base = bind("int", [P("value", default=0), P("base", (int,), None)], args, kwargs)
    if type(value) is Handle and base is None:
        return _python_result(value.apply(int, value), int, "int()")
    if base is not None:
        if type(value) is not str:
            raise Fault("R303", "int() can only use a base with a str")
        if not (base == 0 or 2 <= base <= 36):
            raise Fault("R309", "int() base must be 0 or between 2 and 36")
    if type(value) is str:
        try:
            return int(value) if base is None else int(value, base)
        except ValueError:
            raise Fault("R309", f"invalid integer: {to_repr(value)}") from None
    if isinstance(value, float) and not math.isfinite(value):
        raise Fault("R309", f"cannot convert {to_repr(value)} to an integer")
    if isinstance(value, int | float):
        return int(value)
    raise Fault("R303", f"int() argument must be a str or a number, not {type_name(value)}")


def _float(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> float:
    (value,) = bind("float", [P("value", default=0.0)], args, kwargs)
    if type(value) is Handle:
        return _python_result(value.apply(float, value), float, "float()")
    if type(value) is str:
        try:
            return float(value)
        except ValueError:
            raise Fault("R309", f"invalid number: {to_repr(value)}") from None
    if isinstance(value, int | float):
        try:
            return float(value)
        except OverflowError:
            raise Fault("R309", "integer is too large to convert to float") from None
    raise Fault("R303", f"float() argument must be a str or a number, not {type_name(value)}")


def _bool(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> bool:
    (value,) = bind("bool", [P("value", default=False)], args, kwargs)
    return truth(value)


def _list(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    (value,) = bind("list", [P("iterable", default=())], args, kwargs)
    return [copy_value(item) for item in iterable(value)]


def _dict(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> dict[Any, Any]:
    if len(args) > 1:
        raise Fault("R311", arity_message("dict", 0, 1, len(args)))
    result: dict[Any, Any] = {}
    if args:
        _update_dict("dict()", result, args[0])
    for key, value in kwargs.items():
        result[key] = copy_value(value)
    return result


def _extreme(name: str, op: str) -> BuiltinFunction:
    def extreme(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> Any:
        for key in kwargs:
            if key not in ("key", "default"):
                raise Fault("R311", f"{name}() got an unexpected keyword argument '{key}'")
        if not args:
            raise Fault("R311", f"{name}() expects at least 1 argument, got 0")
        if len(args) == 1:
            items = list(iterable(args[0]))
        elif "default" in kwargs:
            raise Fault("R311", f"{name}() cannot use 'default' with more than one argument")
        else:
            items = list(args)
        if not items:
            if "default" in kwargs:
                return kwargs["default"]
            raise Fault("R309", f"{name}() of an empty sequence")
        key = kwargs.get("key")
        best = items[0]
        best_key = best if key is None else caller.call(key, [best], {})
        for item in items[1:]:
            item_key = item if key is None else caller.call(key, [item], {})
            if truth(compare(op, item_key, best_key)):
                best, best_key = item, item_key
        return best

    return extreme


def _sum(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> Any:
    items, start = bind("sum", [P("iterable"), P("start", default=0)], args, kwargs)
    if type(start) is str:
        raise Fault("R303", "sum() cannot add strings", help=["use ''.join(items) instead"])
    total = start
    for item in iterable(items):
        total = binary_op("+", total, item)
    return total


def _sorted(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    params = [P("iterable"), P("key", default=None), P("reverse", (bool,), False)]
    items, key, reverse = bind("sorted", params, args, kwargs)
    return _sort(caller, list(iterable(items)), key, reverse)


def _enumerate(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    items, start = bind("enumerate", [P("iterable"), P("start", (int,), 0)], args, kwargs)
    return [(start + i, item) for i, item in enumerate(iterable(items))]


def _zip(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> list[Any]:
    _no_keywords("zip", kwargs)
    return list(zip(*(iterable(arg) for arg in args), strict=False))


def _abs(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> Any:
    (value,) = bind("abs", [P("value", _NUMBER)], args, kwargs)
    return abs(value)


def _round(caller: Caller, args: list[Any], kwargs: dict[str, Any]) -> Any:
    params = [P("number", _NUMBER), P("ndigits", (int, NoneType), None)]
    number, ndigits = bind("round", params, args, kwargs)
    try:
        return round(number) if ndigits is None else round(number, ndigits)
    except (OverflowError, ValueError):
        raise Fault("R309", f"cannot round {to_repr(number)}") from None


BUILTINS: Final[dict[str, Builtin]] = {
    builtin.name: builtin
    for builtin in (
        Builtin("print", _print),
        Builtin("len", _len),
        Builtin("range", _range),
        Builtin("str", _str),
        Builtin("int", _int),
        Builtin("float", _float),
        Builtin("bool", _bool),
        Builtin("list", _list),
        Builtin("dict", _dict),
        Builtin("min", _extreme("min", "<")),
        Builtin("max", _extreme("max", ">")),
        Builtin("sum", _sum),
        Builtin("sorted", _sorted),
        Builtin("enumerate", _enumerate),
        Builtin("zip", _zip),
        Builtin("abs", _abs),
        Builtin("round", _round),
    )
}


# ---------------------------------------------------------------------- methods

Method = Callable[[Caller, Any, list[Any], dict[str, Any]], Any]


def _str_method(name: str, params: Sequence[P] = ()) -> Method:
    def method(caller: Caller, receiver: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
        values = bind(f"str.{name}", params, args, kwargs)
        for param, value in zip(params, values, strict=True):
            if type(value) is tuple and not all(type(item) is str for item in value):
                message = f"str.{name}() argument '{param.name}' must be str or a tuple of str"
                raise Fault("R303", message)
        if name in ("split", "replace") and values[0] == "":
            raise Fault("R309", f"str.{name}() needs a non-empty separator")
        return getattr(receiver, name)(*values)

    return method


def _join(caller: Caller, receiver: str, args: list[Any], kwargs: dict[str, Any]) -> str:
    (items,) = bind("str.join", [P("items")], args, kwargs)
    parts = list(iterable(items))
    for i, part in enumerate(parts):
        if type(part) is not str:
            raise Fault("R303", f"str.join() item {i} must be str, not {type_name(part)}")
    return receiver.join(parts)


_STRIP = [P("chars", _OPT_STR, None)]
_AFFIX = (str, tuple)

STR_METHODS: Final[dict[str, Method]] = {
    "lower": _str_method("lower"),
    "upper": _str_method("upper"),
    "title": _str_method("title"),
    "capitalize": _str_method("capitalize"),
    "strip": _str_method("strip", _STRIP),
    "lstrip": _str_method("lstrip", _STRIP),
    "rstrip": _str_method("rstrip", _STRIP),
    "split": _str_method("split", [P("sep", _OPT_STR, None), P("maxsplit", (int,), -1)]),
    "splitlines": _str_method("splitlines"),
    "join": _join,
    "replace": _str_method("replace", [P("old", (str,)), P("new", (str,)), P("count", (int,), -1)]),
    "startswith": _str_method("startswith", [P("prefix", _AFFIX)]),
    "endswith": _str_method("endswith", [P("suffix", _AFFIX)]),
    "find": _str_method("find", [P("sub", (str,))]),
    "count": _str_method("count", [P("sub", (str,))]),
    "isdigit": _str_method("isdigit"),
    "isalpha": _str_method("isalpha"),
    "isalnum": _str_method("isalnum"),
    "isspace": _str_method("isspace"),
}


def _list_append(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    (value,) = bind("list.append", [P("value")], args, kw)
    receiver.append(copy_value(value))


def _list_extend(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    (items,) = bind("list.extend", [P("items")], args, kw)
    receiver.extend([copy_value(item) for item in iterable(items)])


def _list_insert(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    index, value = bind("list.insert", [P("index", (int,)), P("value")], args, kw)
    receiver.insert(index, copy_value(value))


def _list_remove(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    (value,) = bind("list.remove", [P("value")], args, kw)
    if value not in receiver:
        raise Fault("R309", "list.remove(x): value not found")
    receiver.remove(value)


def _list_pop(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> Any:
    (index,) = bind("list.pop", [P("index", (int,), -1)], args, kw)
    if not receiver:
        raise Fault("R304", "pop from an empty list")
    if not -len(receiver) <= index < len(receiver):
        message = f"pop index {index} is out of range for a list of length {len(receiver)}"
        raise Fault("R304", message)
    return receiver.pop(index)


def _list_index(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> int:
    (value,) = bind("list.index", [P("value")], args, kw)
    if value not in receiver:
        raise Fault("R309", f"{to_repr(value)} is not in the list")
    return receiver.index(value)


def _list_count(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> int:
    (value,) = bind("list.count", [P("value")], args, kw)
    return receiver.count(value)


def _list_reverse(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    bind("list.reverse", [], args, kw)
    receiver.reverse()


def _list_sort(caller: Caller, receiver: list[Any], args: list[Any], kw: dict[str, Any]) -> None:
    params = [P("key", default=None), P("reverse", (bool,), False)]
    key, reverse = bind("list.sort", params, args, kw)
    receiver[:] = _sort(caller, list(receiver), key, reverse)


def _clear(caller: Caller, receiver: Any, args: list[Any], kw: dict[str, Any]) -> None:
    bind(f"{type_name(receiver)}.clear", [], args, kw)
    receiver.clear()


def _copy(caller: Caller, receiver: Any, args: list[Any], kw: dict[str, Any]) -> Any:
    bind(f"{type_name(receiver)}.copy", [], args, kw)
    return copy_value(receiver)


LIST_METHODS: Final[dict[str, Method]] = {
    "append": _list_append,
    "extend": _list_extend,
    "insert": _list_insert,
    "remove": _list_remove,
    "pop": _list_pop,
    "index": _list_index,
    "count": _list_count,
    "reverse": _list_reverse,
    "sort": _list_sort,
    "clear": _clear,
    "copy": _copy,
}


def _dict_get(caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]) -> Any:
    key, default = bind("dict.get", [P("key"), P("default", default=None)], args, kw)
    check_key(key)
    return receiver.get(key, default)


def _dict_keys(
    caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]
) -> Any:
    bind("dict.keys", [], args, kw)
    return list(receiver)


def _dict_values(
    caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]
) -> Any:
    bind("dict.values", [], args, kw)
    return list(receiver.values())


def _dict_items(
    caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]
) -> Any:
    bind("dict.items", [], args, kw)
    return list(receiver.items())


def _dict_pop(caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]) -> Any:
    key, default = bind("dict.pop", [P("key"), P("default", default=_MISSING)], args, kw)
    check_key(key)
    if key in receiver:
        return receiver.pop(key)
    if default is not _MISSING:
        return default
    raise Fault("R305", f"key {to_repr(key)} not found")


def _dict_update(
    caller: Caller, receiver: dict[Any, Any], args: list[Any], kw: dict[str, Any]
) -> None:
    if len(args) > 1:
        raise Fault("R311", arity_message("dict.update", 0, 1, len(args)))
    if args:
        _update_dict("dict.update()", receiver, args[0])
    for key, value in kw.items():
        receiver[key] = copy_value(value)


DICT_METHODS: Final[dict[str, Method]] = {
    "get": _dict_get,
    "keys": _dict_keys,
    "values": _dict_values,
    "items": _dict_items,
    "pop": _dict_pop,
    "update": _dict_update,
    "clear": _clear,
    "copy": _copy,
}

_METHODS: Final[dict[type, dict[str, Method]]] = {
    str: STR_METHODS,
    list: LIST_METHODS,
    dict: DICT_METHODS,
}


def find_method(receiver: Any, name: str) -> Method | None:
    return _METHODS.get(type(receiver), {}).get(name)
