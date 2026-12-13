"""The boundary to extern Python functions (SPEC §8.1).

The interpreter checks every call to a declared extern function (§6.5) *before* it asks an
:class:`ExternResolver` for the implementation, and wraps the result with the declared label.
This module holds the resolver protocol and the conversion of Python results to Portun values
by the declared return type. The importer for real Python modules arrives in Phase 4; until
then the default resolver (:class:`NoExterns`) stops the program with ``R313`` and tests pass
their own fakes.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from types import NoneType
from typing import Any, Final, Protocol

from portun import ast as A
from portun.declarations import RecordInfo, type_text
from portun.runtime.values import Fault, Record, check_key, type_name

LATER: Final = "this version can check the program but cannot run this call yet"

_SIMPLE: Final[dict[str, tuple[type, ...]]] = {
    "str": (str,),
    "int": (int,),
    "float": (float, int),
    "bool": (bool,),
}


class ExternResolver(Protocol):
    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        """The implementation of ``module.name``; raise ``Fault("R313", ...)`` if there is
        none."""
        ...


class NoExterns:
    """No implementations (``portun run`` before Phase 4): every extern call stops."""

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        raise Fault("R313", f"calling extern function '{name}' is not supported yet", [LATER])


def to_portun(
    value: Any, annotation: A.TypeExpr | None, records: Mapping[str, RecordInfo], what: str
) -> Any:
    """Convert a Python result to a Portun value of the declared type.

    Records are mapped by field name from dicts, dataclasses or objects with attributes; a
    missing field is ``R301``. Values of the wrong type are ``R303``: a Python function cannot
    hand Portun something its declaration does not promise."""
    if annotation is None or annotation.name == "None":
        return None
    name, args = annotation.name, annotation.args
    if name in ("trusted", "dest", "private") and args:
        return to_portun(value, args[0], records, what)
    if name in _SIMPLE:
        kinds = _SIMPLE[name]
        if type(value) not in kinds:
            raise _wrong_type(value, name, what)
        return value
    if name in ("list", "tuple"):
        if type(value) not in (list, tuple):
            raise _wrong_type(value, name, what)
        if name == "tuple" and len(args) > 1:
            if len(value) != len(args):
                raise _wrong_type(value, type_text(annotation), what)
            return tuple(to_portun(v, a, records, what) for v, a in zip(value, args, strict=True))
        item = args[0] if args else None
        items = [to_portun(v, item, records, what) if item else _plain(v, what) for v in value]
        return items if name == "list" else tuple(items)
    if name == "dict":
        if type(value) is not dict:
            raise _wrong_type(value, name, what)
        key_type = args[0] if args else None
        item_type = args[1] if len(args) > 1 else None
        result: dict[Any, Any] = {}
        for key, item in value.items():
            key = to_portun(key, key_type, records, what) if key_type else _plain(key, what)
            check_key(key)
            result[key] = (
                to_portun(item, item_type, records, what) if item_type else _plain(item, what)
            )
        return result
    record = records.get(name)
    if record is not None:
        return _record(value, record, records, what)
    return _plain(value, what)


def _record(value: Any, record: RecordInfo, records: Mapping[str, RecordInfo], what: str) -> Record:
    if type(value) is Record:
        if value.type_name != record.name:
            raise _wrong_type(value, record.name, what)
        fields: Mapping[str, Any] = value.fields
    elif isinstance(value, Mapping):
        fields = value
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
    else:
        fields = {n: getattr(value, n) for n in record.fields if hasattr(value, n)}
    result: dict[str, Any] = {}
    for field_name, info in record.fields.items():
        if field_name not in fields:
            raise Fault(
                "R301",
                f"missing field '{field_name}' for record '{record.name}' in the result of {what}",
            )
        result[field_name] = to_portun(fields[field_name], info.annotation, records, what)
    return Record(record.name, result)


def _plain(value: Any, what: str) -> Any:
    """A value of an undeclared (``any``) type: only plain data crosses the boundary."""
    kind = type(value)
    if kind in (str, int, float, bool, NoneType):
        return value
    if kind is list:
        return [_plain(v, what) for v in value]
    if kind is tuple:
        return tuple(_plain(v, what) for v in value)
    if kind is dict:
        result: dict[Any, Any] = {}
        for key, item in value.items():
            key = _plain(key, what)
            check_key(key)
            result[key] = _plain(item, what)
        return result
    # Records only cross as a declared record type, so their private fields stay labeled.
    raise Fault("R303", f"{what} returned a value of Python type {kind.__name__}")


def _wrong_type(value: Any, expected: str, what: str) -> Fault:
    return Fault("R303", f"{what} returned {type_name(value)} where {expected} was declared")
