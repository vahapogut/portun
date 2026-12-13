"""The Python bridge (SPEC §8): extern modules (ADR-0051) and pure modules (ADR-0048).

**Extern modules** (§8.1) are imported normally and their declared functions run *outside* the
pure-call window: they are trusted code that reaches the outside world, and every call to them
is checked by the interpreter first (§6.5). Arguments are unwrapped to plain Python values and
results are converted by the declared return type (:func:`~portun.runtime.externs.to_portun`).

**Pure modules** (§8.2) are imported only if ``portun.toml`` lists them under ``[python]
pure``, and all their code runs inside the pure-call window (:mod:`portun.runtime.sandbox`,
invariant I6). What crosses the boundary is fixed by type:

* plain data (exact ``str``, ``int``, ``float``, ``bool``, ``None``, and lists, tuples and
  dicts of plain data) is *copied* into a Portun value, so it follows value semantics;
* every other object becomes a :class:`~portun.runtime.values.Handle`, an opaque reference
  with reference semantics. Handles that may reach the same objects share an alias group.

The interpreter labels every operation on a handle (ADR-0050); this module only runs the code
and converts values. Python errors become ``R317``, attempted effects ``S011``.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import ModuleType, NoneType
from typing import Any, Final

from portun.config import declares_pure
from portun.runtime.sandbox import PureWindow, PythonError, WindowViolation, exact_text
from portun.runtime.values import (
    Builtin,
    Fault,
    Function,
    Group,
    Handle,
    Record,
    find_handles,
    type_name,
)

MAX_DEPTH: Final = 100
"""Deepest plain-data structure copied from Python (deeper or self-referencing data is R309)."""

_SCALARS: Final = (str, int, float, bool, NoneType)
_DONE: Final = object()


def extend_sys_path(paths: Iterable[str | os.PathLike[str]]) -> None:
    """Append the ``[python] path`` directories to ``sys.path`` (once each).

    They go to the end, so a project file can never shadow a standard or installed module."""
    for path in paths:
        text = os.fspath(path)
        if text not in sys.path:
            sys.path.append(text)


# ---------------------------------------------------------------------- values


def to_python(value: Any) -> Any:
    """A Portun value as Python sees it: copies of plain data, records as dicts, and the
    objects behind handles. Portun functions never reach Python code (R303)."""
    kind = type(value)
    if kind in _SCALARS or kind is range or kind is slice:
        return value
    if kind is list:
        return [to_python(item) for item in value]
    if kind is tuple:
        return tuple(to_python(item) for item in value)
    if kind is dict:
        return {to_python(key): to_python(item) for key, item in value.items()}
    if kind is Record:
        return {name: to_python(item) for name, item in value.fields.items()}
    if kind is Handle:
        return value.obj
    if kind in (Function, Builtin):
        raise Fault("R303", "a Portun function cannot be passed to Python code")
    raise Fault("R303", f"a value of type {type_name(value)} cannot be passed to Python code")


def call_python(function: Any, args: list[Any], kwargs: dict[str, Any]) -> Any:
    """``function(*args, **kwargs)``: the handle operation of a call (run inside the window)."""
    return function(*args, **kwargs)


def call_python_method(obj: Any, name: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
    """``obj.name(*args, **kwargs)`` as one handle operation (run inside the window)."""
    return getattr(obj, name)(*args, **kwargs)


def reject_handles(values: Iterable[Any], what: str) -> None:
    """Handles may only go to pure Python code: never to an extern function, a record, a
    declassifier or an LLM, which would run their code outside the window (R303)."""
    for value in values:
        if find_handles(value):
            raise Fault(
                "R303",
                f"a Python object cannot be passed to {what}",
                help=["convert it to plain data first, for example with str(...)"],
            )


class _Converter:
    """Converts a Python result into Portun values. Runs inside the window: reading an
    object's type name can run the object's code."""

    def __init__(self, group: Group, bridge: PureModules) -> None:
        self.group = group
        self.bridge = bridge
        self.path: set[int] = set()

    def result(self, value: Any) -> tuple[bool, Any]:
        """``(True, converted)``, or ``(False, fault)`` when the value cannot be copied: a
        fault must not cross the window as a Python error."""
        try:
            return True, self.convert(value)
        except Fault as fault:
            if type(fault) is not Fault:
                raise
            return False, fault

    def convert(self, value: Any, depth: int = 0) -> Any:
        kind = type(value)
        if kind in _SCALARS or kind is range:
            return value
        if kind is not bool and isinstance(value, int):
            return int.__int__(value)  # an int subclass (IntEnum): its exact value
        if isinstance(value, float):
            return float.__float__(value)
        if isinstance(value, str):
            return str.__str__(value)
        if kind in (list, tuple, dict):
            return self._container(value, kind, depth)
        return self.handle(value)

    def _container(self, value: Any, kind: type, depth: int) -> Any:
        if depth >= MAX_DEPTH or id(value) in self.path:
            raise Fault("R309", "a value from Python is nested too deeply to copy")
        self.path.add(id(value))
        try:
            if kind is dict:
                keys = [self.convert(key, depth + 1) for key in value]
                if any(not _plain_key(key) for key in keys):
                    return self.handle(value)
                items = [self.convert(item, depth + 1) for item in value.values()]
                return dict(zip(keys, items, strict=True))
            items = [self.convert(item, depth + 1) for item in value]
            return items if kind is list else tuple(items)
        finally:
            self.path.discard(id(value))

    def handle(self, value: Any) -> Handle:
        name = exact_text(type(value).__name__)
        return Handle(value, self.group, self.bridge, f"Python {name}")


def _plain_key(key: Any) -> bool:
    kind = type(key)
    if kind in _SCALARS:
        return True
    return kind is tuple and all(_plain_key(item) for item in key)


# ---------------------------------------------------------------------- pure modules


class PureModules:
    """The pure Python modules a program may import, and the window their code runs in.

    ``declared`` comes from ``[python] pure``: a module may be imported if it, or a package
    that contains it, is declared. ``path`` holds the ``[python] path`` directories."""

    def __init__(
        self, declared: Iterable[str] = (), path: Iterable[str | os.PathLike[str]] = ()
    ) -> None:
        self.declared = tuple(declared)
        self.path = tuple(os.fspath(Path(p).resolve()) for p in path)
        self._window: PureWindow | None = None

    def allows(self, module: str) -> bool:
        return declares_pure(self.declared, module)

    def _prepare(self) -> PureWindow:
        """Find the declared modules *outside* the window (finding a top-level module runs no
        module code) and let the window read their files, and nothing else of the project."""
        if self._window is None:
            extend_sys_path(self.path)
            roots: list[str] = []
            for name in self.declared:
                roots += module_roots(name.split(".")[0])
            self._window = PureWindow(roots)
        return self._window

    def load(self, module: str) -> Handle:
        """Import ``module`` inside the window; its module object becomes a fresh handle."""
        if not self.allows(module):  # the interpreter checks first; fail closed regardless
            raise Fault("S010", f"Python module '{module}' is not declared as a pure module")
        window = self._prepare()
        group = Group()
        try:
            return window.run(lambda: _Converter(group, self).handle(_import(module)))
        except PythonError as error:
            message = f"cannot import Python module '{module}': {error.text}"
            raise Fault("R316", message) from None
        except WindowViolation as violation:
            raise _violation(violation) from None

    def apply(self, group: Group, fn: Callable[..., Any], args: list[Any]) -> Any:
        window = self._prepare()
        # Converting Portun values runs no Python code of the module, so it happens outside.
        arguments = [to_python(a) for a in args]
        converter = _Converter(group, self)
        return _unwrap(self._run(window, lambda: converter.result(fn(*arguments))))

    def iterate(self, handle: Handle) -> Iterator[Any]:
        window = self._prepare()
        group = handle.group.find()
        target = handle.obj
        iterator = self._run(window, lambda: iter(target))
        converter = _Converter(group, self)

        def step() -> tuple[bool, Any]:
            item = next(iterator, _DONE)
            return (True, _DONE) if item is _DONE else converter.result(item)

        while True:
            item = _unwrap(self._run(window, step))
            if item is _DONE:
                return
            yield item

    @staticmethod
    def _run(window: PureWindow, fn: Callable[[], Any]) -> Any:
        try:
            return window.run(fn)
        except PythonError as error:
            raise Fault("R317", f"Python code raised {error.text}") from None
        except WindowViolation as violation:
            raise _violation(violation) from None


def _unwrap(outcome: tuple[bool, Any]) -> Any:
    ok, value = outcome
    if not ok:
        raise value
    return value


def _import(module: str) -> ModuleType:
    return importlib.import_module(module)


def _violation(violation: WindowViolation) -> Fault:
    events = ", ".join(f"'{event}'" for event in violation.events)
    return Fault(
        "S011",
        f"Python code tried a blocked operation: {events}",
        help=[
            "pure modules cannot use the network, start processes, write files or change "
            "the system",
            "declare a function that needs effects in an `extern python` block instead",
        ],
    )


def module_roots(name: str) -> list[str]:
    """The files and directories of the top-level module ``name``: what the window may read
    besides the library paths."""
    module = sys.modules.get(name)
    spec = getattr(module, "__spec__", None) if module is not None else None
    if spec is None:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            return []
    if spec is None:
        return []
    roots = list(spec.submodule_search_locations or [])
    if spec.origin and spec.has_location:
        roots.append(spec.origin)
    if spec.cached:
        roots.append(spec.cached)
    return roots


# ---------------------------------------------------------------------- extern modules


class PythonExterns:
    """Resolves extern functions by importing their modules normally (SPEC §8.1)."""

    def __init__(self, path: Iterable[str | os.PathLike[str]] = ()) -> None:
        self.path = tuple(os.fspath(Path(p).resolve()) for p in path)
        self._cache: dict[tuple[str, str], Callable[..., Any]] = {}

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        key = (module, name)
        found = self._cache.get(key)
        if found is None:
            found = self._cache[key] = self._load(module, name)
        return found

    def _load(self, module: str, name: str) -> Callable[..., Any]:
        extend_sys_path(self.path)
        try:
            loaded = importlib.import_module(module)
        except Exception as error:  # the module's own code failed or it does not exist
            text = f"{type(error).__name__}: {exact_text(error)}"
            raise Fault("R316", f"cannot import Python module '{module}': {text}") from None
        function = getattr(loaded, name, None)
        if function is None or not callable(function):
            raise Fault(
                "R316",
                f"Python module '{module}' has no function '{name}'",
                help=[f"define `def {name}(...)` in the module, or fix the declaration"],
            )
        return _ExternCall(name, function)


class _ExternCall:
    """Calls one extern function with plain Python arguments; its errors become R317."""

    def __init__(self, name: str, function: Callable[..., Any]) -> None:
        self.name = name
        self.function = function

    def __call__(self, **kwargs: Any) -> Any:
        reject_handles(kwargs.values(), "an extern function")
        arguments = {key: to_python(value) for key, value in kwargs.items()}
        try:
            return self.function(**arguments)
        except (Exception, SystemExit) as error:
            text = f"{type(error).__name__}: {exact_text(error)}"
            raise Fault("R317", f"{self.name}() raised {text}") from None


__all__ = [
    "PureModules",
    "PythonExterns",
    "call_python",
    "call_python_method",
    "extend_sys_path",
    "module_roots",
    "reject_handles",
    "to_python",
]
