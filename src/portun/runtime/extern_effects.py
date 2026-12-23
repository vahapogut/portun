"""Observed CPython effects of Python externs (ADR-0123 through ADR-0128).

This is a mistake detector. Native code and existing descriptors can perform
I/O without an audit event. No claim about a remote operation follows from
observing a socket.
"""

from __future__ import annotations

import functools
import gc
import importlib
import os
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import FrameType
from typing import Any
from urllib.parse import parse_qs
from weakref import WeakValueDictionary

from portun.declarations import ExternInfo
from portun.runtime import sandbox

_FILES = frozenset(
    {
        "tempfile.mkstemp",
        "tempfile.mkdtemp",
        "os.remove",
        "os.rename",
        "os.mkdir",
        "os.rmdir",
        "os.chmod",
        "os.chown",
        "os.truncate",
        "os.link",
        "os.symlink",
        "os.utime",
        "os.setxattr",
        "os.removexattr",
        "os.chflags",
        "os.mkfifo",
        "os.mknod",
        "shutil.rmtree",
        # shutil.copy2 and pathlib copy with one system call since Python 3.12 (ADR-0127).
        "_winapi.CopyFile2",
        "_winapi.CreateJunction",
        "winreg.CreateKey",
        "winreg.DeleteKey",
        "winreg.DeleteValue",
        "winreg.LoadKey",
        "winreg.SaveKey",
        "winreg.SetValue",
    }
)
_NETWORK = frozenset(
    {
        "socket.connect",
        "socket.bind",
        "socket.send",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.gethostbyname_ex",
        # Named pipes: multiprocessing reaches other programs over them (ADR-0127).
        "_winapi.CreateFile",
        "_winapi.CreateNamedPipe",
    }
)
_PROCESS = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.spawn",
        "os.posix_spawn",
        "os.startfile",
        "os.startfile/2",
        "os.fork",
        "os.forkpty",
        "os.kill",
        "os.killpg",
        "signal.pidfd_send_signal",
        "_posixsubprocess.fork_exec",
        "_winapi.CreateProcess",
        "_winapi.TerminateProcess",
    }
)
_ALLOWED = {
    "plain": frozenset(),
    "read": frozenset({"network"}),
    "local": frozenset({"files"}),
    "external": frozenset({"files", "network"}),
    "public": frozenset({"files", "network"}),
    "dangerous": frozenset({"files", "network", "process"}),
}


def hints(info: ExternInfo, violation: Violation) -> list[str]:
    """What to do about a blocked effect."""
    found = [_declare(info, violation.effect)]
    if violation.event in ("sqlite3.connect", "dbm.open"):
        found.insert(
            0,
            "opening a database counts as a file change: to only read it, use "
            'sqlite3.connect("file:shop.db?mode=ro", uri=True), or flag="r" with shelve and dbm',
        )
    return found


def _declare(info: ExternInfo, effect: str) -> str:
    """How to declare ``effect``. ``@read_only`` and a sink exclude each other (``E218``), so
    the advice depends on what the function declares already."""
    declared = f"@sink({info.sink.kind.value})" if info.sink else "@read_only"
    plain = info.sink is None and not info.read_only
    if effect == "process":
        instead = "" if plain else f" instead of {declared}"
        return f"declare process execution with @sink(dangerous){instead}"
    if effect == "files":
        if plain:
            return "declare file changes with @sink(local)"
        return (
            "a query cannot also change files: return the data and write it in a function "
            "of its own, declared @sink(local)"
        )
    if plain:
        return "use @read_only for a query or @sink(external) to send data or make changes"
    return (
        "declare @sink(external) instead if it sends data or makes changes, or move the "
        "query to a function of its own, declared @read_only"
    )


class Violation(Exception):
    """Delivered on the interpreter thread even if the extern caught PermissionError."""

    def __init__(self, effect: str, event: str) -> None:
        super().__init__(effect)
        self.effect = effect
        self.event = event


@dataclass(eq=False, slots=True)
class Window:
    """A running call. Its threads keep it after it ends: then it is ``closed``."""

    name: str
    allowed: frozenset[str]
    effects: set[str] = field(default_factory=set)
    blocked: tuple[str, str] | None = None  # the first effect and its event
    closed: bool = False


# What Python does for itself is no effect of the function that needs it (ADR-0127): on Windows
# a socket pair and a pipe connect the process to itself, an event loop wakes itself over such
# a pair, the first search for the temporary folder writes a test file, find_library() runs
# ldconfig, and a process of its own removes forgotten shared memory. The platform module runs
# uname, file or ver, and IDLE sends what a function prints to its window (ADR-0128).
_PYTHON_ITSELF = (
    ("socket", "socketpair"),
    ("multiprocessing.connection", "Pipe"),
    ("asyncio.windows_utils", "pipe"),
    ("asyncio.selector_events", "BaseSelectorEventLoop", "_write_to_self"),
    ("asyncio.proactor_events", "BaseProactorEventLoop", "_write_to_self"),
    ("tempfile", "_get_default_tempdir"),
    ("ctypes.util", "find_library"),
    ("platform", "_Processor"),
    ("platform", "_syscmd_file"),
    ("platform", "_syscmd_ver"),
    ("idlelib.rpc", "SocketIO", "putmessage"),
    ("multiprocessing.resource_tracker", "ResourceTracker"),
)
# Any line may be the one that opens, renames or removes a log file (ADR-0128).
_LOG_FILE = ("logging", "Handler", "handle")

