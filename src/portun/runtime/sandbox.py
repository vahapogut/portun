"""The pure-call window (SPEC §8.3, invariant I6, ADR-0047).

Code from pure Python modules runs inside a *window*: a per-thread flag (a ``ContextVar``) that
an audit hook (``sys.addaudithook``, PEP 578) consults on every audit event. Inside the window
the hook starts from **deny**:

- a short list of harmless events is allowed (imports, code execution, frame introspection);
- ``open`` is allowed only read-only and only under the library roots (``sys.prefix``,
  ``sys.base_prefix``, the site-packages directories) plus the extra roots of the window, which
  are the locations of the declared pure modules. Directory listings follow the same rule;
- every other event is a *violation*: network (``socket.*``), processes (``subprocess.*``,
  ``os.system``, ``os.exec*``, ``os.spawn*``, ``os.posix_spawn``), file writes and every
  change to the system. A violation is raised as a ``PermissionError`` inside the module **and
  recorded**, so the call fails closed with :class:`WindowViolation` even when the module
  catches the error.

A refused *read* is not a violation: the import system probes many directories, so a refused
read raises ``PermissionError`` in the module, which may handle it, and nothing was read.

Threads would run outside the window (a new thread starts with an empty context), so starting a
thread inside the window is a violation as well. Bytecode caching is switched off while a window
is open, because writing ``.pyc`` files would be a file write.

Outside the window the hook only reads the flag and returns.

Limits (documented in ``docs/python-bridge.md``): the hook is not a sandbox against code that
means harm. C extensions bypass it, Python code in the same process can reach the interpreter's
own objects, and process state such as environment variables stays readable. Process
isolation (:mod:`portun.runtime.isolation`) runs the same window in a sandboxed worker process.
The window keeps declared pure library code, and data that steers it (URLs, paths), from
having effects that the label checker cannot see.
"""

from __future__ import annotations

import contextvars
import importlib
import os
import site
import sys
import sysconfig
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final, TypeVar

from portun.runtime import extern_effects

T = TypeVar("T")

MAX_ERROR_TEXT: Final = 500

# Events that are harmless inside the window. Everything else is denied unless handled below.
ALLOWED_EVENTS: Final = frozenset(
    {
        "import",
        "exec",
        "compile",
        "marshal.loads",
        "sys._getframe",
        "sys._getframemodulename",
        "object.__getattr__",
        "object.__setattr__",
        "object.__delattr__",
        "builtins.id",
        # Reporting an error that cannot be raised (for example, from a finalizer).
        "sys.unraisablehook",
        # The listing itself raises os.scandir, which is checked.
        "glob.glob",
        "glob.glob/2",
    }
)

_LISTING_EVENTS: Final = frozenset({"os.listdir", "os.scandir"})

_WRITE_FLAGS: Final = (
    os.O_WRONLY
    | os.O_RDWR
    | os.O_APPEND
    | os.O_CREAT
    | os.O_TRUNC
    | os.O_EXCL
    | getattr(os, "O_TEMPORARY", 0)
)

_THREAD_STARTERS: Final = (
    ("_thread", "start_new_thread"),
    ("_thread", "start_new"),
    ("_thread", "start_joinable_thread"),
    ("threading", "_start_new_thread"),
    ("threading", "_start_joinable_thread"),
)


class BlockedEffect(PermissionError):
    """Raised inside the window when code attempts an effect. The window records it as well."""


class WindowViolation(Exception):
    """Code inside the window attempted a blocked effect (the names of the audit events)."""

    def __init__(self, events: list[str]) -> None:
        super().__init__(", ".join(events))
        self.events = events


