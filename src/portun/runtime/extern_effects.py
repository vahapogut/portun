"""Observed CPython effects of Python externs (ADR-0123 through ADR-0125).

This is a mistake detector. Native code and existing descriptors can perform
I/O without an audit event. No claim about a remote operation follows from
observing a socket.
"""

from __future__ import annotations

import os
import platform
import socket
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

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
        "os.mknod",
        "os.mkfifo",
        "shutil.rmtree",
    }
)
_NETWORK = frozenset(
    {
        "socket.connect",
        "socket.bind",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.gethostbyname_ex",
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
        "_winapi.CreateProcess",
    }
)
HINTS = {
    "files": "declare file changes with @sink(local)",
    "network": "use @read_only for a query or @sink(external) to send data or make changes",
    "process": "declare process execution with @sink(dangerous)",
}
_ALLOWED = {
    "plain": frozenset(),
    "read": frozenset({"network"}),
    "local": frozenset({"files"}),
    "external": frozenset({"files", "network"}),
    "public": frozenset({"files", "network"}),
    "dangerous": frozenset(HINTS),
}


class Violation(Exception):
    """Delivered on the interpreter thread even if the extern caught PermissionError."""


@dataclass(eq=False, slots=True)
class Window:
    allowed: frozenset[str]
    effects: set[str] = field(default_factory=set)
    blocked: str | None = None
    closed: bool = False


# Like the pure audit hook, these registrations are process-wide. An empty
# Context must not drop thread ownership. Unowned workers get the intersection.
_local = threading.local()
_lock = threading.RLock()
_active: set[Window] = set()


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
    if event in _FILES:
        return "files"
    if event == "sqlite3.connect":
        path = os.fsdecode(args[0])
        if path == ":memory:" or (
            path.startswith("file:") and parse_qs(path.partition("?")[2]).get("mode") == ["ro"]
        ):
            return None
        return "files"
    if event in _PROCESS:
        return "process"
    if event in _NETWORK:
        if sys.platform == "win32" and event in ("socket.bind", "socket.connect"):
            # Windows implements socketpair with loopback sockets for asyncio.
            # Match the library function itself, never a host name or a port.
            frame = sys._getframe(2)
            pair = getattr(socket.socketpair, "__code__", None)
            while frame:
                if frame.f_code is pair:
                    return None
                frame = frame.f_back
        return "network"
    return None


def _infrastructure(thread: object) -> bool:
    target = getattr(thread, "_target", None)
    return getattr(target, "__module__", "") in {
        "portun.runtime.approval_command",
        "portun.runtime.httpclient",
        "portun.runtime.mcp",
    }


def _hook(event: str, args: tuple[Any, ...]) -> None:
    owners = getattr(_local, "owners", ())
    if not owners and not _active:
        return
    effect = _classify(event, args)
    if effect is None:
        return
    if not owners and _infrastructure(threading.current_thread()):
        return
    with _lock:
        refused = False
        for window in owners or _active:
            if window.closed:
                refused = True
            else:
                window.effects.add(effect)
                if effect not in window.allowed:
                    window.blocked = window.blocked or effect
                    refused = True
        if refused:
            raise PermissionError(f"blocked extern effect: {effect}")


def inherit(fn: Callable[..., Any], *, job: bool = False) -> Callable[..., Any]:
    """Bind the owner at thread start or pool submission, including delayed work."""
    owners = getattr(_local, "owners", ())
    if not owners and _active:
        if not job and _infrastructure(getattr(fn, "__self__", None)):
            return fn
        with _lock:
            owners = tuple(_active)
    # A pool worker may outlive the call that created it. Even an unowned
    # submission must temporarily replace that worker's inherited window.
    if not owners and not job:
        return fn

    def owned(*args: Any, **kwargs: Any) -> Any:
        previous = getattr(_local, "owners", ())
        _local.owners = owners
        try:
            return fn(*args, **kwargs)
        finally:
            _local.owners = previous

    return owned


def _guard_proactor(method: Callable[..., Any], event: str) -> Callable[..., Any]:
    """Windows IOCP uses native ConnectEx/WSASendTo without socket audit events."""

    def guarded(*args: Any, **kwargs: Any) -> Any:
        _hook(event, ())
        return method(*args, **kwargs)

    return guarded


def install() -> None:
    """Install once under the pure window's installation lock."""
    if sys.platform == "win32":
        from asyncio.windows_events import IocpProactor

        for name in ("connect", "sendto"):
            method = getattr(IocpProactor, name)
            setattr(IocpProactor, name, _guard_proactor(method, "socket." + name))
    submit = ThreadPoolExecutor.submit

    def submit_owned(
        pool: ThreadPoolExecutor, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Any:
        return submit(pool, inherit(fn, job=True), *args, **kwargs)

    ThreadPoolExecutor.submit = submit_owned  # type: ignore[method-assign]
    sys.addaudithook(_hook)


@contextmanager
def observe(info: ExternInfo) -> Iterator[Window]:
    """Keep conversion and property access under the same limits as the call."""
    sandbox._install()
    # Cache platform probes (ver on Windows, uname on some Unix systems)
    # before an SDK asks for its user-agent string within the call.
    platform.platform()
    kind = info.sink.kind.value if info.sink else "read" if info.read_only else "plain"
    window = Window(_ALLOWED[kind])
    previous = getattr(_local, "owners", ())
    sandbox._enter()
    try:
        with _lock:
            _active.add(window)
            _local.owners = (*previous, window)
        yield window
    finally:
        with _lock:
            window.closed = True
            _active.discard(window)
            _local.owners = previous
        sandbox._leave()
        if window.blocked:
            raise Violation(window.blocked) from None