# The garbage collector runs in whatever call needs memory at that moment. An object that it
# releases may still remove its files and end its processes (ADR-0128).
_CLEAN_UP = frozenset(
    {
        "os.remove",
        "os.rmdir",
        "os.chmod",  # Windows removes a read-only file only after a chmod
        "os.chflags",
        "shutil.rmtree",
        "os.kill",
        "os.killpg",
        "signal.pidfd_send_signal",
        "_winapi.TerminateProcess",
    }
)

# Like the pure audit hook, these registrations are process-wide. An empty
# Context must not drop thread ownership. An event loop runs a task in the
# context of the call that created it.
_local = threading.local()
_context: ContextVar[tuple[Window, ...]] = ContextVar("portun_extern_calls", default=())
_lock = threading.RLock()
_active: set[Window] = set()
# The sockets that socketpair() made, by id: both ends of a pair are in this process.
_pairs: WeakValueDictionary[int, Any] = WeakValueDictionary()


def _find(module: str, *path: str) -> Any:
    found: Any = sys.modules.get(module)
    for name in path:
        found = getattr(found, name, None)
    return getattr(found, "__wrapped__", found)


@functools.lru_cache
def _codes(*helpers: Any) -> dict[int, Any]:
    members = [m for h in helpers for m in (vars(h).values() if isinstance(h, type) else (h,))]
    return {id(code): code for m in members if (code := getattr(m, "__code__", None))}


def _python_itself(effect: str) -> bool:
    """Whether one of these is running: matched by its code, never by a name or a path."""
    helpers = (*_PYTHON_ITSELF, _LOG_FILE) if effect == "files" else _PYTHON_ITSELF
    codes = _codes(*(_find(*helper) for helper in helpers))
    frame: FrameType | None = sys._getframe(1)
    while frame:
        if id(frame.f_code) in codes:
            return True
        frame = frame.f_back
    return False


def _over_connection(event: str, args: tuple[Any, ...]) -> bool:
    """Whether the data can only go to the peer that the socket has already."""
    return event == "socket.send" or (event == "socket.sendmsg" and not args[1])


def _classify(event: str, args: tuple[Any, ...]) -> str | None:
    if event == "open":
        if not args or isinstance(args[0], int) or not sandbox._writes(args):
            return None
        path = args[0]
        if isinstance(path, (str, bytes)) and os.path.normcase(
            os.fsdecode(path)
        ) == os.path.normcase(os.devnull):
            return None
        return "files"
    if event == "os.mkdir" and args[2:] == (-1,) and os.path.isdir(args[0]):
        return None  # the folder exists: os.makedirs(path, exist_ok=True) changes nothing
    if event == "os.truncate" and isinstance(args[0], int):
        return None  # an open file, or shared memory, which gets its size this way
    if event in _FILES:
        return "files"
    if event == "sqlite3.connect":
        name, _, options = os.fsdecode(args[0]).partition("?")
        if name in (":memory:", "file::memory:") or (
            name.startswith("file:") and parse_qs(options).get("mode") in (["ro"], ["memory"])
        ):
            return None
        return "files"
    if event == "dbm.open":
        return "files" if args[1:] and not str(args[1]).startswith("r") else None
    if event in _PROCESS:
        signals = ("os.kill", "os.killpg", "signal.pidfd_send_signal")
        if event in signals and args[1:2] == (0,) and sys.platform != "win32":
            return None  # signal 0 only asks whether the process exists
        return "process"
    if event not in _NETWORK:
        return None
    if _over_connection(event, args) and any(id(arg) in _pairs for arg in args[:2]):
        return None  # to the other end of a socket pair
    return "network"


def _owners() -> tuple[Window, ...]:
    """The calls that this thread works for or, when they have ended, this task."""
    thread: tuple[Window, ...] = getattr(_local, "owners", ())
    if any(not window.closed for window in thread):
        return thread
    return _context.get() or thread


@contextmanager
def _working_for(owners: tuple[Window, ...]) -> Iterator[None]:
    previous = getattr(_local, "owners", ())
    _local.owners = owners
    token = _context.set(owners)
    try:
        yield
    finally:
        _context.reset(token)
        _local.owners = previous