class PythonError(Exception):
    """Code inside the window raised an exception; ``text`` is ``"Type: message"``."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


@dataclass
class _State:
    roots: tuple[str, ...]
    events: list[str] = field(default_factory=list)
    refused: bool = False


_STATE: contextvars.ContextVar[_State | None] = contextvars.ContextVar(
    "portun_pure_window", default=None
)

# Process-wide state, guarded by _LOCK: the audit hook can only be added (never removed), so it
# is installed once; ``sys.dont_write_bytecode`` is process-wide, so open windows are counted.
_LOCK = threading.Lock()
_installed = False
_open_windows = 0
_saved_bytecode_flag = False


def _normalize(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def library_roots() -> tuple[str, ...]:
    """Directories that pure code may read: the Python installation and site-packages."""
    candidates: list[str] = [sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix]
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        path = sysconfig.get_paths().get(key)
        if path:
            candidates.append(path)
    if hasattr(site, "getsitepackages"):  # some embedded interpreters lack it
        candidates.extend(site.getsitepackages())
    user_site = site.getusersitepackages()
    if isinstance(user_site, str):
        candidates.append(user_site)
    return _unique(_normalize(path) for path in candidates if path)


def _unique(paths: Iterable[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for path in paths:
        if path not in seen:
            seen.append(path)
    return tuple(seen)


def _under(path: str, roots: tuple[str, ...]) -> bool:
    """Lexical containment after normalization; ``\\\\?\\`` paths are not normalized, so fail."""
    return any(path == root or path.startswith(root.rstrip(os.sep) + os.sep) for root in roots)


def _path_of(value: Any) -> str | None:
    if value is None:
        return _normalize(".")
    if isinstance(value, int):
        return None  # an already open descriptor: not a path we can check
    try:
        raw = os.fspath(value)
    except TypeError:
        return None
    text = os.fsdecode(raw)
    if "\x00" in text:
        return None
    return _normalize(text)


def _writes(args: tuple[Any, ...]) -> bool:
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 else 0
    if isinstance(mode, str) and any(char in mode for char in "wax+"):
        return True
    if not isinstance(flags, int):
        return True
    return bool(flags & _WRITE_FLAGS)


def _hook(event: str, args: tuple[Any, ...]) -> None:
    state = _STATE.get()
    if state is None:
        return
    try:
        verdict = _judge(state, event, args)
    except BaseException:  # a failure while judging an event denies it
        verdict = "violation"
    if verdict == "allow":
        return
    if verdict == "refuse":
        state.refused = True
        raise PermissionError(f"reading this path is blocked inside the pure-call window ({event})")
    if event not in state.events:
        state.events.append(event)
    raise BlockedEffect(f"'{event}' is blocked inside the pure-call window")


def _judge(state: _State, event: str, args: tuple[Any, ...]) -> str:
    if event in ALLOWED_EVENTS:
        return "allow"
    if event == "open":
        if _writes(args):
            return "violation"
        path = _path_of(args[0] if args else None)
        return "allow" if path is not None and _under(path, state.roots) else "refuse"
    if event in _LISTING_EVENTS:
        path = _path_of(args[0] if args else None)
        return "allow" if path is not None and _under(path, state.roots) else "refuse"
    if event == "os.add_dll_directory":
        path = _path_of(args[0] if args else None)
        return "allow" if path is not None and _under(path, state.roots) else "violation"
    return "violation"


def _guard_thread_start(original: Callable[..., Any]) -> Callable[..., Any]:
    def start(*args: Any, **kwargs: Any) -> Any:
        state = _STATE.get()
        if state is not None:
            if "thread" not in state.events:
                state.events.append("thread")
            raise BlockedEffect("starting a thread is blocked inside the pure-call window")
        if args:
            args = (extern_effects.inherit(args[0]), *args[1:])
        elif "function" in kwargs:
            kwargs["function"] = extern_effects.inherit(kwargs["function"])
        return original(*args, **kwargs)

    start.__wrapped__ = original  # type: ignore[attr-defined]
    return start


def _install() -> None:
    global _installed
    with _LOCK:
        if _installed:
            return
        for module_name, name in _THREAD_STARTERS:
            module = sys.modules.get(module_name) or importlib.import_module(module_name)
            original = getattr(module, name, None)
            if original is not None and not hasattr(original, "__wrapped__"):
                setattr(module, name, _guard_thread_start(original))
        sys.addaudithook(_hook)
        extern_effects.install()
        _installed = True


def _enter() -> None:
    global _open_windows, _saved_bytecode_flag
    with _LOCK:
        if _open_windows == 0:
            _saved_bytecode_flag = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
        _open_windows += 1


def _leave() -> None:
    global _open_windows
    with _LOCK:
        _open_windows -= 1
        if _open_windows == 0:
            sys.dont_write_bytecode = _saved_bytecode_flag


def exact_text(value: Any) -> str:
    """``str(value)`` as an exact ``str``, cut to a readable length. Call it inside the window."""
    try:
        text = "".join([str(value)])
    except BaseException:
        return "<unprintable>"
    if len(text) > MAX_ERROR_TEXT:
        text = text[:MAX_ERROR_TEXT] + "..."
    return text


def _error_text(error: BaseException) -> str:
    name = exact_text(type(error).__name__)
    message = exact_text(error)
    return f"{name}: {message}" if message else name


def inside() -> bool:
    """Whether the current thread is inside a pure-call window."""
    return _STATE.get() is not None


class PureWindow:
    """Runs callables inside the pure-call window.

    ``read_roots`` are extra directories or files the code may read (the locations of the
    declared pure modules). A window opened inside another one keeps the outer window's rules.
    """

    def __init__(self, read_roots: Iterable[str | os.PathLike[str]] = ()) -> None:
        extra = (_normalize(os.fspath(root)) for root in read_roots)
        self.roots = _unique([*library_roots(), *extra])

    def run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        if _STATE.get() is not None:
            return fn(*args, **kwargs)
        _install()
        state = _State(self.roots)
        _enter()
        token = _STATE.set(state)
        error_text: str | None = None
        result: Any = None
        try:
            try:
                result = fn(*args, **kwargs)
            except KeyboardInterrupt:
                raise
            except BaseException as error:  # SystemExit too: Python code cannot end Portun
                error_text = _error_text(error)
        finally:
            _STATE.reset(token)
            _leave()
            if state.refused:
                # A refused listing leaves the import system's directory cache empty.
                importlib.invalidate_caches()
        if state.events:
            raise WindowViolation(list(state.events))
        if error_text is not None:
            raise PythonError(error_text)
        return result  # type: ignore[no-any-return]
