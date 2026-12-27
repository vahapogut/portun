"""The pure-call window (SPEC §8.3, invariant I6, ADR-0047).

Code from pure Python modules runs inside a *window*: a mark in the context of the running
code (a ``ContextVar``) that an audit hook (``sys.addaudithook``, PEP 578) consults on every
audit event. Inside the window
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

Outside the window none of this holds: there the same hook only judges what an extern call
does (:mod:`portun.runtime.extern_effects`, S027).

A hook that was there before may refuse every later one, and Python then adds nothing and says
nothing. No window would see anything, so no pure code and no extern call runs in such a Python
(``S028``, ADR-0130).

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
from _thread import RLock

# What judges an event asks what stood under these names when this module was loaded: a test of
# a program may have a double in the place of one while an event is judged (ADR-0129).
from builtins import (  # noqa: UP029 - bound here on purpose
    BaseException,
    PermissionError,
    TypeError,
    int,
    isinstance,
    len,
    str,
)
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Final, TypeVar

from portun.runtime import extern_effects, judge, relay
from portun.runtime.values import Fault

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
    """An open window. The audit hook finds it in the context and tells it every event, and
    every thread that is about to start. Python keeps the hook for good, so the hook holds
    nothing of this module: the window brings its own judge (ADR-0129)."""

    roots: tuple[str, ...]
    events: list[str] = field(default_factory=list)
    refused: bool = False

    def told(self, event: str, args: tuple[Any, ...]) -> None:
        try:
            verdict = _judge(self, event, args)
        except BaseException:  # a failure while judging an event denies it
            verdict = "violation"
        if verdict == "allow":
            return
        if verdict == "refuse":
            self.refused = True
            raise PermissionError(
                f"reading this path is blocked inside the pure-call window ({event})"
            )
        if event not in self.events:
            self.events.append(event)
        raise BlockedEffect(f"'{event}' is blocked inside the pure-call window")

    def thread(self) -> None:
        if "thread" not in self.events:
            self.events.append("thread")
        raise BlockedEffect("starting a thread is blocked inside the pure-call window")


_STATE: contextvars.ContextVar[_State | None] = relay.window

# Process-wide state, guarded by _LOCK: the audit hook can only be added (never removed), so it
# is installed once; ``sys.dont_write_bytecode`` is process-wide, so open windows are counted.
# Since Python 3.14, Ctrl-C may arrive when a ``with`` statement has taken its lock and has not
# begun its block. The lock would stay taken, and every other thread would wait for it for good.
# So the lock is taken and noted in one step, inside the ``try`` that gives it back. That step
# is an operator and not a call. Python runs the handler of a signal where a call returns, and
# the handler of a program may run a program or wait for a thread that does. No call and no loop
# comes while the lock is held, but for the first installation. A handler may run a program in
# the middle of that, so the same thread may take the lock again.
# ``importlib.reload`` runs this module again, also while a window is open. Its books are made
# once: a second lock could not be given back by who took the first, and a count that began
# again would end below nothing.
if "_LOCK" not in globals():
    _LOCK = RLock()
    _NO_LOCK = "internal error: Portun could not take the lock of its books"
    _installed = False
    _open_windows = 0
    _saved_bytecode_flag = False
# One call that calls and hands over the result: Python's own ``map``, whatever the name holds.
_each = relay.each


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
    for root in roots:  # noqa: SIM110 - no built-in name is asked here
        if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
            return True
    return False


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


def _judge(state: _State, event: str, args: tuple[Any, ...]) -> str:
    if event in ALLOWED_EVENTS:
        return "allow"
    if event == "open":
        if judge.writes(args):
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


def _install() -> None:
    global _installed
    lock = _LOCK
    held: list[bool] = []
    try:
        held += _each(lock.acquire, (True,))
        if not held:
            raise Fault("R303", _NO_LOCK)  # nothing below may run without the lock (I7)
        if _installed:
            return
        if not relay.install():
            # A hook that was there before may refuse every later one, and Python then adds
            # nothing and says nothing. Nobody would judge a window or a call: fail closed (I7).
            raise Fault(
                "S028",
                "this Python refuses the audit hook of Portun",
                help=[
                    "Portun checks Python code through an audit hook, and a hook that was "
                    "there before refuses it",
                    "run the program with a Python that takes another audit hook",
                ],
            )
        extern_effects.install()
        _installed = True
    finally:
        if held:
            lock.release()


def _counting() -> Iterator[None]:
    """One more open window while this block is open, for a pure window or an extern call.
    Ctrl-C may arrive between any two steps of either, and the count must go down all the
    same: whoever opens the block does it with ``__next__`` inside a ``try`` whose
    ``finally`` closes it. Python raises Ctrl-C where a function begins, where a call
    returns and where a loop jumps back, and raises none where it closes a block. So no
    call comes between the counting and the note of it, and what takes the lock at the end
    is made at the beginning: the end has no call to make before the lock is taken and
    noted. The lock that is given back is the one that was taken, and a block whose lock
    was not taken counts nothing and lets nothing run."""
    global _open_windows, _saved_bytecode_flag
    lock = _LOCK
    take = lock.acquire
    first: list[bool] = []
    last: list[bool] = []
    again = _each(take, (True,))
    counted = False
    try:
        try:
            first += _each(take, (True,))
            if not first:
                raise Fault("R303", _NO_LOCK)
            if _open_windows == 0:
                _saved_bytecode_flag = sys.dont_write_bytecode
                sys.dont_write_bytecode = True
            _open_windows += 1
            counted = True
        finally:
            if first:
                lock.release()
        yield
    finally:
        if counted:
            try:
                last += again
            finally:
                if last:
                    _open_windows -= 1
                    if _open_windows == 0:
                        sys.dont_write_bytecode = _saved_bytecode_flag
                    lock.release()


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
    """Whether the current thread is inside a pure-call window. While the hook is put in place,
    the question of ``relay.answers`` stands where the state of a window does, and the handler
    of a signal may run a program just then. The question refuses nothing, so it is not taken
    for a window: pure code opens one of its own there (I6)."""
    state = _STATE.get()
    return state is not None and "roots" in state.__dict__


class PureWindow:
    """Runs callables inside the pure-call window.

    ``read_roots`` are extra directories or files the code may read (the locations of the
    declared pure modules). A window opened inside another one keeps the outer window's rules.
    """

    def __init__(self, read_roots: Iterable[str | os.PathLike[str]] = ()) -> None:
        extra = (_normalize(os.fspath(root)) for root in read_roots)
        self.roots = _unique([*library_roots(), *extra])

    def run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        if inside():
            return fn(*args, **kwargs)
        _install()
        state = _State(self.roots)
        count = _counting()
        tokens: list[Any] = []
        error_text: str | None = None
        result: Any = None
        # Ctrl-C may arrive between any two steps. A state that stayed in the context would
        # keep this thread inside the window for good, so the token is kept inside the call
        # that sets the state, and every step that opened something is undone. Nothing that
        # opens the window asks a built-in name: a test may have a double in its place now.
        try:
            count.__next__()
            tokens.extend(_each(_STATE.set, (state,)))
            if not tokens:
                # The function would run outside the window, and nothing would say so (I7).
                raise Fault("R303", "internal error: the pure-call window did not open")
            try:
                result = fn(*args, **kwargs)
            except KeyboardInterrupt:
                raise
            except BaseException as error:  # SystemExit too: Python code cannot end Portun
                error_text = _error_text(error)
        finally:
            try:
                if tokens:
                    _STATE.reset(tokens[0])
            finally:
                try:
                    count.close()
                finally:
                    if state.refused:
                        # A refused listing leaves the import system's directory cache empty.
                        importlib.invalidate_caches()
        if state.events:
            raise WindowViolation(list(state.events))
        if error_text is not None:
            raise PythonError(error_text)
        return result  # type: ignore[no-any-return]
