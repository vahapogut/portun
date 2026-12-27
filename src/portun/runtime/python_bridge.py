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

Not every object may cross (ADR-0066): a module object reaches every module it imported, and
through ``sys.modules`` the whole process, including the functions behind sinks. Only the code
of declared modules becomes a handle (:meth:`PureModules.refusal`); anything else is ``S010``.

The interpreter labels every operation on a handle (ADR-0050); this module only runs the code
and converts values. Python errors become ``R317``, attempted effects ``S011``.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from importlib.machinery import BuiltinImporter, ExtensionFileLoader
from pathlib import Path
from types import BuiltinFunctionType, FrameType, FunctionType, ModuleType, NoneType
from typing import Any, Final

from portun import effects
from portun.config import declares_pure
from portun.declarations import ExternInfo
from portun.runtime import extern_effects, relay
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
_CODE: Final = (FunctionType, BuiltinFunctionType, type)
"""Functions and classes: objects that are the code of one module, wherever they are found."""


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
    """``obj.name(*args, **kwargs)`` as one handle operation.

    This function only names the operation: a bridge runs it as :meth:`_Converter.method`,
    which checks the method before calling it. Called directly, nothing would check that
    ``obj.name`` may be used by the program (ADR-0066), so it refuses."""
    raise Fault("R303", "internal error: a Python method was called outside the bridge")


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
        """``(True, converted)``, or ``(False, fault)`` when the value cannot be copied or may
        not cross: a fault must not cross the window as a Python error."""
        if type(value) is _Refused:
            return False, value.fault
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
        """A handle for ``value``, unless the program may not hold it (ADR-0066). Every
        Python object that reaches a program comes through here: the result of a call or of
        an attribute, an item of a container, a step of an iteration."""
        fault = self.bridge.refusal(value)
        if fault is not None:
            raise fault
        return self.wrap(value)

    def wrap(self, value: Any) -> Handle:
        name = exact_text(type(value).__name__)
        return Handle(value, self.group, self.bridge, f"Python {name}")

    def method(self, obj: Any, name: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
        """``obj.name(*args, **kwargs)`` (:func:`call_python_method`). The method never
        becomes a handle, so it is checked here, before it runs: ``module.getenv(...)`` must
        not call a function that ``module`` only imported."""
        method = getattr(obj, name)
        fault = self.bridge.refusal(method)
        if fault is not None:
            return _Refused(fault)
        return method(*args, **kwargs)


class _Refused:
    """The result of an operation the bridge refused before running it."""

    def __init__(self, fault: Fault) -> None:
        self.fault = fault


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

    def refusal(self, value: Any) -> Fault | None:
        """Why the Python object ``value`` may not become a value of the program, or None.

        Invariant I6 (ADR-0066). A program must only reach the Python code its project
        declared. Three kinds of objects lead further than that:

        * a **module**: ``json.codecs.sys.modules`` holds every module of the process, also
          the ones behind sinks, whose functions would then run as pure calls, without the
          sink checks. A module crosses only if it is declared;
        * a **function or class**: a module also holds what it imported from elsewhere
          (``from os import getenv``). Code crosses only if it belongs to a declared module;
        * a **frame**: it holds the globals and built-ins of the code that runs in it.

        Instances are not checked: they are data of the declared module that hands them out,
        and everything the program takes out of them comes through this check again."""
        if isinstance(value, ModuleType):
            name = exact_text(getattr(value, "__name__", "?"))
            if self.allows(name) or self._declared_as(value):
                return None
            return _undeclared(f"Python module '{name}' is not declared as a pure module", name)
        if isinstance(value, FrameType):
            message = "a Python frame cannot be used in a program: it leads to every module"
            return Fault("S010", message)
        if isinstance(value, _CODE):
            owner = getattr(value, "__module__", None)
            if type(owner) is not str or self._owns(owner, value):
                return None  # no module of its own: a method of an object, or made at run time
            kind = "class" if isinstance(value, type) else "function"
            name = exact_text(getattr(value, "__name__", "?"))
            return _undeclared(
                f"Python {kind} '{name}' is defined in module '{owner}', "
                "which is not declared as a pure module",
                owner,
            )
        return None

    def _owns(self, owner: str, value: Any) -> bool:
        """Whether the function or class ``value``, defined in the module ``owner``, is code
        of a declared module."""
        if self.allows(owner):
            return True
        if owner.startswith("_") and _compiled(owner):
            # Python's compiled implementation of a public module: ``functools.reduce`` is
            # defined in ``_functools``, ``hashlib.sha256`` in ``_hashlib``.
            return True
        if owner == __name__:
            # Made for the program during a call from here: ``namedtuple`` and ``Enum`` name
            # their caller as the module of the class they build. Never this module's own code.
            return globals().get(getattr(value, "__name__", None)) is not value
        defined_in = sys.modules.get(owner)
        if isinstance(defined_in, ModuleType) and self._declared_as(defined_in):
            return True
        return any(_exports(module, value) for module in self._loaded())

    def _declared_as(self, module: ModuleType) -> bool:
        """Whether ``module`` is imported under a declared name: ``os.path`` is the module
        ``ntpath`` or ``posixpath``."""
        return any(loaded is module for loaded in self._loaded())

    def _loaded(self) -> Iterator[ModuleType]:
        for name, module in tuple(sys.modules.items()):
            if isinstance(module, ModuleType) and self.allows(name):
                yield module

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
            # The program named this module itself, so it is declared under that name.
            return window.run(lambda: _Converter(group, self).wrap(_import(module)))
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
        call = converter.method if fn is call_python_method else fn
        return _unwrap(self._run(window, lambda: converter.result(call(*arguments))))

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


def _compiled(name: str) -> bool:
    """Whether the module ``name`` is built into Python or an extension module. A private
    module written in Python is a module like any other: it must be declared."""
    spec = getattr(sys.modules.get(name), "__spec__", None)
    loader = getattr(spec, "loader", None)
    return loader is BuiltinImporter or isinstance(loader, ExtensionFileLoader)


def _exports(module: ModuleType, value: Any) -> bool:
    """Whether ``module`` lists ``value`` in ``__all__``: what a module exports is part of
    it, wherever it is defined (``os.getcwd`` is defined in ``nt`` or ``posix``)."""
    namespace = vars(module)
    names = namespace.get("__all__")
    if type(names) not in (list, tuple):
        return False
    return any(type(name) is str and namespace.get(name) is value for name in names)


def _undeclared(message: str, module: str) -> Fault:
    if module == "builtins":
        help = [
            "built-in functions and classes such as eval, getattr and type reach every module",
            "use them inside a function of your own pure module instead",
        ]
    else:
        top = module.split(".")[0]
        help = [
            "a program only reaches Python modules that portun.toml declares:  "
            f'[python] pure = ["{top}"]',
            "declare a module only if it only computes and you trust it",
        ]
    return Fault("S010", message, help=help)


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


_USE_PYTHON_NAMES: Final = "use the names of the Python function in the declaration, in its order"
_DECLARE_REQUIRED: Final = (
    "declare every parameter that the Python function cannot be called without"
)
_WRAP: Final = "write a Python function with named parameters that calls it, and declare that one"


@dataclass(frozen=True, slots=True)
class Mismatch:
    """Why an extern declaration does not match its Python function (``S018``), or says
    less than a standard library function does (``S019``)."""

    label: str
    help: list[str]
    code: str = "S018"


def compare_signature(info: ExternInfo, function: Callable[..., Any]) -> Mismatch | list[str]:
    """Compare the declared parameters with those of ``function`` (ADR-0074, invariant I1).

    Every argument reaches the Python parameter of its declared name. The checker and the
    runtime decide by the declaration which value must be trusted, so a declaration whose
    names are not those of the function, in the function's order, sends a checked value to
    one Python parameter and an unchecked one to another. The rules:

    * the declared parameters are the first parameters of the Python function: the same
      names in the same order. That holds for parameters that Python takes by position only
      and by name only too;
    * a Python parameter that is not declared has a default value;
    * the function has no ``*args`` and no ``**kwargs``: they accept any argument, so every
      declaration would match;
    * Python can show the parameters at all. Some built-in functions have no signature.

    The signature is the one of the object that is called, not of a function it wraps
    (``follow_wrapped=False``): a decorator's ``wrapper(*args, **kwargs)`` is what receives
    the arguments. Portun's own stand-in for a function that raises no event, such as
    ``os.mkfifo``, hands them on as they come, so the function behind it counts.

    Returns the names that must be passed by position (positional-only parameters), or the
    mismatch."""
    where = f"{info.module}.{info.name}"
    try:
        signature = inspect.signature(relay.behind(function), follow_wrapped=False)
    except (ValueError, TypeError):
        return Mismatch(f"Python cannot show the parameters of {where}", [_WRAP])
    parameters = list(signature.parameters.values())
    # Names, defaults and the `/` and `*` markers; type hints would only be noise here.
    plain = signature.replace(
        parameters=[parameter.replace(annotation=parameter.empty) for parameter in parameters],
        return_annotation=signature.empty,
    )
    takes = f"{where} takes {plain}"
    for parameter in parameters:
        if parameter.kind is parameter.VAR_POSITIONAL:
            return Mismatch(f"{takes}: `*{parameter.name}` accepts any argument", [_WRAP])
        if parameter.kind is parameter.VAR_KEYWORD:
            return Mismatch(f"{takes}: `**{parameter.name}` accepts any argument", [_WRAP])
    declared = [param.name for param in info.params]
    if [parameter.name for parameter in parameters[: len(declared)]] != declared:
        label = f"`{info.name}` is declared with ({', '.join(declared)}); {takes}"
        return Mismatch(label, [_USE_PYTHON_NAMES])
    for parameter in parameters[len(declared) :]:
        if parameter.default is parameter.empty:
            label = f"{takes}: `{parameter.name}` has no default value and is not declared"
            return Mismatch(label, [_DECLARE_REQUIRED])
    return [
        parameter.name
        for parameter in parameters[: len(declared)]
        if parameter.kind is parameter.POSITIONAL_ONLY
    ]


class PythonExterns:
    """Resolves extern functions by importing their modules normally (SPEC §8.1)."""

    def __init__(self, path: Iterable[str | os.PathLike[str]] = ()) -> None:
        self.path = tuple(os.fspath(Path(p).resolve()) for p in path)
        self._cache: dict[tuple[str, str], _ExternCall] = {}

    def resolve(self, module: str, name: str) -> Callable[..., Any]:
        key = (module, name)
        found = self._cache.get(key)
        if found is None:
            found = self._cache[key] = self._load(module, name)
        return found

    def verify(self, info: ExternInfo) -> Mismatch | None:
        """Import the module of ``info`` and compare the declaration with the Python function
        (:func:`compare_signature`). The interpreter calls this for every declared extern
        function before the first statement of a program runs, so a program either starts
        with every declaration compared or does not start. A module or a function that
        cannot be loaded cannot be compared: ``Fault("R316")``."""
        call = self._cache.get((info.module, info.name))
        if call is None:
            call = self._cache[(info.module, info.name)] = self._load(info.module, info.name)
        # ADR-0075: the object says what it is, whatever name it was declared under. A
        # listed function behind a re-export must not start a program with less than its sink.
        finding = effects.behind(info, call.function)
        if finding is not None:
            return Mismatch(finding.label, finding.help, code="S019")
        compared = compare_signature(info, call.function)
        if isinstance(compared, Mismatch):
            return compared
        call.by_position = tuple(compared)
        return None

    def _load(self, module: str, name: str) -> _ExternCall:
        extend_sys_path(self.path)
        block = extern_effects.importing(module)
        try:
            try:
                block.__next__()
                loaded = importlib.import_module(module)
                function = getattr(loaded, name, None)  # a package may load that part only now
            finally:
                block.close()
        except Fault:
            raise  # nobody could judge what the module does (S028, R303)
        except Exception as error:  # the module's own code failed or it does not exist
            text = f"{type(error).__name__}: {exact_text(error)}"
            raise Fault("R316", f"cannot import Python module '{module}': {text}") from None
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
        self.by_position: tuple[str, ...] = ()
        """The parameters that Python takes by position only, in its order (set by
        ``PythonExterns.verify``). Every other argument is passed by name."""

    def __call__(self, **kwargs: Any) -> Any:
        reject_handles(kwargs.values(), "an extern function")
        arguments = {key: to_python(value) for key, value in kwargs.items()}
        positional = [arguments.pop(name) for name in self.by_position]
        try:
            return self.function(*positional, **arguments)
        except (Exception, SystemExit) as error:
            text = f"{type(error).__name__}: {exact_text(error)}"
            raise Fault("R317", f"{self.name}() raised {text}") from None


__all__ = [
    "Mismatch",
    "PureModules",
    "PythonExterns",
    "call_python",
    "call_python_method",
    "compare_signature",
    "extend_sys_path",
    "module_roots",
    "reject_handles",
    "to_python",
]