def _hook(event: str, args: tuple[Any, ...]) -> None:
    owners = _owners()
    if not owners:
        return  # a thread of Portun, or of the program that runs it
    effect = _classify(event, args)
    if effect is None:
        return
    collecting = getattr(_local, "collecting", False)
    if collecting:
        if event in _CLEAN_UP:
            return
    elif all(not w.closed and effect in w.effects and effect in w.allowed for w in owners):
        return  # permitted and recorded before
    if _python_itself(effect):
        return
    with _lock:
        current = [] if collecting else [window for window in owners if not window.closed]
        # Work that outlived its call, or that an import started, may do what its call
        # declared if the running calls declare it as well (ADR-0126). It is not their act.
        left_over = not current
        if left_over and _over_connection(event, args):
            return  # a heartbeat keeps the connection that it has
        current = current or [*_active]
        lacking = [w for w in (*owners, *current) if effect not in w.allowed]
        for window in current:
            if not left_over or not lacking:
                window.effects.add(effect)
            if not left_over and effect not in window.allowed:
                window.blocked = window.blocked or (effect, event)
        if not lacking:
            return
        text = f"blocked extern effect: {effect}"
        if left_over:
            who = "the garbage collector" if collecting else "a background thread"
            text += f" ({who} may do only what {lacking[0].name}() declares)"
        raise PermissionError(text)


def _collection(phase: str, info: dict[str, int]) -> None:
    _local.collecting = phase == "start"


def inherit(fn: Callable[..., Any], *, job: bool = False) -> Callable[..., Any]:
    """Bind the owner at thread start or pool submission, including delayed work."""
    owners = _owners()
    # A pool worker may outlive the call that created it. Even an unowned
    # submission must temporarily replace that worker's inherited window.
    if not owners and not job:
        return fn

    def owned(*args: Any, **kwargs: Any) -> Any:
        with _working_for(owners):
            return fn(*args, **kwargs)

    return owned


def _report(method: Callable[..., Any], event: str) -> Callable[..., Any]:
    """Raise ``event`` for a function that has none of its own."""

    @functools.wraps(method)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        _hook(event, args)
        return method(*args, **kwargs)

    return guarded


def install() -> None:
    """Install once under the pure window's installation lock."""
    import signal
    import socket
    import ssl

    # Python raises no event for a request over a connection that is already open (ADR-0127).
    silent: list[tuple[Any, str, str]] = [
        (socket.socket, "send", "socket.send"),
        (socket.socket, "sendall", "socket.send"),
        (socket.socket, "sendfile", "socket.send"),
        (ssl.SSLSocket, "send", "socket.send"),
        (ssl.SSLSocket, "write", "socket.send"),
    ]
    if sys.platform == "win32":
        from asyncio.windows_events import IocpProactor

        # IOCP uses native ConnectEx, CreateFile, WSASend, WSASendTo and TransmitFile.
        silent += [
            (IocpProactor, "connect", "socket.connect"),
            (IocpProactor, "connect_pipe", "socket.connect"),
            (IocpProactor, "send", "socket.send"),
            (IocpProactor, "sendfile", "socket.send"),
            (IocpProactor, "sendto", "socket.sendto"),
        ]
    else:
        import _posixsubprocess

        # multiprocessing starts its workers with fork_exec: an event only since Python 3.14.
        silent += [
            (_posixsubprocess, "fork_exec", "_posixsubprocess.fork_exec"),
            (os, "mkfifo", "os.mkfifo"),
            (os, "mknod", "os.mknod"),
            (signal, "pidfd_send_signal", "signal.pidfd_send_signal"),
        ]
        for name in ("dbm.gnu", "dbm.ndbm"):
            with suppress(ImportError):  # C libraries that Python may lack: they open the file
                silent.append((importlib.import_module(name), "open", "dbm.open"))
    for owner, name, event in silent:
        if hasattr(owner, name):
            setattr(owner, name, _report(getattr(owner, name), event))
    pair = socket.socketpair

    @functools.wraps(pair)
    def remembered_pair(*args: Any, **kwargs: Any) -> Any:
        ends = pair(*args, **kwargs)
        _pairs.update((id(end), end) for end in ends)
        return ends

    socket.socketpair = remembered_pair
    submit = ThreadPoolExecutor.submit

    def submit_owned(
        pool: ThreadPoolExecutor, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Any:
        return submit(pool, inherit(fn, job=True), *args, **kwargs)

    ThreadPoolExecutor.submit = submit_owned  # type: ignore[assignment, method-assign]
    gc.callbacks.append(_collection)
    sys.addaudithook(_hook)


@contextmanager
def importing(module: str) -> Iterator[None]:
    """Import an extern module. The import itself is not limited (ADR-0124), but a thread that
    it starts works for the functions of the module (ADR-0126). A program that an extern runs
    keeps the limits of that extern."""
    sandbox._install()
    window = Window(module, _ALLOWED["dangerous"])
    try:
        with _working_for((*_owners(), window)):
            yield
    finally:
        window.closed = True


@contextmanager
def observe(info: ExternInfo) -> Iterator[Window]:
    """Keep conversion and property access under the same limits as the call."""
    sandbox._install()
    kind = info.sink.kind.value if info.sink else "read" if info.read_only else "plain"
    window = Window(info.name, _ALLOWED[kind])
    sandbox._enter()
    with _lock:
        _active.add(window)
    try:
        with _working_for((*_owners(), window)):
            yield window
    finally:
        with _lock:
            window.closed = True
            _active.discard(window)
        sandbox._leave()
        if window.blocked:
            raise Violation(*window.blocked) from None
