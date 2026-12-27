"""Observed CPython effects of Python externs (ADR-0123 through ADR-0130).

What a call may do follows from its declaration. :mod:`portun.runtime.judge` judges what it
does, and :mod:`portun.runtime.relay` tells it. This is a mistake detector: native code and
descriptors that are open already can perform I/O without an audit event.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Generator
from contextlib import suppress
from typing import Any

from portun.declarations import ExternInfo
from portun.runtime import judge, relay, sandbox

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


# The Windows event loop uses native ConnectEx, CreateFile, WSASend, WSASendTo and TransmitFile,
# which raise no event (ADR-0127). Portun does not load asyncio for the program (ADR-0129).
_EVENT_LOOP = "asyncio.windows_events"
_IOCP = (
    ("connect", "socket.connect"),
    ("connect_pipe", "socket.connect"),
    ("send", "socket.send"),
    ("sendfile", "socket.send"),
    ("sendto", "socket.sendto"),
)


def _begin() -> None:
    """Before a call: everything is in place, also for what the program has loaded since the
    last one. A call may use that before its first event."""
    sandbox._install()
    relay.catch_up(wait=True)


# The modules in which Python defines the functions below that another module hands on.
_HOMES = frozenset({"posix", "_signal", "_gdbm", "_dbm", "socket"})


def _replace(owner: Any, name: str, kind: str, event: str | None = None) -> None:
    """Put a stand-in of `relay` in the place of a function, and wherever else Python looks for
    that function. It pickles one, such as a job for a pool of processes, by the module and
    the name that the function says it has, and refuses if it does not find the same one
    there. ``os.supports_dir_fd`` holds the functions that take a folder that is open."""
    found = getattr(owner, name, None)
    relay.put(owner, name, kind, event)
    stand_in = getattr(owner, name, None)
    home = getattr(found, "__module__", None)
    if home in _HOMES:
        own = getattr(found, "__qualname__", name)
        if getattr(sys.modules.get(home), own, None) is found:
            setattr(sys.modules[home], own, stand_in)
    if owner is os and found in os.supports_dir_fd:
        os.supports_dir_fd.add(stand_in)


def install() -> None:
    """Name the functions that raise no event of their own, once under the pure window's
    installation lock. The stand-ins that tell of them are those of `relay`."""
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
    if not judge.WINDOWS:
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
        _replace(owner, name, "report", event)
    _replace(socket, "socketpair", "pair")
    if judge.WINDOWS:
        for name, event in _IOCP:
            relay.put_later(_EVENT_LOOP, "IocpProactor", name, "report", event)


# Whoever opens one of these two blocks does it with ``__next__`` inside a ``try`` whose
# ``finally`` closes it, and with no call in between. Python raises Ctrl-C where a call returns
# or a function begins, and none where it closes a block (ADR-0129). A ``with`` statement would
# drop the block when Ctrl-C comes while it opens or closes, and ``contextlib`` asks for ``next``:
# under a double there that calls nothing nobody would judge the call (I7).


def importing(module: str) -> Generator[None]:
    """Import an extern module. The import itself is not limited (ADR-0124), but a thread that
    it starts works for the functions of the module (ADR-0126). A program that an extern runs
    keeps the limits of that extern."""
    _begin()
    window = judge.Window(module, _ALLOWED["dangerous"])
    work = relay.working(judge.inside(window))
    ended = judge.ended
    try:
        work.__next__()
        yield
    finally:
        ended[0] += 1
        window.closed = ended[0]
        work.close()


def observe(info: ExternInfo) -> Generator[Any]:
    """Keep conversion and property access under the same limits as the call. Whoever closes
    the block looks at the window for a forbidden effect (``blocked``) and stops the call.

    Ctrl-C may arrive between any two steps of this block. Every step that opened something
    is undone, whatever happens to the others: a window that stayed open would turn what
    later calls leave behind into work of this call."""
    _begin()
    kind = info.sink.kind.value if info.sink else "read" if info.read_only else "plain"
    window = judge.Window(info.name, _ALLOWED[kind])
    work = relay.working(judge.inside(window))
    count = sandbox._counting()
    going_on, this, ended = judge.active, {window}, judge.ended
    try:
        count.__next__()
        going_on |= this
        work.__next__()
        yield window
    finally:
        try:
            work.close()
        finally:
            going_on -= this
            ended[0] += 1
            window.closed = ended[0]  # what comes too late for it is judged again (`judge`)
            count.close()
