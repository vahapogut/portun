"""Extern effect contracts. All network activity stays on loopback."""

import _thread
import array
import asyncio
import contextvars
import dbm
import functools
import gc
import http.client
import importlib.util
import inspect
import io
import itertools
import json
import logging
import multiprocessing.resource_tracker
import os
import platform
import queue
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext, suppress
from logging.handlers import (
    DatagramHandler,
    RotatingFileHandler,
    TimedRotatingFileHandler,
    WatchedFileHandler,
)
from multiprocessing.connection import Client, Listener
from pathlib import Path, PurePath
from types import FunctionType, ModuleType
from unittest import mock

import pytest

from portun.driver import check_source, run_source
from portun.errors import PortunSecurityError
from portun.runtime import extern_effects, relay
from portun.runtime.approval import Scripted
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source
from portun.testing import run_plan, run_unchecked
from portun.testrunner import run_tests, services_for_tests

PLAIN = 'extern python "shop":\n    def task()\n'
READ = PLAIN.replace("def task", "@read_only\n    def task")
LOCAL = PLAIN.replace("def task", "@sink(local)\n    def task")
TITLE = "extern function did more than its declaration allows"
ADVICE = {
    (PLAIN, "files"): "declare file changes with @sink(local)",
    (PLAIN, "network"): (
        "use @read_only for a query or @sink(external) to send data or make changes"
    ),
    (PLAIN, "process"): "declare process execution with @sink(dangerous)",
    (READ, "files"): (
        "a query cannot also change files: return the data and write it in a function "
        "of its own, declared @sink(local)"
    ),
    (READ, "process"): "declare process execution with @sink(dangerous) instead of @read_only",
    (LOCAL, "network"): (
        "declare @sink(external) instead if it sends data or makes changes, or move the "
        "query to a function of its own, declared @read_only"
    ),
    (LOCAL, "process"): "declare process execution with @sink(dangerous) instead of @sink(local)",
}

DATABASE = (
    "opening a database counts as a file change: to only read it, use "
    'sqlite3.connect("file:shop.db?mode=ro", uri=True), or flag="r" with shelve and dbm'
)


class Shop:
    def __init__(self, action):
        self.action = action

    def resolve(self, module, name):
        return self.action


def execute(action, header=PLAIN, audit=None):
    services = Services(externs=Shop(action))
    if audit is not None:
        services.audit = audit
    return run_source(Source(header + "task()\n"), services=services)


def blocked(result, effect, header=PLAIN, first=()):
    assert isinstance(result.error, PortunSecurityError), result.diagnostics
    [diag] = result.diagnostics
    assert (diag.code, diag.message, diag.label, diag.help) == (
        "S027",
        TITLE,
        f"task() attempted a forbidden effect: {effect}",
        [*first, ADVICE[header, effect]],
    )


@pytest.mark.parametrize(
    "method",
    [
        "write",
        "caught",
        "fd",
        "remove",
        "truncate",
        "rename",
        "folder",
        "temp",
        "zip",
        "sqlite",
        "context",
        "thread",
        "pool",
        "existing",
        "property",
        "readonly",
    ],
)
def test_mutation(tmp_path, method):
    target = tmp_path / "original"
    target.write_text("before")
    new = tmp_path / "new"

    def write():
        new.write_text("after")

    def swallow():
        with suppress(PermissionError):
            write()

    class Result:
        @property
        def value(self):
            write()
            return "after"

    with ThreadPoolExecutor(1) as pool:
        pool.submit(int).result()

        def action():
            if method == "caught":
                swallow()
            elif method == "fd":
                os.close(os.open(new, os.O_WRONLY | os.O_CREAT))
            elif method == "remove":
                target.unlink()
            elif method == "truncate":
                os.truncate(target, 0)
            elif method == "rename":
                target.rename(new)
            elif method == "folder":
                new.mkdir()
            elif method == "temp":
                os.close(tempfile.mkstemp(dir=tmp_path)[0])
            elif method == "zip":
                zipfile.ZipFile(new, "w").close()
            elif method == "sqlite":
                sqlite3.connect(new).close()
            elif method == "context":
                contextvars.Context().run(swallow)
            elif method == "thread":
                t = threading.Thread(target=swallow)
                t.start()
                t.join()
            elif method == "pool":
                with ThreadPoolExecutor(1) as fresh:
                    fresh.submit(swallow).result()
            elif method == "existing":
                pool.submit(swallow).result()
            elif method == "property":
                return Result()
            else:
                write()
            return None

        header = READ if method == "readonly" else PLAIN
        if method == "property":
            header = "record Result:\n    value: str\n" + PLAIN.replace(
                "def task()", "@source(untrusted, public)\n    def task() -> Result"
            )
        first = [DATABASE] if method == "sqlite" else []
        blocked(execute(action, header), "files", READ if method == "readonly" else PLAIN, first)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_text() == "before"


@pytest.mark.parametrize("header", [PLAIN, LOCAL, READ])
@pytest.mark.parametrize("system", [False, True])
def test_process(tmp_path, header, system):
    path = tmp_path / "effect"

    def action():
        if system:
            os.system(f'echo test > "{path}"')  # noqa: S605 - deliberate audit probe
        else:
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import pathlib,sys;pathlib.Path(sys.argv[1]).touch()",
                    str(path),
                ],
                check=True,
            )

    blocked(execute(action, header), "process", header)
    assert not path.exists()


@pytest.mark.parametrize("header", [PLAIN, LOCAL])
@pytest.mark.parametrize("method", ["connect", "async", "dns", "bind", "udp"])
def test_network(header, method):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = listener.getsockname()

        async def connect():
            _, writer = await asyncio.open_connection(*address)
            writer.close()
            await writer.wait_closed()

        def action():
            if method == "dns":
                socket.getaddrinfo("localhost", 80)
            elif method == "async":
                asyncio.run(connect())
            elif method == "bind":
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
            elif method == "udp":
                with socket.socket(type=socket.SOCK_DGRAM) as sock:
                    sock.sendto(b"x", address)
            else:
                socket.create_connection(address).close()

        blocked(execute(action, header), "network", header)
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_reads(tmp_path, monkeypatch):
    db = tmp_path / "demo.db"
    sqlite3.connect(db).close()
    (tmp_path / "portun_test_dynamic.py").write_text("x=1")
    sys.path.insert(0, str(tmp_path))
    with (tmp_path / "open").open("w") as stream:

        def action():
            __import__("portun_test_dynamic")
            stream.write("ok")
            os.ftruncate(stream.fileno(), 0)  # shared memory gets its size this way
            db.read_bytes()
            sqlite3.connect(db.as_uri() + "?mode=ro", uri=True).close()
            sqlite3.connect(":memory:").close()
            for nothing in (
                os.devnull,
                os.fsencode(os.devnull),
                *["NUL"] * (sys.platform == "win32"),
            ):
                with open(nothing, "w") as sink:
                    sink.write("ok")
            platform.platform()
            asyncio.run(asyncio.sleep(0))
            sys.audit("library.custom")

        # Python's own default, whatever PYTHONDONTWRITEBYTECODE says where the tests run.
        monkeypatch.setattr(sys, "dont_write_bytecode", False)
        assert execute(action).ok
    assert not (tmp_path / "__pycache__").exists()


@pytest.mark.parametrize("kind", ["object", "text"])
@pytest.mark.parametrize("answer", ["always equal", "an error"])
def test_what_names_a_file_does_not_say_itself_that_it_is_the_null_device(tmp_path, kind, answer):
    """Writing to the null device changes nothing. Whether a file is that one, Portun finds
    out by itself: `io.FileIO` tells the hook of the object that the program gave it, and such
    an object may compare in a way of its own, as the arrays of some libraries do."""

    class Own:
        def __eq__(self, other):
            if answer == "an error":
                raise ValueError("this object cannot be compared")
            return True

        __hash__ = None

        def lower(self):
            return os.devnull

    class Named(Own):
        def __fspath__(self):
            return str(tmp_path / "made.txt")

    class Text(Own, str):
        __slots__ = ()

    named = Named() if kind == "object" else Text(tmp_path / "made.txt")

    def action():
        with io.FileIO(named, "w") as out:
            out.write(b"x")

    blocked(execute(action), "files")
    assert not (tmp_path / "made.txt").exists()
    assert execute(action, LOCAL).ok
    assert (tmp_path / "made.txt").read_bytes() == b"x"


@pytest.mark.parametrize(
    "flag",
    ["O_WRONLY", "O_RDWR", "O_APPEND", "O_CREAT", "O_TRUNC", "O_EXCL", "O_TEMPORARY"],
)
def test_a_file_that_is_opened_with_any_flag_that_may_change_it_counts(tmp_path, flag):
    """One flag is enough: `O_CREAT` alone makes a file and `O_TEMPORARY` of Windows removes the
    file when it is closed, both for a descriptor that only reads."""
    if not hasattr(os, flag):
        pytest.skip("Windows only")
    there = tmp_path / "there.txt"
    there.write_text("before")
    for path in (there, tmp_path / "new.txt"):
        blocked(execute(lambda path=path: os.close(os.open(path, getattr(os, flag)))), "files")
    assert [(path.name, path.read_text()) for path in tmp_path.iterdir()] == [
        ("there.txt", "before")
    ]


@pytest.mark.parametrize("mode", ["r", "rb", "w", "wb", "a", "x", "r+", "rb+", None])
def test_the_mode_of_a_file_counts_without_any_flags(mode):
    """A library in C tells Python's hooks of a file that it opens, and may know no flags. Where
    it tells no mode either, only the flags count."""
    result = execute(lambda: sys.audit("open", "made.txt", mode, 0))
    if mode in ("r", "rb", None):
        assert result.ok
    else:
        blocked(result, "files")


def test_flags_that_are_no_number_count_as_a_change():
    """Nobody can say what such an event means, so it is no reading."""
    blocked(execute(lambda: sys.audit("open", "made.txt", None, "unknown")), "files")


def test_a_file_that_only_the_mode_describes_counts(tmp_path):
    """Code in C that opens a file by its name tells the hook the mode and no flags: `ssl` opens
    the log of the session keys of a context that way, to append to it."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    keys = tmp_path / "keys.log"
    blocked(execute(lambda: setattr(context, "keylog_filename", str(keys))), "files")
    assert not keys.exists()  # some builds of Python for Windows end where it is allowed


def test_calls_that_change_nothing(tmp_path):
    async def over_the_loop():
        here, there = socket.socketpair()
        with here, there:
            here.setblocking(False)
            there.setblocking(False)
            await asyncio.get_running_loop().sock_sendall(here, b"x")
            assert await asyncio.get_running_loop().sock_recv(there, 1) == b"x"

    def action():
        os.makedirs(tmp_path, exist_ok=True)
        tmp_path.mkdir(exist_ok=True)
        sqlite3.connect("file::memory:?cache=shared", uri=True).close()
        sqlite3.connect("file:name?mode=memory", uri=True).close()
        if sys.platform != "win32":
            os.kill(os.getpid(), 0)
        asyncio.run(asyncio.to_thread(int))  # the worker wakes the event loop with a socket
        ends = socket.socketpair()  # both are in this process
        for end in ends:
            end.send(b"x")
        for end in (*ends, *multiprocessing.Pipe()):
            end.close()
        asyncio.run(over_the_loop())

    assert execute(action).ok


def test_only_a_folder_that_exists_makes_mkdir_change_nothing(tmp_path):
    """A file is no such folder. A path below an open folder (`dir_fd`, on Linux and macOS) is
    not looked up from here, so the folder of that name beside the program does not count."""
    there = tmp_path / "there"
    there.touch()
    blocked(execute(there.mkdir), "files")
    blocked(execute(lambda: sys.audit("os.mkdir", str(tmp_path), 0o777, 5)), "files")
    assert execute(lambda: sys.audit("os.mkdir", str(tmp_path), 0o777, -1)).ok
    # Python itself lets no name with a zero character through to the system.
    blocked(execute(lambda: sys.audit("os.mkdir", "a\0b", 0o777, -1)), "files")


def test_a_socket_pair_in_a_program_of_its_own(tmp_path):
    """Both ends of a socket pair are in this process (ADR-0127). In a process of its own
    nothing but the first call can have put in place what remembers them."""
    module = """
import socket


def task():
    left, right = socket.socketpair()
    with left, right:
        left.send(b"x")
        right.recv(1)
"""
    (tmp_path / "tools.py").write_text(module)
    program = 'extern python "tools":\n    def task()\n\ntask()\nprint("done")\n'
    (tmp_path / "main.portun").write_text(program)
    done = subprocess.run(
        [sys.executable, "-m", "portun", "run", "main.portun"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stdout, done.stderr, done.returncode) == ("done\n", "", 0)


def test_what_python_does_for_itself():
    """The first search for the temporary folder writes a test file, `find_library` runs
    ldconfig, `platform` may run uname, file or ver, and on POSIX a process of Python's own
    removes forgotten shared memory. An event loop, here one that is older than Portun, wakes
    itself with a socket. Windows has two kinds of loop."""
    program = """
import asyncio, ctypes.util, multiprocessing, platform, tempfile, threading
from multiprocessing.shared_memory import SharedMemory

loops = [asyncio.new_event_loop(), asyncio.SelectorEventLoop()]
for loop in loops:
    threading.Thread(target=loop.run_forever, daemon=True).start()

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

def memory():
    block = SharedMemory(create=True, size=8)
    block.close()
    block.unlink()

def wake(loop):
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop).result(10)

actions = {
    "gettempdir": lambda: tempfile.gettempdir() and None,
    "find_library": lambda: ctypes.util.find_library("no such library"),
    "processor": lambda: [platform.processor()] and None,
    "platform": lambda: [platform.platform()] and None,
    "architecture": lambda: [platform.architecture()] and None,
    "win32_ver": lambda: [platform.win32_ver()] and None,
    "memory": memory,
    "lock": lambda: multiprocessing.get_context("spawn").Lock() and None,
    "loop": lambda: wake(loops[0]),
    "selector_loop": lambda: wake(loops[1]),
}

class Shop:
    def resolve(self, module, name):
        return actions[name]

for name in actions:
    text = f"extern python 'shop':\\n    def {name}()\\n{name}()"
    result = run_source(Source(text), services=Services(externs=Shop()))
    print(name, result.ok, *(d.label for d in result.diagnostics))
"""
    done = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    probes = ("processor", "platform", "architecture", "win32_ver")
    names = ("gettempdir", "find_library", *probes, "memory", "lock", "loop", "selector_loop")
    expected = [f"{name} True" for name in names]
    assert (done.stdout.splitlines(), done.returncode) == (expected, 0), done.stderr


def test_idle_shows_what_a_function_prints():
    """IDLE runs a program in a second process, which sends the output to the window."""
    rpc = pytest.importorskip("idlelib.rpc")
    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as window,
    ):
        console = rpc.SocketIO(client, debugging=False)
        assert execute(lambda: console.putmessage((1, ("OK", "text")))).ok
        assert window.recv(100)


@pytest.mark.parametrize("header", [PLAIN, READ])
@pytest.mark.parametrize(
    "kind",
    [
        "first",
        "full",
        "old",
        pytest.param("moved", marks=pytest.mark.skipif(os.name == "nt", reason="needs POSIX")),
    ],
)
def test_a_log_file_belongs_to_no_call(tmp_path, kind, header):
    """Any line may be the one that opens the log file or that starts a new one."""
    path = tmp_path / "app.log"
    handler = {
        "first": lambda: logging.FileHandler(path, delay=True),
        "full": lambda: RotatingFileHandler(path, maxBytes=1, backupCount=1),
        "old": lambda: TimedRotatingFileHandler(path, when="D", backupCount=1),
        "moved": lambda: WatchedFileHandler(path),
    }[kind]()
    log = logging.Logger("shop")
    log.addHandler(handler)
    with closing(handler):
        if kind != "first":
            log.warning("before")
        if kind == "old":
            handler.rolloverAt = 1_000_000  # in January 1970
        if kind == "moved":
            path.rename(tmp_path / "moved.log")
        assert execute(lambda: log.warning("line"), header).ok
    assert path.read_text() == "line\n"


def test_a_function_that_makes_a_log_file(tmp_path):
    path = tmp_path / "app.log"

    def action():
        logging.FileHandler(path)

    blocked(execute(action), "files")
    assert not path.exists()


def test_a_log_record_that_leaves_over_the_network():
    log = logging.Logger("shop")
    with closing(DatagramHandler("127.0.0.1", 9)) as handler:
        handler.handleError = lambda record: None
        log.addHandler(handler)
        blocked(execute(lambda: log.warning("line")), "network")


@pytest.mark.parametrize("method", ["copy", "copy2", "copytree", "move", "Path.copy"])
def test_copying(tmp_path, method):
    """Windows copies a file with one system call since Python 3.12, without an `open`."""
    new, target, folder, empty = (tmp_path / n for n in ("new", "target", "folder", "empty"))
    new.write_text("after")
    target.write_text("before")
    folder.mkdir()
    empty.mkdir()
    (folder / "inside").write_text("x")
    if method == "Path.copy" and not hasattr(new, "copy"):
        pytest.skip("pathlib copies since Python 3.14")

    def action():
        if method == "copytree":
            shutil.copytree(folder, empty, dirs_exist_ok=True)
        elif method == "move":
            shutil.move(new, empty)
        elif method == "Path.copy":
            new.copy(target)
        else:
            getattr(shutil, method)(new, target)

    blocked(execute(action), "files")
    assert (new.read_text(), target.read_text()) == ("after", "before")
    assert list(empty.iterdir()) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX")
def test_a_named_pipe(tmp_path):
    blocked(execute(lambda: os.mkfifo(tmp_path / "pipe")), "files")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_pipe_that_asyncio_makes_for_itself():
    """On Windows asyncio reads what a program of its own prints from a named pipe. Both ends
    are in this process."""
    from asyncio import windows_utils

    def action():
        for end in windows_utils.pipe():
            windows_utils.PipeHandle(end).close()

    assert execute(action).ok
    blocked(execute(lambda: sys.audit("_winapi.CreateNamedPipe", "any")), "network")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX")
def test_a_guarded_function_behind_another_name(tmp_path, monkeypatch):
    """The guard must not hide from `S019` what the function is."""
    (tmp_path / "pipes_module.py").write_text("from os import mkfifo\n")
    monkeypatch.delitem(sys.modules, "pipes_module", raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    text = """extern python "pipes_module":
    def mkfifo(path: str)

mkfifo("pipe")
"""
    services = Services(externs=PythonExterns([tmp_path]))
    result = run_source(Source(text), services=services)
    assert [d.code for d in result.diagnostics] == ["S019"]


DECLARED_DIRECTLY = {
    "mkfifo": """extern python "os":
    @sink(local)
    def mkfifo(path: trusted[str], mode: int)

mkfifo("PIPE", 384)
""",
    "pidfd_send_signal": """extern python "tools":
    @source(trusted, public)
    def own() -> int

extern python "signal":
    @sink(dangerous)
    def pidfd_send_signal(pidfd: trusted[int], signalnum: trusted[int])

pidfd_send_signal(own(), 0)
""",
}


@pytest.mark.parametrize("name", DECLARED_DIRECTLY)
def test_a_function_that_raises_no_event_is_declared_as_before(tmp_path, monkeypatch, name):
    """Portun puts a function of its own in the place of these. A program may declare them
    directly, and the declaration is compared with the function of Python (`S018`)."""
    from portun.runtime.approval import Scripted

    if not (hasattr(os, name) or hasattr(signal, name)):
        pytest.skip("not on this system")
    opened = []

    def own():
        opened.append(os.pidfd_open(os.getpid()))
        return opened[0]

    monkeypatch.setitem(sys.modules, "tools", types.SimpleNamespace(own=own))
    pipe = tmp_path / "pipe"
    text = DECLARED_DIRECTLY[name].replace("PIPE", pipe.as_posix())
    services = Services(externs=PythonExterns(), approvals=Scripted(lambda _: True))
    try:
        result = run_source(Source(text), services=services)
    finally:
        for descriptor in opened:
            os.close(descriptor)
    assert result.diagnostics == []
    assert (pipe.is_fifo(), len(opened)) == ((True, 0) if name == "mkfifo" else (False, 1))


WHAT_PYTHON_KNOWS = """
import os, pickle, signal, socket

PLACES = ((os, "mkfifo"), (os, "mknod"), (signal, "pidfd_send_signal"), (socket, "socketpair"))


def known():
    for owner, name in PLACES:
        found = getattr(owner, name, None)
        if found is not None:
            same = pickle.loads(pickle.dumps(found)) is found is getattr(owner, name)
            yield name, found.__module__, found.__name__, same, found in os.supports_dir_fd


def task():
    pass


before = [*known()]
print(*run())
print([*known()] == before, all(same for _, _, _, same, _ in before), len(before) > 0)
print(all(hasattr(getattr(owner, name, None), "stands_in") for owner, name in PLACES[-1:]))
"""


def test_what_python_knows_of_a_function_that_raises_no_event_stays_true(tmp_path):
    """Python pickles a function by the module and the name that it says it has, as a pool of
    processes does with a job, and looks whether it finds the same one there. The sets of `os`
    say which functions take a folder that is open. Both hold for the function that Portun
    puts in the place of one of Python (ADR-0129)."""
    assert said(SHOP + WHAT_PYTHON_KNOWS, tmp_path, timeout=60) == [
        "True",
        "True True True",
        "True",
    ]


@pytest.mark.parametrize("name", ["gnu", "ndbm"])
def test_a_database_that_a_c_library_writes(tmp_path, name):
    """`shelve` and `dbm` use these on Linux and macOS. They open the file themselves."""
    module = pytest.importorskip(f"dbm.{name}")
    path = str(tmp_path / "data")
    blocked(execute(lambda: module.open(path, "n").close()), "files", first=[DATABASE])
    assert list(tmp_path.iterdir()) == []
    assert execute(lambda: module.open(path, "c").close(), LOCAL).ok
    assert execute(lambda: module.open(path).close()).ok
    assert execute(lambda: module.open(path, "r").close()).ok


@pytest.mark.parametrize("header", [PLAIN, READ])
def test_a_database_that_is_only_read(tmp_path, header):
    """The usual way to open it may create or change the file. The advice says what to do."""
    path = tmp_path / "shop.db"
    stored = str(tmp_path / "stored")
    sqlite3.connect(path).close()
    dbm.open(stored, "c").close()
    result = execute(lambda: sqlite3.connect(path).close(), header)
    blocked(result, "files", header, first=[DATABASE])
    read = f"{path.as_uri()}?mode=ro"
    assert execute(lambda: sqlite3.connect(read, uri=True).close(), header).ok
    assert execute(lambda: dbm.open(stored, "r").close(), header).ok


@pytest.mark.parametrize(
    ("options", "reads"),
    [
        ("mode=ro", True),
        ("cache=private&mode=ro", True),
        ("mode=ro&vfs=any%20name", True),
        ("mode=ro#mode=rwc", True),
        ("mode=memory&cache=shared", True),
        ("", False),
        ("mode=rw", False),
        ("MODE=ro", False),
        ("mode=ro&mode=rwc", False),  # SQLite takes the last one
        ("mode=ro&%6dode=rwc", False),
        ("mode=ro&mode%00=rwc", False),
        ("#?mode=ro", False),  # nothing after the # counts
        ("cache=private#&mode=ro", False),
    ],
)
def test_a_database_is_only_read_if_sqlite_reads_its_name_that_way(options, reads):
    """SQLite takes the last `mode` of a name, reads escapes and stops at a `#`."""
    name = "file:shop.db" + (options if options.startswith("#") else "?" + options)
    for said in (name, name.encode(), name.replace("shop", "büro").encode(), PurePath(name)):
        result = execute(lambda database=said: sys.audit("sqlite3.connect", database))
        if reads:
            assert result.ok
        else:
            blocked(result, "files", first=[DATABASE])


@pytest.mark.parametrize(
    "name",
    ["shop.db?mode=ro", "FILE:shop.db?mode=ro", "?mode=memory", ":memory:?x", ":memory:#x"],
)
def test_sqlite_reads_options_only_in_a_name_that_begins_with_file(name):
    """Any other name is the name of a file as it stands, which SQLite makes."""
    assert execute(lambda: sys.audit("sqlite3.connect", ":memory:")).ok
    result = execute(lambda: sys.audit("sqlite3.connect", name))
    blocked(result, "files", first=[DATABASE])


def test_a_database_of_a_c_library_is_only_read_with_the_flag_for_it():
    """Portun tells the hook of these itself (`dbm.gnu`, `dbm.ndbm`), because Python does not."""
    for flags in ((), ("r",), ("ru",)):
        assert execute(lambda flags=flags: sys.audit("dbm.open", "stored", *flags)).ok
    for flag in ("c", "n", "w", "cr", None):
        result = execute(lambda flag=flag: sys.audit("dbm.open", "stored", flag))
        blocked(result, "files", first=[DATABASE])


def test_the_default_database(tmp_path):
    path = str(tmp_path / "data")
    result = execute(lambda: dbm.open(path, "c").close())
    assert [(d.code, d.label) for d in result.diagnostics] == [
        ("S027", "task() attempted a forbidden effect: files")
    ]
    assert list(tmp_path.iterdir()) == []
    assert execute(lambda: dbm.open(path, "c").close(), LOCAL).ok


@pytest.mark.parametrize("header", [PLAIN, READ, LOCAL])
@pytest.mark.parametrize("method", ["kill", "terminate", "pidfd"])
def test_ending_a_process(header, method):
    if method == "pidfd" and not (
        hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")
    ):
        pytest.skip("Linux")
    with subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    ) as child:

        def action():
            if method == "kill":
                os.kill(child.pid, signal.SIGTERM)
            elif method == "pidfd":
                descriptor = os.pidfd_open(child.pid)
                try:
                    signal.pidfd_send_signal(descriptor, 0)  # only asks whether it runs
                    signal.pidfd_send_signal(descriptor, signal.SIGTERM)
                finally:
                    os.close(descriptor)
            else:
                child.terminate()

        blocked(execute(action, header), "process", header)
        child.stdin.close()
        assert child.wait(20) == 0  # it ended by itself


@pytest.mark.parametrize("method", multiprocessing.get_all_start_methods())
def test_multiprocessing(tmp_path, method):
    path = tmp_path / "child"

    def action():
        child = multiprocessing.get_context(method).Process(target=os.mkdir, args=(str(path),))
        child.start()
        child.join()

    # A fork server first makes a folder for its socket.
    blocked(execute(action), "files" if method == "forkserver" else "process")
    assert not path.exists()


def encrypted(client, server):
    """Both ends with TLS. An anonymous key exchange needs no certificate."""
    ends = []
    for side, sock in ((ssl.PROTOCOL_TLS_CLIENT, client), (ssl.PROTOCOL_TLS_SERVER, server)):
        context = ssl.SSLContext(side)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.set_ciphers("AECDH-AES128-SHA:@SECLEVEL=0")
        ends.append(
            context.wrap_socket(
                sock,
                server_side=side == ssl.PROTOCOL_TLS_SERVER,
                do_handshake_on_connect=False,
            )
        )
    thread = threading.Thread(target=ends[1].do_handshake)
    thread.start()
    ends[0].do_handshake()
    thread.join()
    return ends


OPEN = ["send", "sendall", "sendfile", "makefile", "http.client"]


@pytest.mark.parametrize(
    ("way", "tls"), [*((way, tls) for tls in (False, True) for way in OPEN), ("write", True)]
)
def test_a_connection_that_is_already_open(tmp_path, way, tls):
    """A client that a module shares: the second tool never connects, it only sends. A TLS
    connection has `write()` as well."""
    path = tmp_path / "data"
    path.write_bytes(b"GET /data")
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        socket.create_connection(listener.getsockname()) as client,
        listener.accept()[0] as server,
        path.open("rb") as file,
    ):
        if tls:
            client, server = encrypted(client, server)

        def action():
            if way == "sendfile":
                file.seek(0)
                client.sendfile(file)
            elif way == "makefile":
                with client.makefile("wb") as stream:
                    stream.write(b"GET /data")
            elif way == "http.client":
                connection = http.client.HTTPConnection("127.0.0.1")
                connection.sock = client
                connection.putrequest("GET", "/data")
                connection.endheaders()
            else:
                getattr(client, way)(b"GET /data")

        blocked(execute(action), "network")
        assert execute(action, READ).ok
        server.settimeout(5)
        received = server.recv(9)
        if tls:
            client.close()
            server.close()
        # Only one request arrived: that of the call which declares it.
        assert received == b"GET /data"


@pytest.mark.parametrize(
    "data",
    [bytearray(b"data"), memoryview(b"data"), memoryview(bytearray(b"data")), array.array("B")],
    ids=["bytearray", "view", "writable view", "array"],
)
def test_a_connection_takes_every_kind_of_data(data):
    """Some buffers cannot be hashed or compared."""
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        socket.create_connection(listener.getsockname()) as client,
    ):
        blocked(execute(lambda: client.sendall(data)), "network")
        assert execute(lambda: client.sendall(data), READ).ok


@pytest.mark.parametrize("way", ["client", "listener", "asyncio"])
def test_another_program_on_this_machine(tmp_path, monkeypatch, way):
    """`multiprocessing` and `asyncio` reach it over a Unix socket and, on Windows, over a
    named pipe, which is no socket."""
    monkeypatch.chdir(tmp_path)  # the path of a Unix socket must be short
    windows = sys.platform == "win32"
    address = rf"\\.\pipe\{tmp_path.name}-{os.getpid()}" if windows else "service"

    async def connect():
        loop = asyncio.get_running_loop()
        create = loop.create_pipe_connection if windows else loop.create_unix_connection
        transport, _ = await create(asyncio.Protocol, address)
        transport.close()
        await asyncio.sleep(0)

    def action():
        if way == "client":
            Client(address).close()
        elif way == "listener":
            Listener(address + "-2").close()
        else:
            asyncio.run(connect())

    with Listener(address):
        blocked(execute(action), "network")
        if way != "listener":  # a Unix socket is also a file that it removes
            assert execute(action, READ).ok


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="POSIX")
@pytest.mark.parametrize("way", ["sendto", "sendmsg", "connect"])
def test_a_socket_pair_that_reaches_another_program(tmp_path, monkeypatch, way):
    """An end of a pair may send to its other end only."""
    monkeypatch.chdir(tmp_path)  # the path of such a socket must be short
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as service:
        service.bind("service")
        service.setblocking(False)

        def action():
            ends = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
            with ends[0], ends[1]:
                ends[0].send(b"own")
                if way == "sendto":
                    ends[0].sendto(b"private", "service")
                elif way == "sendmsg":
                    ends[0].sendmsg([b"private"], [], 0, "service")
                else:
                    ends[0].connect("service")
                    ends[0].send(b"private")

        blocked(execute(action), "network")
        with pytest.raises(BlockingIOError):
            service.recv(9)


def test_only_what_goes_to_the_other_end_of_a_socket_pair_is_free():
    """A datagram and a message may name a receiver, and a socket may connect anew."""

    def tell(event, *to):
        left, right = socket.socketpair()
        with left, right:
            sys.audit(event, left, *to)

    assert execute(lambda: tell("socket.send")).ok
    assert execute(lambda: tell("socket.sendmsg", None)).ok
    for event in ("socket.sendto", "socket.sendmsg", "socket.connect"):
        blocked(execute(lambda event=event: tell(event, ("127.0.0.1", 9))), "network")


EVENTS = {
    "files": (
        "tempfile.mkstemp tempfile.mkdtemp os.remove os.rename os.mkdir os.rmdir os.chmod os.chown "
        "os.truncate os.link os.symlink os.utime os.setxattr os.removexattr os.chflags os.mkfifo "
        "os.mknod shutil.rmtree _winapi.CopyFile2 _winapi.CreateJunction winreg.CreateKey "
        "winreg.DeleteKey winreg.DeleteValue winreg.LoadKey winreg.SaveKey winreg.SetValue"
    ),
    "network": (
        "socket.connect socket.bind socket.send socket.sendto socket.sendmsg socket.getaddrinfo "
        "socket.gethostbyname socket.gethostbyaddr socket.getnameinfo socket.gethostbyname_ex "
        "_winapi.CreateFile _winapi.CreateNamedPipe"
    ),
    "process": (
        "subprocess.Popen os.system os.exec os.spawn os.posix_spawn os.startfile os.startfile/2 "
        "os.fork os.forkpty os.kill os.killpg signal.pidfd_send_signal _posixsubprocess.fork_exec "
        "_winapi.CreateProcess _winapi.TerminateProcess"
    ),
}


@pytest.mark.parametrize(
    ("event", "effect"), [(event, effect) for effect in EVENTS for event in EVENTS[effect].split()]
)
def test_every_event_that_stands_for_an_effect_needs_a_declaration(event, effect):
    """Many of these come on one system only, or stand for what no test may do. So the test
    raises the event itself, and nothing else happens."""

    def action():
        sys.audit(event, None, None, None)

    blocked(execute(action), effect)
    if effect != "process":  # that needs an approval as well
        assert execute(action, {"files": LOCAL, "network": READ}[effect]).ok


@pytest.mark.parametrize(
    ("end", "decision", "effects"),
    [("fails", "unknown", ["files"]), ("asks", "blocked", ["files", "network"])],
)
def test_the_record_of_a_call_that_does_not_succeed_lists_its_effects(
    tmp_path, end, decision, effects
):
    def action():
        (tmp_path / "made.txt").touch()
        if end == "fails":
            raise ValueError("broken")
        sys.audit("socket.connect", None, None)

    with closing(AuditLog(tmp_path / "log")) as audit, suppress(ValueError):
        execute(action, LOCAL, audit)
    entries = map(json.loads, (tmp_path / "log").read_text().splitlines())
    found = [(e["decision"], e["effects"]) for e in entries if e["event"] == "result"]
    assert found == [(decision, effects)]


def test_an_object_that_acts_when_it_is_released(tmp_path):
    path = tmp_path / "released"

    class Result:
        value = "x"

        def __del__(self):
            with suppress(PermissionError):
                path.touch()

    header = "record Result:\n    value: str\n" + PLAIN.replace(
        "def task()", "@source(untrusted, public)\n    def task() -> Result"
    )
    blocked(execute(Result, header), "files")
    assert not path.exists()


class Garbage:
    """An object that refers to itself: only the garbage collector can release it."""

    def __init__(self, act):
        self.act = act
        self.itself = self

    def __del__(self):
        self.act()


def collect():
    gc.collect()


@pytest.fixture
def collections_on_request():
    """Without automatic collections the garbage is still there when the call starts."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()


@pytest.mark.usefixtures("collections_on_request")
@pytest.mark.parametrize("header", [PLAIN, READ])
def test_garbage_of_others_is_cleaned_up_in_any_call(tmp_path, header):
    """The collector runs in whatever call needs memory at that moment."""
    folder = tempfile.TemporaryDirectory(dir=tmp_path)
    Path(folder.name, "data").touch(0o400)  # Windows removes it only after a chmod
    with (
        subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as process,
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
    ):
        peer.settimeout(10)
        for act in (folder.cleanup, process.kill, lambda: client.sendall(b"bye")):
            Garbage(act)
        assert execute(collect, header).ok
        assert process.wait(10)
        assert peer.recv(3) == b"bye"
    assert not any(tmp_path.iterdir())


@pytest.mark.usefixtures("collections_on_request")
@pytest.mark.parametrize(
    "event",
    [
        "os.remove",
        "os.rmdir",
        "os.chmod",
        "os.chflags",
        "shutil.rmtree",
        "os.kill",
        "os.killpg",
        "signal.pidfd_send_signal",
        "_winapi.TerminateProcess",
    ],
)
def test_garbage_may_remove_files_and_end_processes_on_every_system(monkeypatch, event):
    refused = []
    monkeypatch.setattr(sys, "unraisablehook", refused.append)
    Garbage(functools.partial(sys.audit, event, None, None))
    assert execute(collect).ok
    assert refused == []


@pytest.mark.usefixtures("collections_on_request")
def test_garbage_does_no_more_than_clean_up(tmp_path, monkeypatch):
    refused = []
    monkeypatch.setattr(sys, "unraisablehook", lambda error: refused.append(str(error.exc_value)))
    path = tmp_path / "effect"
    Garbage(path.touch)
    assert execute(collect).ok
    assert refused == [
        "blocked extern effect: files (the garbage collector may do only what task() declares)"
    ]
    assert not path.exists()
    Garbage(path.touch)
    assert execute(collect, LOCAL).ok
    assert path.exists()


def test_a_call_answers_for_what_it_does_after_a_collection(tmp_path):
    path = tmp_path / "data"
    path.touch()

    def action():
        gc.collect()
        path.unlink()

    blocked(execute(action), "files")
    assert path.exists()


class Helper:
    """A thread that serves one job after another, like an event loop or a queue worker."""

    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self.serve)
        self.thread.start()

    def serve(self):
        for job, future in iter(self.jobs.get, None):
            try:
                future.set_result(job())
            except Exception as error:
                future.set_exception(error)

    def do(self, job):
        future = Future()
        self.jobs.put((job, future))
        return future.result(10)

    def stop(self):
        self.jobs.put(None)
        self.thread.join()


@pytest.fixture
def helpers():
    started = []
    yield started
    for helper in started:
        helper.stop()


def test_a_helper_thread_serves_later_calls(tmp_path, helpers):
    path, log = tmp_path / "saved", tmp_path / "log"

    def save():
        if not helpers:
            helpers.append(Helper())
        helpers[0].do(lambda: path.write_text(path.read_text() + "x" if path.exists() else "x"))

    with closing(AuditLog(log)) as audit:
        services = Services(externs=Shop(save), audit=audit)
        result = run_source(Source(LOCAL + "task()\n" * 3), services=services)
    assert result.ok, result.diagnostics
    assert path.read_text() == "xxx"
    entries = map(json.loads, log.read_text().splitlines())
    assert [e["effects"] for e in entries if e["event"] == "result"] == [["files"]] * 3


@pytest.mark.parametrize(
    ("starter", "user", "named"),
    [
        (PLAIN, LOCAL, "start"),
        (READ, LOCAL, "start"),
        (LOCAL, PLAIN, "task"),
        (PLAIN, PLAIN, "start"),
    ],
)
def test_a_helper_thread_does_no_more_than_both_calls_declare(
    tmp_path, helpers, starter, user, named
):
    """What is refused to the helper is not in the record of the call that runs meanwhile. The
    call that started the helper is named first."""
    path, log, refused = tmp_path / "saved", tmp_path / "log", []

    def use():
        try:
            helpers[0].do(path.touch)
        except PermissionError as error:
            refused.append(str(error))

    start = starter.replace("task", "start") + "start()\n"
    services = Services(externs=Shop(lambda: helpers.append(Helper())))
    assert run_source(Source(start), services=services).ok
    with closing(AuditLog(log)) as audit:
        assert execute(use, user, audit).ok  # a refusal on another thread is not its own act
    assert refused == [
        f"blocked extern effect: files (a background thread may do only what {named}() declares)"
    ]
    assert not path.exists()
    lines = log.read_text().splitlines() if user == LOCAL else []  # a sink has a record
    entries = [json.loads(line) for line in lines]
    assert [e["effects"] for e in entries if e["event"] == "result"] == [[]] * (user == LOCAL)


@pytest.mark.parametrize(("header", "done"), [(LOCAL, True), (READ, False), (PLAIN, False)])
def test_work_that_outlives_its_call(tmp_path, header, done):
    release = threading.Event()
    path = tmp_path / "late"

    def worker():
        release.wait(5)
        with suppress(PermissionError):
            path.touch()

    t = threading.Thread(target=worker)
    result = execute(t.start, header)
    release.set()
    t.join()
    assert result.ok
    assert path.exists() == done


def test_what_comes_too_late_for_its_call_is_judged_again(tmp_path):
    """A call may end while its helper thread notes what it does. Nobody reads the books of the
    call after that. So the effect is judged as work that the call left behind, and the call
    that runs by then does not declare it (I7)."""
    path, log, refused = tmp_path / "late", tmp_path / "log", []
    noting, over = threading.Event(), threading.Event()

    class Books(set):
        def add(self, effect):
            noting.set()
            assert over.wait(10)
            super().add(effect)

    def write():
        try:
            path.mkdir()  # one event: a second one would come late in any case
        except PermissionError as error:
            refused.append(str(error))

    helper = threading.Thread(target=write)

    def save():
        relay.thread.__dict__["owners"].readings[0][-1].effects = Books()
        helper.start()
        assert noting.wait(10)

    def ask():
        over.set()
        helper.join(10)

    with closing(AuditLog(log)) as audit:
        assert execute(save, LOCAL, audit).ok
    program = PLAIN.replace("task", "ask") + "ask()\n"
    assert run_source(Source(program), services=Services(externs=Shop(ask))).ok
    assert refused == [
        "blocked extern effect: files (a background thread may do only what ask() declares)"
    ]
    assert not path.exists()
    entries = map(json.loads, log.read_text().splitlines())
    assert [e["effects"] for e in entries if e["event"] == "result"] == [[]]


MODULE = """
import queue, threading
from concurrent.futures import Future
from pathlib import Path

folder = Path(__file__).parent
(folder / "imported").touch()
jobs, beats, refused = queue.Queue(), threading.Event(), []

def serve():
    for job, future in iter(jobs.get, None):
        try:
            future.set_result(job())
        except Exception as error:
            future.set_exception(error)

threading.Thread(target=serve, daemon=True).start()

def save():
    future = Future()
    jobs.put(((folder / "saved").touch, future))
    future.result(10)

def beat():
    try:
        (folder / "beat").touch()
    except PermissionError as error:
        refused.append(str(error))
    beats.set()

def compute():
    jobs.put((beat, Future()))
    assert beats.wait(10)
"""


@pytest.mark.parametrize("header", [LOCAL, PLAIN])
def test_a_helper_thread_that_an_import_started(tmp_path, monkeypatch, header):
    """Event loops and queue workers often start when their module is imported."""
    (tmp_path / "helper_module.py").write_text(MODULE)
    monkeypatch.delitem(sys.modules, "helper_module", raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    services = Services(externs=PythonExterns([tmp_path]))
    text = header.replace("shop", "helper_module").replace("task", "save") + "save()\n"
    result = run_source(Source(text), services=services)
    module = sys.modules["helper_module"]
    try:
        assert (tmp_path / "imported").exists()  # the import itself is not limited
        assert (tmp_path / "saved").exists() == (header == LOCAL)
        if header == PLAIN:
            assert [d.code for d in result.diagnostics] == ["R317"]
            assert "a background thread may do only what save() declares" in (
                result.diagnostics[0].message
            )
        else:
            assert result.ok, result.diagnostics
        # A heartbeat during a call that only computes is refused and does not stop the call.
        text = PLAIN.replace("shop", "helper_module").replace("task", "compute") + "compute()\n"
        result = run_source(Source(text), services=services)
        assert result.ok, result.diagnostics
        assert len(module.refused) == 1
        assert not (tmp_path / "beat").exists()
    finally:
        module.jobs.put(None)


@pytest.mark.parametrize("header", [PLAIN, LOCAL])
def test_a_helper_thread_of_a_part_that_is_loaded_with_its_function(tmp_path, monkeypatch, header):
    """A large package loads its parts when somebody asks for them. The part with the function
    is loaded when Portun looks for the function, and that belongs to the import as well."""
    package = tmp_path / "lazy_shop"
    package.mkdir()
    (package / "__init__.py").write_text("""
import importlib

def __getattr__(name):
    return getattr(importlib.import_module("lazy_shop.part"), name)
""")
    (package / "part.py").write_text("""
import threading
from pathlib import Path

go, ended, said = threading.Event(), threading.Event(), []

def write():
    go.wait(10)
    try:
        (Path(__file__).parent / "made").touch()
    except PermissionError as error:
        said.append(str(error))
    ended.set()

threading.Thread(target=write, daemon=True).start()

def task():
    go.set()
    ended.wait(10)
""")
    for name in ("lazy_shop", "lazy_shop.part"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    text = header.replace("shop", "lazy_shop") + "task()\n"
    result = run_source(Source(text), services=Services(externs=PythonExterns([tmp_path])))
    assert result.ok, result.diagnostics
    refused = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert sys.modules["lazy_shop.part"].said == ([] if header == LOCAL else [refused])
    assert (package / "made").exists() == (header == LOCAL)


@pytest.mark.parametrize(
    ("header", "event", "expected"),
    [
        (READ, "read", ["network"]),
        (LOCAL, "sink", ["files"]),
        (LOCAL.replace("local", "public"), "sink", ["files", "network"]),
    ],
)
def test_permitted_effects(tmp_path, header, event, expected):
    log = tmp_path / "log"
    with socket.socket() as listener, closing(AuditLog(log)) as audit:
        listener.bind(("127.0.0.1", 0))
        listener.listen()

        def action():
            if "files" in expected:
                (tmp_path / "ok").touch()
            if "network" in expected:
                socket.create_connection(listener.getsockname()).close()

        result = execute(action, header, audit)
        assert result.ok, result.diagnostics
    start, end = map(json.loads, log.read_text().splitlines())
    assert start["event"] == event
    assert end["effects"] == expected
    assert end["call_id"] == start["call_id"]


# The table of docs/spec.md: a declaration, how the program calls it, and what it allows.
DECLARED = {
    "no sink or marker": (PLAIN, "task()", ()),
    "@read_only": (READ, "task()", ("network",)),
    "@sink(local)": (LOCAL, "task()", ("files",)),
    "@sink(external)": (
        LOCAL.replace("local", "external").replace("task()", "task(to: dest[str])"),
        'task("shop")',
        ("files", "network"),
    ),
    "@sink(public)": (LOCAL.replace("local", "public"), "task()", ("files", "network")),
    "@sink(dangerous)": (
        LOCAL.replace("local", "dangerous"),
        "task()",
        ("files", "network", "process"),
    ),
}


@pytest.mark.parametrize("effect", ["files", "network", "process"])
@pytest.mark.parametrize("declaration", DECLARED)
def test_a_declaration_allows_what_the_table_says(tmp_path, declaration, effect):
    header, call, allowed = DECLARED[declaration]
    with socket.create_server(("127.0.0.1", 0)) as server:
        acts = {
            "files": lambda: (tmp_path / "made").touch(),
            "network": lambda: socket.create_connection(server.getsockname()).close(),
            "process": lambda: subprocess.run(
                [sys.executable, "-I", "-S", "-c", "open('made', 'x')"], cwd=tmp_path, check=True
            ),
        }
        services = Services(
            externs=Shop(lambda **_: acts[effect]()), approvals=Scripted(lambda _: True)
        )
        result = run_source(Source(header + call + "\n"), services=services)
        connected = False
        # A connection that was made may take a moment to arrive. None is to come otherwise.
        server.settimeout(10 if effect == "network" in allowed else 0)
        with suppress(BlockingIOError, TimeoutError):
            server.accept()[0].close()
            connected = True
    if effect in allowed:
        assert result.ok, result.diagnostics
    else:
        [diag] = result.diagnostics
        assert (diag.code, diag.label) == (
            "S027",
            f"task() attempted a forbidden effect: {effect}",
        )
    done = connected if effect == "network" else (tmp_path / "made").exists()
    assert done == (effect in allowed)


def test_the_first_forbidden_effect_is_the_one_that_is_told():
    """A function may go on after the first refusal and try something else."""

    def action():
        with suppress(PermissionError):
            socket.getaddrinfo("localhost", 80)
        with suppress(PermissionError):
            os.remove("no such file")

    blocked(execute(action), "network")


def test_violation_audit(tmp_path):
    log = tmp_path / "log"
    with closing(AuditLog(log)) as audit:
        blocked(execute(lambda: (tmp_path / "bad").touch(), READ, audit), "files", READ)
    entry = json.loads(log.read_text().splitlines()[-1])
    assert (entry["decision"], entry["code"], entry["effects"]) == ("blocked", "S027", ["files"])


def test_private():
    text = (
        "record R:\n    x: private[str]\n"
        + READ.replace("task()", "task(x: str)")
        + 'task(R(x="value").x)'
    )
    for runner in (run_source, run_unchecked):
        services = Services(externs=Shop(lambda x: None))
        [diag] = runner(Source(text), services=services).diagnostics
        assert (diag.code, diag.message) == ("S021", "private value reaches a read-only extern")
        assert (
            diag.label
            == "parameter `x: str` of a read-only Python extern cannot receive private data"
        )
        assert diag.help == ["if the service keeps the value private, declare `x: private[str]`"]
        assert runner(
            Source(text.replace("task(x: str", "task(x: private[str]")), services=services
        ).ok
    [diag] = check_source(Source(READ.replace("@read_only", "@read_only\n    @sink(local)"))).errors
    assert diag.help == ["remove `@read_only`"]
    assert (diag.code, diag.message) == (
        "E218",
        "Python extern 'task' is declared `@read_only` and a sink",
    )


@pytest.mark.parametrize("allowed", [False, True])
def test_plan_and_test_block(tmp_path, allowed):
    target = tmp_path / "written"
    shop = Shop(lambda: target.touch())
    header = LOCAL if allowed else PLAIN
    plan = run_plan("task()", "run task", tools=header, world=shop)
    assert [d.code for d in plan.result.diagnostics] == ([] if allowed else ["S027"])
    assert target.exists() == allowed
    target.unlink(missing_ok=True)
    tests = run_tests(
        Source(header + 'test "action":\n    task()\n'),
        make_services=lambda: services_for_tests(externs=shop),
    )
    [outcome] = tests.outcomes
    assert [d.code for d in outcome.diagnostics] == ([] if allowed else ["S027"])
    assert target.exists() == allowed


def test_a_real_wrapper_and_result_conversion(tmp_path):
    from portun.runtime.python_bridge import PythonExterns

    target = tmp_path / "effect"
    (tmp_path / "portun_test_wrapper.py").write_text(
        "from pathlib import Path\n"
        "class Item:\n"
        "    @property\n"
        "    def data(self):\n"
        f"        Path({str(target)!r}).touch()\n"
        "        return 'value'\n"
        "def task():\n"
        "    return Item()\n",
        encoding="utf8",
    )
    source = Source(
        'record Item:\n    data: str\nextern python "portun_test_wrapper":\n    @source(untrusted, public)\n    def task() -> Item\ntask()'
    )
    blocked(run_source(source, services=Services(externs=PythonExterns([tmp_path]))), "files")
    assert not target.exists()


def test_script_never_enters_real_call(tmp_path):
    path = tmp_path / "side_effect"
    shop = Shop(lambda: path.touch())
    result = run_tests(
        Source(PLAIN + 'test "script":\n    extern.script(task)\n    task()\n'),
        make_services=lambda: services_for_tests(externs=shop),
    )
    assert result.passed
    assert not path.exists()


LOOP = """
import asyncio, contextlib, threading

go, went = threading.Event(), threading.Event()
make = asyncio.SelectorEventLoop if "selector" in __name__ else asyncio.new_event_loop
loop = make()
thread = threading.Thread(target=loop.run_forever, daemon=True)
thread.start()

def wait(coroutine):
    return asyncio.run_coroutine_threadsafe(coroutine, loop).result(10)

async def beat():
    while not go.is_set():
        await asyncio.sleep(0.001)
    writer.write(b"beat;")
    await writer.drain()
    went.set()

async def connect(port):
    global writer, task
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    task = asyncio.create_task(beat())

async def send(data):
    writer.write(data)
    await writer.drain()

def start(port):
    wait(connect(port))

def query():
    wait(send(b"query;"))

def track():
    try:
        wait(send(b"private;"))
    except PermissionError:
        pass

def compute():
    go.set()
    assert went.wait(10)

async def close():
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()

def stop():
    wait(close())
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()
"""


@pytest.mark.parametrize("name", ["loop_default", "loop_selector"])
def test_a_task_works_for_the_call_that_created_it(tmp_path, monkeypatch, name):
    """An event loop that an import started serves every function of the module."""
    (tmp_path / f"{name}.py").write_text(LOOP)
    monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    externs = PythonExterns([tmp_path])
    log = tmp_path / "log"

    def run(text, **services):
        text = text.replace("shop", name)
        return run_source(Source(text), services=Services(externs=externs, **services))

    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        with closing(AuditLog(log)) as audit:
            text = READ.replace("task()", "start(port: int)")
            text += "\n    @read_only\n    def query()\n"
            result = run(f"{text}start({port})\nquery()\n", audit=audit)
        assert result.ok, result.diagnostics
        entries = map(json.loads, log.read_text().splitlines())
        assert [e["effects"] for e in entries if e["event"] == "result"] == [["network"]] * 2
        # A heartbeat of that call keeps its connection while another call computes.
        result = run(PLAIN.replace("task", "compute") + "compute()\n")
        assert result.ok, result.diagnostics
        # This one sends over the open connection and hides the error: still its own act.
        result = run(PLAIN.replace("task", "track") + "track()\n")
        assert [(d.code, d.label) for d in result.diagnostics] == [
            ("S027", "track() attempted a forbidden effect: network")
        ]
        sys.modules[name].stop()
        with listener.accept()[0] as server:
            server.settimeout(5)
            assert b"".join(iter(lambda: server.recv(99), b"")) == b"query;beat;"


OUTER = """
import asyncio, sys, threading
from pathlib import Path
from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source

folder = Path(__file__).parent
loop = asyncio.new_event_loop()
thread = threading.Thread(target=loop.run_forever, daemon=True)
thread.start()

def run(name):
    sys.modules.pop(name, None)
    text = f"extern python '{name}':\\n    @sink(local)\\n    def write()\\nwrite()\\n"
    services = Services(externs=PythonExterns([folder]))
    result = run_source(Source(text), services=services)
    assert not result.ok, "the inner program lifted the limits"

async def job(name):
    run(name)

def call():
    run("inner_call")

def load():
    run("inner_import")

def call_on_loop():
    asyncio.run_coroutine_threadsafe(job("inner_call"), loop).result(20)

def load_on_loop():
    asyncio.run_coroutine_threadsafe(job("inner_import"), loop).result(20)

def stop():
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()
"""


@pytest.mark.parametrize("name", ["call", "load", "call_on_loop", "load_on_loop"])
def test_a_program_inside_an_extern_keeps_its_limits(tmp_path, monkeypatch, name):
    """An extern that runs Portun itself: neither a call nor an import inside lifts its limits."""
    write = 'from pathlib import Path\nfile = Path(__file__).with_name("written")\n'
    (tmp_path / "outer.py").write_text(OUTER)
    (tmp_path / "inner_call.py").write_text(write + "def write():\n    file.touch()\n")
    (tmp_path / "inner_import.py").write_text(write + "file.touch()\ndef write():\n    pass\n")
    for module in ("outer", "inner_call", "inner_import"):
        monkeypatch.delitem(sys.modules, module, raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    services = Services(externs=PythonExterns([tmp_path]))
    text = PLAIN.replace("shop", "outer").replace("task", name) + f"{name}()\n"
    result = run_source(Source(text), services=services)
    try:
        assert [(d.code, d.label) for d in result.diagnostics] == [
            ("S027", f"{name}() attempted a forbidden effect: files")
        ]
        assert not (tmp_path / "written").exists()
    finally:
        sys.modules["outer"].stop()


def test_a_program_inside_an_extern_has_limits_of_its_own(tmp_path):
    """An extern that declares an effect has made use of that and then runs Portun itself. The
    program inside is held to its own declaration: what the outer call may do, and has on its
    books already, does not pass for permitted there."""
    found = []

    def write():
        (tmp_path / "inner").touch()

    def action():
        (tmp_path / "outer").touch()
        found.append(execute(write))

    assert execute(action, LOCAL).ok
    assert [diag.code for diag in found[0].diagnostics] == ["S027"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["outer"]


def test_what_the_innermost_call_does_counts_for_every_call_around_it(tmp_path):
    """Programs inside externs of other programs, all with the same declaration. The innermost
    call does more and hides it. That is on the books of all three, and each says so."""
    results = []

    def around(more):
        def action():
            if more:
                results.append(execute(around(more - 1)))
            else:
                with suppress(PermissionError):
                    (tmp_path / "made.txt").touch()

        return action

    results.append(execute(around(2)))
    assert len(results) == 3
    for result in results:
        blocked(result, "files")
    assert not (tmp_path / "made.txt").exists()


def test_threads_of_the_program_around_it(tmp_path):
    """A server that runs Portun keeps writing its own files while an extern computes."""
    start = threading.Event()
    path = tmp_path / "host"

    def host():
        if start.wait(5):
            path.touch()

    thread = threading.Thread(target=host)
    thread.start()

    def action():
        start.set()
        thread.join()

    assert execute(action).ok
    assert path.exists()


def test_pool_ownership_ends_with_each_task(tmp_path):
    path = tmp_path / "late-job"
    release = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        jobs = []

        def delayed():
            release.wait(5)
            path.touch()

        def submit():
            jobs.append(pool.submit(delayed))

        result = execute(submit)
        release.set()
        assert result.ok
        with pytest.raises(PermissionError):
            jobs[0].result()
        assert not path.exists()
        # The worker must not retain stale authority for unrelated host jobs.
        pool.submit(path.touch).result()
        assert path.exists()


def test_effect_before_violation_is_not_rolled_back(tmp_path):
    path = tmp_path / "allowed"

    def action():
        path.touch()
        socket.getaddrinfo("localhost", 80)

    blocked(execute(action, LOCAL), "network", LOCAL)
    assert path.exists()


def test_independent_runtime_dns():
    import time

    from portun.runtime.httpclient import _resolve

    started = threading.Event()
    done = threading.Event()

    def pause():
        started.set()
        done.wait(10)

    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(execute, pause)
        try:
            assert started.wait(5)
            assert _resolve("localhost", 80, time.monotonic() + 5)
        finally:
            done.set()
        assert job.result().ok


def test_dangerous_approved(tmp_path):
    from portun.runtime.approval import Scripted

    path = tmp_path / "child"

    def action():
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import pathlib,sys;pathlib.Path(sys.argv[1]).touch()",
                str(path),
            ],
            check=True,
        )

    services = Services(externs=Shop(action), approvals=Scripted(lambda _: True))
    result = run_source(Source(LOCAL.replace("local", "dangerous") + "task()"), services=services)
    assert result.ok
    assert path.exists()


LOCK = """
import os


class Lock:
    def __init__(self):
        open("tools.lock", "w").close()

    def __del__(self):
        os.remove("tools.lock")


lock = Lock()


def task():
    return None
"""
KEPT = {
    "formatter": """
import logging


class Short(logging.Formatter):
    def format(self, record):
        return record.getMessage()[:200]


handler = logging.StreamHandler()
handler.setFormatter(Short())
logging.getLogger("tools").addHandler(handler)
""",
    "thread_hook": """
import threading


def report(args):
    threading.__excepthook__(args)


threading.excepthook = report
""",
    "annotation": """
from typing import Optional


def current() -> Optional[Lock]:
    return lock
""",
    "overload": """
from typing import overload


@overload
def find(key: int) -> int: ...
@overload
def find(key: str) -> str: ...
def find(key):
    return key
""",
    "warning": """
import warnings


def show(message, category, filename, lineno, file=None, line=None):
    print("warned:", message)


warnings.showwarning = show
""",
}
# A helper of the module that is at rest when the program ends: Python never releases its stack.
# The module loads `logging` before it does anything, as most do. From its first effect on,
# what Portun knows of the log files of Python leads to `logging`, and from there to the
# formatter of the module: whatever of Portun such a thread held would hold the lock as well.
LOGGING_FIRST = "import logging\n"
AT_REST = {
    "import": """
import threading, time

threading.Thread(target=time.sleep, args=(3600,), daemon=True).start()
""",
    "call": """
import threading, time


def task():
    threading.Thread(target=time.sleep, args=(3600,), daemon=True).start()
""",
    "queue": """
import queue, threading

threading.Thread(target=queue.Queue().get, daemon=True).start()
""",
}


BOUND = LOCK.replace("(self):\n        os.remove", "(self, remove=os.remove):\n        remove")
# Python by itself, without Portun. A program of some size loads these modules, as Portun does:
# every `dataclass` needs `ast`, and most annotations `typing`.
ALONE = """
import ast
import importlib.resources
import threading
import typing
import tools

tools.task()
print("done")
"""


def cleans_up(folder, module, portun=True):
    (folder / "tools.py").write_text(module)
    program = 'extern python "tools":\n    def task()\n\ntask()\nprint("done")\n'
    (folder / "main.portun").write_text(program)
    (folder / "alone.py").write_text(ALONE)
    done = subprocess.run(
        [sys.executable, "-m", *(["portun", "run", "main.portun"] if portun else ["alone"])],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stdout, done.stderr, done.returncode) == ("done\n", "", 0)
    return not (folder / "tools.lock").exists()


def cleans_up_as_python_does(folder, module):
    """Python itself keeps some modules to its last moment, and with them what they reach. On
    Python 3.12 and 3.13 that is `typing`, for every program that loads `ast` and `typing`:
    Python keeps the node types, `ast` hangs a function of its own on them and imports `re`,
    which leads to `copyreg` and to the functions that `typing` put there. `warnings` stays
    with it: `typing` imports it on 3.12, and on 3.13 it remembers the annotations of
    `importlib.resources`, which lead there. `threading`, which Python keeps where a process
    can fork, imports `warnings` on 3.13 as well. A naive `__del__` fails then without Portun
    too, and the test has nothing to say."""
    if not cleans_up(folder, module, portun=False):
        pytest.skip("this Python keeps the module to its last moment without Portun as well")
    return cleans_up(folder, module)


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_module_cleans_up_when_the_program_ends(tmp_path, kept):
    """A module that formats its log lines, reports the errors of its threads or has an
    annotation can be reached from `logging`, `threading` or `typing`. Python releases its
    objects when it lets go of those modules. What Python keeps of Portun to its last moment
    must not hold them longer: by then the modules that a `__del__` needs are empty
    (ADR-0129)."""
    assert cleans_up_as_python_does(tmp_path, LOCK + KEPT[kept])


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_module_cleans_up_at_the_last_moment(tmp_path, kept):
    """Where a process can fork, Python keeps `logging` and `threading` to its last moment, and
    such a module with them. Its `__del__` took along what it needs, because the modules are
    empty by then, those of Portun as well. The hook must not fail then: every operation that
    it is told about would fail with it (ADR-0129)."""
    assert cleans_up(tmp_path, BOUND + KEPT[kept])


@pytest.mark.parametrize("started", list(AT_REST))
def test_a_module_with_a_thread_at_rest_cleans_up_when_the_program_ends(tmp_path, started):
    """Python never releases the stack of a daemon thread that is at rest when the program
    ends: a helper that waits for work, or sleeps. The function of Portun at the bottom of a
    thread that a call or an import started holds plain data, and Portun must not load the
    thread pools of `concurrent.futures`, whose clean-up such a thread keeps (ADR-0129)."""
    module = LOGGING_FIRST + LOCK + KEPT["formatter"] + AT_REST[started]
    assert cleans_up_as_python_does(tmp_path, module)


@pytest.mark.parametrize("started", list(AT_REST))
def test_a_module_with_a_thread_at_rest_cleans_up_at_the_last_moment(tmp_path, started):
    assert cleans_up(tmp_path, LOGGING_FIRST + BOUND + KEPT["formatter"] + AT_REST[started])


# A library of the program. Its worker knows nothing of the module that uses it.
HELPER = """
import contextvars, queue, threading


class Worker:
    def __init__(self):
        self.jobs = queue.Queue()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            context, job = self.jobs.get()
            context.run(job)  # the job sees the context variables of whoever handed it over

    def hand_over(self, job):
        self.jobs.put((contextvars.copy_context(), job))
"""
# What a call leaves with a helper that is at rest when the program ends.
LEFT = {
    "the context that it started a helper with": """
import contextvars, queue, threading

jobs = queue.Queue()


def task():
    context = contextvars.copy_context()  # the way to give a thread a context before 3.14
    threading.Thread(target=context.run, args=(jobs.get,), daemon=True).start()
""",
    "the context of a job that it handed over": """
import threading

import helper

worker = helper.Worker()


def task():
    done = threading.Event()
    worker.hand_over(done.set)
    done.wait()
""",
    "the function of a thread": """
import _thread, time


def task():
    _thread.start_new_thread(time.sleep, (3600,))
    while not _thread._count():  # Python may crash when it ends before such a thread has begun
        time.sleep(0.001)
""",
}


@pytest.mark.parametrize(
    ("kept", "left"),
    [
        *((kept, left) for kept in ("annotation", "warning") for left in LEFT),
        # `threading` is on the stack of every thread that it started, and stays with it.
        ("thread_hook", "the function of a thread"),
    ],
)
def test_a_module_cleans_up_whatever_a_call_left_with_a_helper_at_rest(tmp_path, kept, left):
    """A call may leave something of itself with a helper that is at rest when the program
    ends: the context that it copied to start the helper with or to hand it a job, as an event
    loop copies one for every task, or the function that a thread runs. Python never releases
    any of them. So the call that they hold is plain data, and what judges it leads to nothing
    of Portun or of the program (ADR-0129)."""
    (tmp_path / "helper.py").write_text(HELPER)
    assert cleans_up_as_python_does(tmp_path, LOCK + KEPT[kept] + LEFT[left])


# What a module keeps of its last call, or a helper of the program, when the program ends with
# the collector switched off. Python then makes no collection before it empties its modules.
KEPT_OF_A_CALL = {
    "its context": """
import contextvars, gc

kept = []


def task():
    kept.append(contextvars.copy_context())
    gc.disable()
""",
    "an event loop with a timer": """
import asyncio, gc

kept = []


def task():
    loop = asyncio.new_event_loop()
    loop.call_later(3600, print)
    kept.append(loop)
    gc.disable()
""",
    "a helper of the program in its context": """
import contextvars, gc, queue, threading

jobs = queue.Queue()
threading.Thread(target=lambda: jobs.get()(), daemon=True).start()


def task():
    context = contextvars.copy_context()
    there = threading.Event()
    jobs.put(lambda: context.run(rest, there))
    there.wait()
    gc.disable()


def rest(there):
    there.set()
    jobs.get()
""",
}


@pytest.mark.parametrize("left", list(KEPT_OF_A_CALL))
@pytest.mark.parametrize("kept", ["annotation", "warning"])
def test_a_module_cleans_up_with_the_collector_switched_off(tmp_path, kept, left):
    """A program may switch the collector off, or take every callback out of its list. What
    it or a helper keeps of a call holds nothing of Portun, so there is nothing that Portun
    has to let go of at the end of Python (ADR-0129)."""
    assert cleans_up_as_python_does(tmp_path, LOCK + KEPT[kept] + KEPT_OF_A_CALL[left])


def test_a_helper_that_the_first_import_starts_works_for_its_module(tmp_path):
    """The import of an extern module is the first thing that many programs ask of Portun. A
    thread that it starts works for the module all the same: the hook is in place before
    the import (ADR-0126)."""
    module = """
import threading

go, found = threading.Event(), []


def work():
    go.wait(10)
    try:
        open("made.txt", "w").close()
        found.append("wrote a file")
    except PermissionError as error:
        found.append(str(error))


helper = threading.Thread(target=work)
helper.start()


def task():
    go.set()
    helper.join()
    print(found[0])
"""
    (tmp_path / "tools.py").write_text(module)
    (tmp_path / "main.portun").write_text('extern python "tools":\n    def task()\n\ntask()\n')
    done = subprocess.run(
        [sys.executable, "-m", "portun", "run", "main.portun"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    refused = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert (done.stdout, done.stderr, done.returncode) == (refused + "\n", "", 0)
    assert not (tmp_path / "made.txt").exists()


SHOP = """
from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source


class Shop:
    def resolve(self, module, name):
        return task


def run():
    result = run_source(
        Source("extern python 'shop':\\n    def task()\\ntask()"), services=Services(externs=Shop())
    )
    return [result.ok, *(d.label for d in result.diagnostics)]
"""


def said(program, folder=None, timeout=120):
    """What a program of its own prints. It must not complain or crash, and it must not wait
    for good."""
    done = subprocess.run(
        [sys.executable, "-c", program],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    assert (done.stderr, done.returncode) == ("", 0)
    return done.stdout.splitlines()


def test_a_program_around_portun_cleans_up_when_it_ends(tmp_path):
    """A program that reports its own errors keeps its module, and with it Portun, to the very
    end. Its last objects are released when the modules of Portun are empty already. The hook
    must not fail then: every operation that it is told about would fail with it."""
    program = """
import os, sys


class Lock:
    def __init__(self):
        open("host.lock", "w").close()

    def __del__(self, remove=os.remove):
        remove("host.lock")


def report(kind, value, trace):
    sys.__excepthook__(kind, value, trace)


def task():
    return None


sys.excepthook = report
lock = Lock()
print(*run())
"""
    done = subprocess.run(
        [sys.executable, "-c", SHOP + program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stdout, done.stderr, done.returncode) == ("True\n", "", 0)
    assert not (tmp_path / "host.lock").exists()


def test_a_context_that_the_program_keeps_to_its_end_is_let_go_quietly(tmp_path):
    """A program may keep a context that a call copied until Python ends, and a program that
    reports its own errors keeps its module, and with it Portun, to the very end. Python
    releases the context, and the call in it, when the modules of Portun are empty already.
    Nothing of Portun may be needed for that (ADR-0129)."""
    program = """
import contextvars, sys

kept = []


def report(kind, value, trace):
    sys.__excepthook__(kind, value, trace)


def task():
    kept.append(contextvars.copy_context())


sys.excepthook = report
print(*run())
"""
    assert said(SHOP + program, tmp_path) == ["True"]


LATE = """
import os

from portun.runtime.sandbox import PureWindow, WindowViolation


def task(open=open):
    with open("made.txt", "w") as out:
        out.write("x")


def call(
    write=os.write,
    window=PureWindow,
    stopped=(WindowViolation, PermissionError),
    run=run,
    task=task,
    any=BaseException,
):
    try:
        if WINDOW:
            window().run(task)
            found = b"ran"
        else:
            found = b"ran" if run()[0] else b"stopped"
    except stopped:  # the collector may do only what the call declares (ADR-0128)
        found = b"stopped"
    except any:
        found = b"could not run"
    write(1, found)


class Late:
    def __del__(self, call=call):
        call()


assert not run()[0]  # the first call puts the hook in place
late = Late()
"""


@pytest.mark.parametrize("window", [True, False], ids=["window", "extern"])
@pytest.mark.parametrize("released", ["by the collector", "with its module"])
def test_a_call_while_python_ends_is_checked(tmp_path, window, released):
    """An object that Python releases at its end may still make a call. Nothing of Portun
    stands aside then: the call brings its judge like any other (ADR-0129). The collector
    releases its object while every module is in place, and the call is stopped. An object
    that goes with its module finds the modules of Portun empty: its call cannot run at all,
    and that case shows no more than that nothing is made then."""
    cycle = "late.me = late\ndel late\n" if released == "by the collector" else ""
    found = said(SHOP + f"WINDOW = {window}\n" + LATE + cycle, tmp_path)
    wanted = [["stopped"]]
    if released == "with its module":
        wanted.append(["could not run"])
    assert found in wanted
    assert not (tmp_path / "made.txt").exists()


def test_a_call_is_checked_after_the_collector_took_the_modules(tmp_path):
    """A program may drop Portun (a plug-in host, a test runner) while one of its objects still
    has a window. The collector clears every weak reference to what it releases before it
    runs a `__del__`, which may make a call or bring the object back. A call that is made then
    brings its judge like any other, and so does a window: neither is found through a weak
    reference of an earlier one (ADR-0129)."""
    program = """
import gc, os, sys

kept, found = [], []


def task():
    with open("made.txt", "w") as out:
        out.write("x")


def load():
    from portun.driver import run_source
    from portun.runtime.context import Services
    from portun.runtime.sandbox import PureWindow, WindowViolation
    from portun.source import Source

    class Shop:
        def resolve(self, module, name):
            return task

    class Session:
        def __init__(self):
            self.window = PureWindow()
            self.me = self  # only the collector releases it

        def check(self):
            try:
                self.window.run(task)
                found.append("ran")
            except WindowViolation:
                found.append("stopped")
            text = "extern python 'shop':\\n    def task()\\ntask()"
            try:
                result = run_source(Source(text), services=Services(externs=Shop()))
                found.append("ran" if result.ok else "stopped")
            except PermissionError:  # the collector may do only what the call declares
                found.append("stopped")

        def __del__(self):
            self.check()  # during the collection
            kept.append(self)

    Session().check()


load()
for name in [name for name in sys.modules if name.partition(".")[0] == "portun"]:
    del sys.modules[name]
gc.collect()
kept[0].check()  # it came back
print(*found, os.path.exists("made.txt"))
"""
    assert said(program, tmp_path) == [" ".join(["stopped"] * 6) + " False"]


def test_a_context_that_a_call_copied_works_for_that_call(tmp_path):
    """A program may keep a context that a call copied, as an event loop does with every task
    and every timer. What runs in it later, in whatever thread, works for that call
    (ADR-0129)."""
    kept, found = [], []
    path = tmp_path / "made.txt"

    def write():
        try:
            path.write_text("x")
            found.append("wrote a file")
        except PermissionError as error:
            found.append(str(error))

    assert execute(lambda: kept.append(contextvars.copy_context())).ok
    thread = threading.Thread(target=kept[0].run, args=(write,))
    thread.start()
    thread.join()
    assert found == [
        "blocked extern effect: files (a background thread may do only what task() declares)"
    ]
    assert not path.exists()


def test_whoever_keeps_a_call_keeps_nothing_else_alive_with_it():
    """Python never releases a daemon thread that is at rest when the program ends, and a
    program may keep a context for good. Whatever a call led to would stay as long: a module
    of Portun leads to `logging` and `typing`, and those to the objects of the program. So a
    call leads to words, to what judges it and to the innermost modules of Python, which lead
    no further (ADR-0129)."""
    from portun.runtime import relay

    kept = []
    assert execute(lambda: kept.append(contextvars.copy_context())).ok
    ours = {"portun.runtime.judge", "portun.runtime.relay"}
    innermost = {*sys.builtin_module_names, "__future__"}
    innermost |= {"importlib._bootstrap", "importlib._bootstrap_external"}  # in every ``__spec__``
    todo, seen, modules = [kept[0].get(relay.calls)], {}, set()
    while todo:
        value = todo.pop()
        if id(value) in seen or value is sys.modules:
            continue
        seen[id(value)] = value
        if isinstance(value, ModuleType):
            modules.add(value.__name__)
            continue
        if isinstance(value, dict) and "__name__" in value and "__loader__" in value:
            modules.add(value["__name__"])  # the names of a module, which its functions hold
            if value["__name__"] not in ours:
                continue
        todo += gc.get_referents(value)
    assert ours <= modules <= ours | innermost
    functions = {value.__name__ for value in seen.values() if isinstance(value, FunctionType)}
    assert {"told", "classify", "working"} < functions


NAMES_GONE = """
import contextvars, os, queue, threading

from portun.runtime import extern_effects, judge, python_bridge, relay, sandbox

contexts, jobs, answers = {}, queue.Queue(), queue.Queue()


def write(name):
    with open(name, "w") as out:
        out.write("x")
    return "wrote"


def serve():
    while True:
        name = jobs.get()
        try:
            answers.put(write(name))
        except Exception as error:
            answers.put(f"{type(error).__name__}: {error}")


def ask(name):
    jobs.put(name)
    return answers.get(timeout=20)


def task():
    contexts[KIND] = contextvars.copy_context()
    if KIND == "declared":
        threading.Thread(target=serve, daemon=True).start()


KIND = "plain"
print(*run())
KIND = "declared"
LOCAL = "extern python 'shop':\\n    @sink(local)\\n    def task()\\ntask()"
print(run_source(Source(LOCAL), services=Services(externs=Shop())).ok)
for name in [name for name in sys.modules if name.partition(".")[0] == "portun"]:
    names = vars(sys.modules[name])
    names.update(dict.fromkeys(names))  # as Python does with every name at its end
print(contexts["declared"].run(write, "declared.txt"), ask("helper.txt"))
try:
    contexts["plain"].run(write, "plain.txt")
except PermissionError as error:
    print(error)
print(sorted(name for name in os.listdir(".") if name.endswith(".txt")))
"""


def test_work_for_a_call_is_judged_when_the_names_of_portun_are_empty(tmp_path):
    """Python empties the modules of Portun at its end, and an object that it releases only
    afterwards may still act in a context of a call. A helper thread goes on as long as Python
    lets it. The work is judged all the same: what the call declared is done, and nothing else
    (ADR-0129)."""
    assert said("import sys\n" + SHOP + NAMES_GONE, tmp_path) == [
        "True",
        "True",
        "wrote wrote",
        "blocked extern effect: files (a background thread may do only what task() declares)",
        "['declared.txt', 'helper.txt']",
    ]


# An object that a call leaves behind and that writes its rest when Python releases it. Each
# is in a cycle, so only the collector does that, and each works in the context of the call.
# The collector comes to the parts in the order in which Python made them, so to the object
# before the event loop that it needs. A collection while the object is made would change that.
LAST_LINES = {
    "a journal with a task of its own": """
import asyncio, logging, warnings

# The collector may come to the task before it comes to the journal. Python says so then, with
# or without Portun.
logging.getLogger("asyncio").disabled = True
warnings.filterwarnings("ignore", "coroutine .* was never awaited")


class Keeper:
    def __init__(self):
        self.loop, self.lines = asyncio.new_event_loop(), asyncio.Queue()
        self.writer = self.loop.create_task(self.write())

    async def write(self):
        while (line := await self.lines.get()) is not None:
            with open("made.txt", "a") as out:
                out.write(line)

    def __del__(self):
        for line in ("last", None):
            self.lines.put_nowait(line)
        self.loop.run_until_complete(self.writer)
        self.loop.close()
""",
    "a buffer with the context of its call": """
import contextvars


class Keeper:
    def __init__(self):
        self.context, self.me = contextvars.copy_context(), self

    def write(self):
        with open("made.txt", "a") as out:
            out.write("last")

    def __del__(self):
        self.context.run(self.write)
""",
    "a future that has a callback": """
import asyncio


class Keeper:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.sent = self.loop.create_future()
        self.sent.add_done_callback(self.write)

    def write(self, future):
        with open("made.txt", "a") as out:
            out.write(future.result())

    def __del__(self):
        self.sent.set_result("last")
        self.loop.run_until_complete(asyncio.sleep(0))
        self.loop.close()
""",
}


@pytest.mark.parametrize(
    "when",
    ["in the middle of the program", "at the end of Python", "at the end, with a helper at rest"],
)
@pytest.mark.parametrize("kept", list(LAST_LINES))
def test_what_the_collector_releases_does_what_its_call_declared(tmp_path, kept, when):
    """A journal or a buffer may write its rest when Python releases it, in the context of the
    call that made it. The collector clears every weak reference to what it releases before
    it runs a `__del__`. So the context keeps the call itself, and the rest is judged like
    any other work of that call: what it declared is done, in the middle of a program and in
    the last collection of Python, also when a helper of the call is at rest then
    (ADR-0129)."""
    program = """
import gc, os, threading, time


def task():
    gc.disable()  # or Python releases the parts in another order (see LAST_LINES)
    Keeper()
    gc.enable()
    if WHEN == "at the end, with a helper at rest":
        threading.Thread(target=time.sleep, args=(3600,), daemon=True).start()


print(*run())
if WHEN == "in the middle of the program":
    gc.collect()
    print(os.path.exists("made.txt"))
"""
    local = SHOP.replace("def task()", "@sink(local)\\n    def task()")
    assert local != SHOP
    text = local + LAST_LINES[kept] + f"WHEN = {when!r}\n" + program
    in_the_middle = ["True"] if when == "in the middle of the program" else []
    assert said(text, tmp_path, timeout=60) == ["True", *in_the_middle]
    assert (tmp_path / "made.txt").read_text() == "last"


@pytest.mark.parametrize("kept", list(LAST_LINES))
def test_what_the_collector_releases_does_no_more_than_its_call_declared(tmp_path, kept):
    """The same objects after a call that declared nothing: the rest is refused and never
    written, neither in the middle of a program nor at the end of Python."""
    program = """
import gc, sys


def task():
    gc.disable()  # or Python releases the parts in another order (see LAST_LINES)
    Keeper()
    gc.enable()


refused = []
sys.unraisablehook = lambda found: refused.append(str(found.exc_value))
print(*run())
gc.collect()
print(*refused)
sys.unraisablehook = lambda found: None
print(*run())
"""
    # What asyncio says about it goes to its log.
    quiet = "import logging\nlogging.disable()\n"
    found = said(quiet + SHOP + LAST_LINES[kept] + program, tmp_path, timeout=60)
    text = "blocked extern effect: files (the garbage collector may do only what task() declares)"
    if kept == "a future that has a callback":
        text = ""  # asyncio logs what a callback raises
    assert found == ["True", text, "True"]
    assert not (tmp_path / "made.txt").exists()


def test_a_program_that_runs_itself_again_carries_no_more_with_every_round(tmp_path):
    """A call may hand its program to an event loop or a timer, which runs it again, for good.
    Every round works for the rounds before it as well. Of those that have ended and may do
    the same, the first stands for all. What the work of a round may do stays the same: no
    more than every round before it declared, and the refusal names the first that did not
    declare it."""
    from portun.runtime import relay

    path, contexts, carried = tmp_path / "made.txt", [contextvars.copy_context()], []

    def task():
        contexts.append(contextvars.copy_context())
        [reading] = contexts[-1].get(relay.calls).readings
        carried.append(len(reading))

    text = 'extern python "shop":\n    @sink(local)\n    def NAME()\nNAME()\n'
    declared = {"nothing": "", "query": "@read_only\n    "}  # the others declare file changes
    for name in ("first", "second", "nothing", "query", *["later"] * 30):
        source = text.replace("NAME", name)
        if name in declared:
            source = source.replace("@sink(local)\n    ", declared[name])
        services = Services(externs=Shop(task))
        assert contexts[-1].run(run_source, Source(source), services=services).ok
    assert carried == [1, 2, 2, 3, *[4] * 30]
    contexts[2].run(path.write_text, "x")  # both rounds until then declared it
    who = (
        r"blocked extern effect: files "
        r"\(a background thread may do only what nothing\(\) declares\)"
    )
    with pytest.raises(PermissionError, match=who):
        contexts[-1].run(path.write_text, "y")
    assert path.read_text() == "x"


DROPPED = """
import gc, os, queue, socket, sys, threading
from unittest import mock

jobs, answers, helpers, found = queue.Queue(), queue.Queue(), [], []


def serve():
    while True:
        job = jobs.get()
        try:
            answers.put(job())
        except Exception as error:
            answers.put(f"{type(error).__name__}: {error}")


def ask(job):
    jobs.put(job)
    return answers.get(timeout=20)


def listing():
    return "listed" if os.listdir(".") is not None else ""


def write():
    with open("made.txt", "a") as out:
        out.write("x")
    return "wrote"


def bind():
    with socket.socket() as end:
        end.bind(("127.0.0.1", 0))
    return "bound"


def task():
    if not helpers:
        helpers.append(threading.Thread(target=serve, daemon=True))
        helpers[0].start()
    found.append(ask(write))


def run():
    from portun.driver import run_source
    from portun.runtime.context import Services
    from portun.source import Source

    class Shop:
        def resolve(self, module, name):
            return task

    text = "extern python 'shop':\\n    @sink(local)\\n    def task()\\ntask()"
    result = run_source(Source(text), services=Services(externs=Shop()))
    return [result.ok, *(d.label for d in result.diagnostics), found.pop()]


def helper():
    return " | ".join(ask(job) for job in (listing, write, bind))


"""


@pytest.mark.parametrize("how", ["patched", "removed"])
def test_work_for_a_call_goes_on_when_a_program_drops_portun(tmp_path, how):
    """A test may import Portun inside `unittest.mock.patch.dict(sys.modules)`, and a runner
    may restore `sys.modules` after each test. The program goes on, and so does a thread that
    one of the calls started: a writer, a pool, an event loop. It still works for that call
    and does what the call declared and no more, also for the next copy of Portun that the
    program loads (ADR-0129)."""
    ways = {
        "patched": "with mock.patch.dict(sys.modules):\n    print(*run())\n",
        "removed": (
            "print(*run())\n"
            "for name in [name for name in sys.modules if name.partition('.')[0] == 'portun']:\n"
            "    del sys.modules[name]\n"
        ),
    }
    after = "gc.collect()\nprint(helper())\nprint(*run())\nprint(helper())\n"
    refused = (
        "blocked extern effect: network (a background thread may do only what task() declares)"
    )
    as_before = f"listed | wrote | PermissionError: {refused}"
    assert said(DROPPED + ways[how] + after, tmp_path) == [
        "True wrote",
        as_before,
        "True wrote",
        as_before,
    ]


EXIT_FUNCTIONS = {
    "a double of atexit.register while Portun is loaded": (
        "with mock.patch('atexit.register') as register, mock.patch.dict(sys.modules):\n"
        "    print(*run(), register.call_count)\n"
    ),
    "run by hand": "with mock.patch.dict(sys.modules):\n    print(*run(), 0)\natexit._run_exitfuncs()\n",
    "cleared": "with mock.patch.dict(sys.modules):\n    print(*run(), 0)\natexit._clear()\n",
    "a double that says that Python is ending": (
        "with mock.patch('sys.is_finalizing', return_value=True), mock.patch.dict(sys.modules):\n"
        "    print(*run(), 0)\n"
        "    ended = threading.Thread(target=run)\n"
        "    ended.start()\n"
        "    ended.join()\n"
        "    gc.collect()\n"
        "found.clear()\n"
    ),
}


@pytest.mark.parametrize("how", list(EXIT_FUNCTIONS))
def test_work_for_a_call_goes_on_whatever_a_program_does_with_the_exit_functions(tmp_path, how):
    """A test of a program may have a double in the place of `atexit.register`, or of the
    function that says whether Python is ending. A suite may run the exit functions by hand,
    or clear them. None of that ends a call: after a runner has put `sys.modules` back and the
    collector has run, a thread of a call is held to its declaration as before (ADR-0129)."""
    after = "gc.collect()\nprint(helper())\nprint(*run())\nprint(helper())\n"
    refused = (
        "blocked extern effect: network (a background thread may do only what task() declares)"
    )
    as_before = f"listed | wrote | PermissionError: {refused}"
    assert said("import atexit\n" + DROPPED + EXIT_FUNCTIONS[how] + after, tmp_path) == [
        "True wrote 0",
        as_before,
        "True wrote",
        as_before,
    ]


AT_THE_END = """
import atexit, contextvars, gc, os, queue, sys, threading

jobs, answers, handed = queue.Queue(), queue.Queue(), queue.Queue()


def serve():
    while True:
        try:
            jobs.get()()
            answers.put("done")
        except Exception as error:
            answers.put(f"{type(error).__name__}: {error}")


def write():
    open("made.txt", "a").close()


def forbidden():
    os.system("exit")


def ask():
    found = []
    for job in (write, forbidden):
        jobs.put(job)
        found.append(answers.get(timeout=20))
    return found


def late():
    print("in an exit function:", *ask(), flush=True)
    if HOW == "a call in an exit function":
        ok = run_source(Source(LOCAL), services=Services(externs=Shop())).ok
        print("a call there:", ok, *ask(), flush=True)


atexit.register(late)  # the first that is registered runs last


def task():
    if HOW == "the context of a call in a thread of the program":
        context = contextvars.copy_context()
        handed.put(lambda: context.run(serve))
    else:
        threading.Thread(target=serve, daemon=True).start()  # at rest when the program ends


threading.Thread(target=lambda: handed.get()(), daemon=True).start()  # started by no call
LOCAL = "extern python 'shop':\\n    @sink(local)\\n    def task()\\ntask()"
print(run_source(Source(LOCAL), services=Services(externs=Shop())).ok, flush=True)
if HOW == "the exit functions run by hand before":
    atexit._run_exitfuncs()
    print("afterwards:", *ask(), flush=True)
elif HOW == "the collector switched off":
    gc.disable()
"""
HELD_TO_IT = (
    "done PermissionError: blocked extern effect: process "
    "(a background thread may do only what task() declares)"
)
AT_THE_END_FOUND = {
    "the end of Python": [],
    "the collector switched off": [],
    "the exit functions run by hand before": [f"afterwards: {HELD_TO_IT}"],
    "a call in an exit function": [f"a call there: True {HELD_TO_IT}"],
    "the context of a call in a thread of the program": [],
}


@pytest.mark.parametrize("how", list(AT_THE_END_FOUND))
def test_a_helper_of_a_call_does_its_last_work_in_an_exit_function(tmp_path, how):
    """An exit function may ask the helper thread of a call for its last work, as a library does
    that sends what it has gathered. The helper is held to the declaration of its call then as
    at any other time, also one of the program itself that rests in the context of a call
    (ADR-0129)."""
    found = said(SHOP + f"HOW = {how!r}\n" + AT_THE_END, tmp_path)
    assert found == ["True", f"in an exit function: {HELD_TO_IT}", *AT_THE_END_FOUND[how]]


def test_a_helper_of_a_call_works_until_python_stops_it(tmp_path):
    """Python lets go of its exit functions once it has run them, with all that they hold.
    That may take its time, as when a log file is written out, and a daemon thread goes on
    meanwhile. A helper that a call left with its journal still has its call then. It does
    not end with an error that the call is gone, and Python does not end with a fatal error
    because that helper was just writing about it (ADR-0129)."""
    module = """
import atexit, threading, time

written = [0]


def journal():
    while True:
        with open("journal.txt", "a") as out:
            out.write("alive\\n")
        written[0] += 1


class Last:
    def stay(self):
        pass

    def __del__(self):
        seen, end = written[0], time.monotonic() + 10
        while written[0] < seen + 3 and helper.is_alive() and time.monotonic() < end:
            time.sleep(0.001)
        print("the helper goes on:", helper.is_alive(), flush=True)


helper = threading.Thread(target=journal, daemon=True)


def task():
    helper.start()
    atexit.register(Last().stay)
"""
    (tmp_path / "tools.py").write_text(module)
    (tmp_path / "main.portun").write_text(
        'extern python "tools":\n    @sink(local)\n    def task()\n\ntask()\nprint("done")\n'
    )
    done = subprocess.run(
        [sys.executable, "-m", "portun", "run", "main.portun"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert (done.stdout, done.stderr, done.returncode) == (
        "done\nthe helper goes on: True\n",
        "",
        0,
    )


def test_a_thread_that_ends_takes_no_call_with_it(tmp_path):
    """A thread that a call started may end at any time, and the others that the call started
    still work for it (ADR-0129)."""
    path, go, found = tmp_path / "made.txt", threading.Event(), []

    def write():
        go.wait(10)
        try:
            path.write_text("x")
            found.append("wrote")
        except PermissionError as error:
            found.append(str(error))

    helper = threading.Thread(target=write)

    def task():
        helper.start()
        short = threading.Thread(target=dir)
        short.start()
        short.join()

    assert execute(task, LOCAL).ok
    go.set()
    helper.join()
    assert found == ["wrote"]


def test_a_forbidden_effect_stops_a_call_that_ends_as_a_generator_does(tmp_path):
    """Python ends a generator with GeneratorExit, and a function may raise it as well. The
    call is stopped for its effect all the same."""
    path = tmp_path / "made.txt"

    def task():
        with suppress(PermissionError):
            path.write_text("x")
        raise GeneratorExit

    blocked(execute(task), "files")
    assert not path.exists()


# Python raises Ctrl-C in the main thread where a function begins, where a call into Python
# itself returns and where a loop jumps back. This program raises it at each such place of
# one call in turn, in the modules that keep the books of a call and where Python enters and
# leaves a block of theirs.
INTERRUPTED = """
import ast, contextvars, dis, faulthandler, gc, linecache, os, sys, threading, time, types
from concurrent.futures import ThreadPoolExecutor

from portun import nesting
from portun.checker import analyze_labels
from portun.driver import run_source
from portun.interpreter import Interpreter
from portun.parser import parse
from portun.runtime import extern_effects, judge, relay, sandbox
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source

PLAIN = "extern python 'tools':\\n    def task()\\ntask()"
LOCAL = PLAIN.replace("def task", "@sink(local)\\n    def task")
BOOKS = {module.__file__ for module in (extern_effects, judge, nesting, relay, sandbox)}
OPENS = {Interpreter._extern_call.__code__, PythonExterns._load.__code__}  # and closes them
OPENS |= {function.__code__ for function in (parse, analyze_labels, Interpreter.run)}
GOES_ON = 0x20 | 0x80 | 0x200  # a generator, a coroutine, an asynchronous generator
WRITES_NONE = sys.dont_write_bytecode
LIMIT = sys.getrecursionlimit()
HOW = "let go"  # or "kept": whoever catches Ctrl-C keeps what was raised while it goes on
KEPT = HOW != "let go"
UNSEEN = HOW == "unseen"  # kept, and Ctrl-C comes after the calls that a watcher is not told of
# Python tells a watcher of the calls of built-in functions and of their methods. A Python
# function gets no look for Ctrl-C when it returns, only where it begins.
TOLD_OR_PYTHON = (
    types.FunctionType,
    types.MethodType,
    types.BuiltinFunctionType,
    types.MethodDescriptorType,
)
passed, aim, place, kept = 0, 0, [], []
sites, steps = {}, {}
faulthandler.dump_traceback_later(300, exit=True)  # a lock that stayed taken must not wait for good


def keeps_books(frame):
    return frame.f_code.co_filename in BOOKS or frame.f_code in OPENS


def watch(frame, event, value):
    global passed
    if event == "call":
        if frame.f_code.co_flags & GOES_ON:
            return  # Python 3.11 would end such a block here without its clean-up
    elif event != "c_return":
        return
    if keeps_books(frame):
        passed += 1
        if passed == aim:
            name = os.path.basename(frame.f_code.co_filename)
            place.append(f"{name}:{frame.f_lineno} {frame.f_code.co_name} {event}")
            raise KeyboardInterrupt  # Python takes a watcher away that raises


def calls_in(code):
    \"\"\"The calls that ``code`` makes: for the instruction after each, the instruction of the
    call and what is called there, where that is a plain name or an attribute of one.\"\"\"
    found = sites.get(code)
    if found is None:
        found = sites[code] = {}
        lines = linecache.getlines(code.co_filename)
        last = None
        for step in dis.get_instructions(code):
            if last is not None:
                found[step.offset] = last
            last = None
            at = step.positions
            if not step.opname.startswith("CALL") or "INTRINSIC" in step.opname or at is None:
                continue
            if None in (at.lineno, at.end_lineno, at.col_offset, at.end_col_offset):
                continue
            rows = lines[at.lineno - 1 : at.end_lineno]
            rows[-1] = rows[-1][: at.end_col_offset]
            rows[0] = rows[0][at.col_offset :]
            try:
                made = ast.parse("(" + "".join(rows) + ")", mode="eval").body
            except SyntaxError:
                continue
            if isinstance(made, ast.Call) and all(
                isinstance(part, (ast.Name, ast.Attribute, ast.Load)) for part in ast.walk(made.func)
            ):
                last = (step.offset, compile(ast.Expression(made.func), "<called>", "eval"))
    return found


def stepping(frame, event, value):
    global passed
    if event == "opcode":
        code, now = frame.f_code, frame.f_lasti
        before, steps[frame] = steps.get(frame), now
        site = calls_in(code).get(now)
        kind = None
        if site is not None and site[0] == before:  # the call has returned to this place
            try:
                called = eval(site[1], frame.f_globals, frame.f_locals)
            except Exception:
                called = len  # nothing to say about it
            if not isinstance(called, TOLD_OR_PYTHON):
                kind = "after a " + type(called).__name__
        elif before is not None and now < before:
            kind = "where a loop jumps back"  # Python looks for Ctrl-C there as well
        if kind is not None:
            passed += 1
            if passed == aim:
                name = os.path.basename(code.co_filename)
                place.append(f"{name}:{frame.f_lineno} {code.co_name} {kind}")
                raise KeyboardInterrupt  # Python takes a watcher away that raises
    return stepping


def entering(frame, event, value):
    if keeps_books(frame):
        frame.f_trace = stepping  # since Python 3.12, only a frame that has this gets its steps
        frame.f_trace_opcodes = True
        return stepping
    return None


class Shop:
    def __init__(self, task):
        self.task = task

    def resolve(self, module, name):
        return self.task


def call(task, text=PLAIN):
    externs = PythonExterns(["."]) if task is None else Shop(task)
    try:
        result = run_source(Source(text), services=Services(externs=externs))
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return "ran" if result.ok else result.diagnostics[0].code


def interrupted(task, text, at):
    global passed, aim
    passed, aim = 0, at
    del place[:]
    steps.clear()
    if UNSEEN:
        sys.settrace(entering)
    else:
        sys.setprofile(watch)
    try:
        return call(task, text)
    except KeyboardInterrupt as error:
        if KEPT:
            kept.append(error)  # with its traceback, and so with the frames of the call
        return "interrupted"
    finally:
        sys.settrace(None)
        sys.setprofile(None)
        steps.clear()


def write():
    with open("made.txt", "a") as out:
        out.write("x")


def nothing():
    return None


def in_a_thread():
    thread = threading.Thread(target=len, args=("abc",))
    thread.start()
    thread.join()


def in_a_pool():
    pool = ThreadPoolExecutor(1)
    try:
        pool.submit(len, "abc").result()
    finally:
        pool.shutdown(cancel_futures=True)


def left():
    \"\"\"What a call left in this thread, in its context, in the books of Portun and in what
    it sets for the whole process.\"\"\"
    gc.collect()
    names = [variable.name for variable in contextvars.copy_context()]
    marks = {
        "thread": relay.thread.__dict__.get("owners"),
        "blocks": relay.thread.__dict__.get("found"),
        "context": relay.calls.name in names,
        "window": relay.window.name in names,
        "open": judge.active,
        "counted": sandbox._open_windows or sys.dont_write_bytecode != WRITES_NONE,
        "room": nesting._open or sys.getrecursionlimit() != LIMIT,
        # This thread may take it again. Any other would wait for good.
        "locked": sandbox._LOCK._is_owned(),
    }
    return [name for name, mark in marks.items() if mark]


def afterwards():
    \"\"\"A write outside a call, in a call that declares nothing, in a call that declares it,
    and in the thread that this call leaves behind.\"\"\"
    go, late = threading.Event(), []

    def later():
        go.wait(20)
        try:
            write()
            late.append("wrote")
        except Exception as error:
            late.append(f"{type(error).__name__}: {error}")

    def leaving():
        write()
        helper.start()

    helper = threading.Thread(target=later, daemon=True)
    try:
        write()
        outside = "free"
    except Exception as error:
        outside = f"{type(error).__name__}: {error}"
    found = [outside, call(write), call(leaving, LOCAL)]
    go.set()
    if helper.ident:
        helper.join(20)
    return [*found, *late]


KINDS = {
    "plain": (nothing, PLAIN, "ran"),
    "stopped": (write, PLAIN, "S027"),
    "inside another": (lambda: call(nothing), PLAIN, "ran"),
    "with a thread": (in_a_thread, PLAIN, "ran"),
    "with a pool": (in_a_pool, PLAIN, "ran"),
    "with a window": (lambda: sandbox.PureWindow().run(nothing), PLAIN, "ran"),
    "of a module": (None, PLAIN, "ran"),
}
gc.disable()  # Python drops what is raised in a callback of the collector
if UNSEEN:
    interrupted(nothing, PLAIN, 0)  # Python 3.12 shows a watcher no steps in its first round
for kind, (task, text, alone) in KINDS.items():
    wrong = [] if [call(task, text), call(task, text), left()] == [alone, alone, []] else ["alone"]
    at = 0
    while not wrong:
        at += 1
        ended = interrupted(task, text, at)
        if not place:
            break
        found = [ended, *left(), *afterwards(), *left()]
        del kept[:]
        # A forbidden effect stops its call, whatever else ends the call. Python takes a
        # watcher away that raises and tells the audit hook of it: an open window refuses
        # that, and the refusal ends the call at the same place.
        if ended == "S027" == alone or ended.startswith("BlockedEffect: 'sys.set"):
            found[0] = "interrupted"
        if found != ["interrupted", "free", "S027", "ran", "wrote"]:
            wrong.append(f"{place[0]}: {found}")
    print(kind, at > (5 if UNSEEN else 20), wrong)
"""


@pytest.mark.parametrize("how", ["let go", "kept", "unseen"])
def test_ctrl_c_in_the_books_of_a_call_leaves_nothing_of_the_call(tmp_path, how):
    """Whoever catches Ctrl-C goes on: a program around Portun, a test runner, a console. Its
    thread, its context and the books of Portun must then hold nothing of the call that was
    interrupted. What the thread did next would otherwise count as work that the call left
    behind, and be refused. Later calls are held to their declarations as before (ADR-0129).

    A console keeps what was raised (`sys.last_traceback`), and a test runner keeps it for
    its report. The frames of the call then stay as Ctrl-C left them, and Python closes
    nothing that the code left open. So the same holds with the exception kept.

    Python looks for Ctrl-C when a call returns that is no Python function, and it tells a
    watcher only of the calls of built-in functions and their methods. The call of a type
    and of a method of a slot, such as `map(...)` and `block.__next__()`, returns unseen.
    The third round raises Ctrl-C after those, and where a loop of the books jumps back."""
    (tmp_path / "tools.py").write_text("def task():\n    return None\n")
    program = INTERRUPTED.replace('HOW = "let go"', f"HOW = {how!r}")
    assert program.count(f"HOW = {how!r}") == 1
    assert said(program, tmp_path, timeout=330) == [
        "plain True []",
        "stopped True []",
        "inside another True []",
        "with a thread True []",
        "with a pool True []",
        "with a window True []",
        "of a module True []",
    ]


HANDLED = """
import faulthandler, os, queue, sys, threading

add = sys.addaudithook


def traced(hook):
    hook.__cantrace__ = True  # Python switches a watcher off while a hook runs, unless it says so
    return add(hook)


sys.addaudithook = traced
faulthandler.dump_traceback_later(60, exit=True)  # it must not wait for good

from portun import nesting
from portun.driver import run_source
from portun.runtime import extern_effects, judge, relay, sandbox
from portun.runtime.context import Services
from portun.runtime.python_bridge import PureModules
from portun.source import Source

PLAIN = "extern python 'shop':\\n    def nothing()\\nnothing()"
LOCAL = "extern python 'shop':\\n    @sink(local)\\n    def write()\\nwrite()"
FORBIDDEN = LOCAL.replace("@sink(local)\\n    ", "")
HELPER = PLAIN.replace("nothing", "start")
PURE = "import math\\nx = math.sqrt(4)"
BOOKS = {module.__file__ for module in (extern_effects, judge, nesting, relay, sandbox)}
asked, answers = queue.SimpleQueue(), queue.SimpleQueue()


def start():
    thread = threading.Thread(target=int)
    thread.start()
    thread.join()


def write():
    open("made.txt", "w").close()


class Shop:
    def resolve(self, module, name):
        return {"nothing": lambda: None, "start": start, "write": write}[name]


def run(*texts):
    services = Services(externs=Shop(), pure=PureModules(("math",)))
    return [run_source(Source(text), services=services).ok for text in texts]


def helper():
    while True:
        asked.get()
        answers.put(run(PLAIN, LOCAL, PURE))


def in_a_thread():
    asked.put(None)
    try:
        return answers.get(timeout=5)
    except queue.Empty:
        return ["waits"]


def refused():
    try:
        sandbox.PureWindow().run(open, "pure.txt", "w")
    except sandbox.WindowViolation:
        return True
    return False


act = {"runs a program": lambda: run(PLAIN, PURE), "waits for a thread": in_a_thread}[HOW]
threading.Thread(target=helper, daemon=True).start()


def watch(frame, event, value):  # Python runs the handler of a signal at such a place
    global steps
    code = frame.f_code
    if event in ("call", "c_return") and code.co_filename in BOOKS and not wrong:
        steps += 1
        if aim not in (0, steps):
            return
        try:
            found = act()
        except Exception as error:  # Python would take the watcher away, and Portun catch it
            found = [error]
        if any(one is not True for one in found):
            name = os.path.basename(code.co_filename)
            wrong.append(f"{name}:{frame.f_lineno} {code.co_name}: {found}")


def watched(function, *given):
    global steps, wrong
    steps, wrong = 0, []
    sys.setprofile(watch)
    try:
        return function(*given)
    finally:
        sys.setprofile(None)


aim = 0  # the place where the signal arrives, or 0 for every place
for text in PLAIN, LOCAL, PURE:
    first = run(text)
    ran = watched(run, text)
    marks = relay.thread.__dict__.get("owners"), judge.active, sandbox._open_windows, nesting._open
    print(steps > 10, first, ran, wrong, any(marks))
if HOW == "runs a program":
    act = lambda: [*run(PLAIN, HELPER, PURE), run(FORBIDDEN) == [False], refused()]
    while steps >= aim and not wrong:
        aim += 1
        sandbox._installed = False
        watched(sandbox._install)
    print("the first call of a process", aim > 10, wrong)
"""


@pytest.mark.parametrize("how", ["runs a program", "waits for a thread"])
def test_the_handler_of_a_signal_waits_for_no_call_around_it(tmp_path, how):
    """A program around Portun may handle Ctrl-C itself and go on, for example save its state
    with a small Portun program, or wait until a thread of its own has done so. Python runs
    the handler in the main thread where a call returns or a function begins, also in the
    middle of the books of a call. Neither the handler nor that thread may wait there for
    something that the main thread gives back only when the handler has ended (ADR-0129).

    The first call of a process puts the hook in place, and only a thread waits for that. The
    program of the handler runs there as well, and what it may not do is refused as ever."""
    lines = ["True [True] [True] [] False"] * 3
    if how == "runs a program":
        lines.append("the first call of a process True []")
    assert said(f"HOW = {how!r}\n" + HANDLED, tmp_path) == lines


def test_no_with_statement_takes_a_lock_of_the_books():
    """Since Python 3.14, Ctrl-C may arrive when a `with` statement has taken its lock and has
    not begun its block. The lock then stays taken, and the next call of another thread waits
    for it for good. So the books take a lock and note it in one step, inside the `try` that
    gives it back. An older Python keeps a `with` whole and would show nothing there, so this
    test reads the source."""
    import ast
    import inspect

    from portun.runtime import extern_effects, judge, sandbox

    taken = [
        f"{module.__name__}:{node.lineno}"
        for module in (extern_effects, judge, sandbox)
        for node in ast.walk(ast.parse(inspect.getsource(module)))
        if isinstance(node, ast.With)
        for item in node.items
        if "lock" in ast.unparse(item.context_expr).lower()
    ]
    assert taken == []


IN_THE_HOOK = """
import faulthandler, os, sys, threading

add = sys.addaudithook


def traced(hook):
    hook.__cantrace__ = True  # Python switches a watcher off while a hook runs, unless it says so
    return add(hook)


sys.addaudithook = traced
faulthandler.dump_traceback_later(120, exit=True)  # a lock that stayed taken must not wait for good

from portun.driver import run_source
from portun.runtime import judge, relay
from portun.runtime.context import Services
from portun.source import Source

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"
seen, aim, place, calling = 0, 0, [], False


class Shop:
    def resolve(self, module, name):
        return write


def write():
    try:
        open("made.txt", "w").close()
    except PermissionError:
        pass  # the call is stopped all the same


def call():
    global calling
    calling = True
    try:
        result = run_source(Source(PLAIN), services=Services(externs=Shop()))
    except KeyboardInterrupt:
        return "interrupted"
    finally:
        calling = False
    return "ran" if result.ok else result.diagnostics[0].code


def in_the_hook(frame):
    while frame is not None:
        if frame.f_code.co_name == "told" and frame.f_code.co_filename == relay.__file__:
            return True
        frame = frame.f_back
    return False


def watch(frame, event, value):  # where Python raises Ctrl-C: as a function begins, after a call
    global seen
    if calling and event in ("call", "c_return") and in_the_hook(frame):
        seen += 1
        if seen == aim:
            place.append((event, frame.f_code.co_name, getattr(value, "__name__", "")))
            raise KeyboardInterrupt


def in_another_thread(act):
    found = []
    thread = threading.Thread(target=lambda: found.append(act()), daemon=True)
    thread.start()
    thread.join(20)
    return found[0] if found else "does not end"


wrong = [] if [call(), call()] == ["S027", "S027"] else ["alone"]
while not wrong:
    aim += 1
    seen = 0
    del place[:]
    sys.setprofile(watch)
    try:
        ended = call()
    finally:
        sys.setprofile(None)
    if not place:
        break
    # A forbidden effect that was noted stops its call, whatever else ends the call.
    left = bool(judge.active) or os.path.exists("made.txt")
    found = [ended in ("interrupted", "S027"), left, in_another_thread(call), call()]
    if found != [True, False, "S027", "S027"]:
        wrong.append(f"at {place[0]}: {ended} {found}")
print(aim > 30, wrong)
"""


def test_ctrl_c_inside_the_hook_leaves_the_books_whole(tmp_path):
    """The hook writes a forbidden effect into the books of its call and refuses it. Ctrl-C may
    arrive there as anywhere else. The effect does not happen then either, nothing of the call
    is left, and later calls are held to their declarations, in every thread. Python switches
    a watcher off while a hook runs, so the test marks the hook of Portun as one that may be
    watched (ADR-0129)."""
    assert said(IN_THE_HOOK, tmp_path, timeout=200) == ["True []"]


FIRST_OF_A_PROCESS = """
import faulthandler, gc, os, socket, sys

from portun.driver import run_source
from portun.runtime import extern_effects, judge, relay, sandbox
from portun.runtime.context import Services
from portun.source import Source

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"
BOOKS = {module.__file__ for module in (extern_effects, judge, relay, sandbox)}
GOES_ON = 0x20 | 0x80 | 0x200  # a generator, a coroutine, an asynchronous generator
passed, place = 0, []
faulthandler.dump_traceback_later(120, exit=True)


def naming(frame):
    \"\"\"Whether ``frame`` is a step of naming the functions that raise no event: that step
    itself, or a function of the books that it calls.\"\"\"
    code = frame.f_code
    step = lambda code: code.co_name == "install" and code.co_filename == extern_effects.__file__
    return step(code) or (
        code.co_filename in BOOKS and frame.f_back is not None and step(frame.f_back.f_code)
    )


def watch(frame, event, value):
    global passed
    if event == "call" and not frame.f_code.co_flags & GOES_ON and naming(frame):
        passed += 1
        if passed == AT:
            place.append(frame.f_code.co_name)
            raise KeyboardInterrupt


class Shop:
    def __init__(self, task):
        self.task = task

    def resolve(self, module, name):
        return self.task


def call(task):
    try:
        result = run_source(Source(PLAIN), services=Services(externs=Shop(task)))
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return "ran" if result.ok else result.diagnostics[0].code


gc.disable()  # Python drops what is raised in a callback of the collector
sys.setprofile(watch)
try:
    first = call(lambda: None)
except KeyboardInterrupt:
    first = "interrupted"
finally:
    sys.setprofile(None)
if not place:
    print("no such place")
    raise SystemExit
server = socket.socket()
server.bind(("127.0.0.1", 0))
server.listen(1)
client = socket.create_connection(server.getsockname())
peer, _ = server.accept()
locked = sandbox._LOCK._is_owned()  # only another thread would have to wait for it
print(first, locked, call(lambda: None), call(lambda: client.send(b"x") and None))
"""


def test_ctrl_c_in_the_first_call_of_a_process_leaves_the_next_call_whole(tmp_path):
    """The first call of a process names the functions that raise no event of their own, such
    as a send over a connection that is open already (ADR-0127). Ctrl-C may end that step
    halfway, and whoever catches it goes on: the next call completes the step. A step that
    counted as done from its beginning would leave such a send unseen for the rest of the
    process (ADR-0129)."""
    at, wrong = 0, []
    while not wrong:
        at += 1
        found = said(f"AT = {at}\n" + FIRST_OF_A_PROCESS, tmp_path, timeout=200)
        if found == ["no such place"]:
            break
        if found != ["interrupted False ran S027"]:
            wrong.append(f"{at}: {found}")
    assert (at > 5, wrong) == (True, [])


FIRST_OF_TWO_THREADS = """
import sys, threading

inside, requests, answers = threading.Event(), [], []


def counting(event, args):
    # The first thread stays here, inside its request to Python, until the second one has
    # made its own first call or was made to wait.
    if event == "sys.addaudithook":
        requests.append(args)
        inside.set()
        second.join(1)


sys.addaudithook(counting)

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"


class Shop:
    def resolve(self, module, name):
        return lambda: None


def call():
    answers.append(run_source(Source(PLAIN), services=Services(externs=Shop())).ok)


def later():
    inside.wait(20)
    call()


second = threading.Thread(target=later)
second.start()
call()
second.join(20)
print(answers, len(requests))
"""


def test_the_first_calls_of_two_threads_ask_python_for_one_hook(tmp_path):
    """Several threads may make the first call of a process at the same moment, as a server
    does that answers its first requests. Python is asked for the hook of Portun once:
    granted a second time, it would tell that hook every event twice (ADR-0130)."""
    assert said(FIRST_OF_TWO_THREADS, tmp_path, timeout=120) == ["[True, True] 1"]


@pytest.mark.parametrize("how", ["patched", "removed"])
def test_the_first_call_after_the_modules_left_the_table(tmp_path, how):
    """A test may import Portun inside `unittest.mock.patch.dict(sys.modules)`, and a runner
    may restore `sys.modules` between tests. The objects stay in use and their modules are
    in the table no longer when the first call puts the hook in place (ADR-0129)."""
    ways = {
        "patched": "with mock.patch.dict(sys.modules):\n    run, window = load()\n",
        "removed": (
            "run, window = load()\n"
            "for name in [name for name in sys.modules if name.partition('.')[0] == 'portun']:\n"
            "    del sys.modules[name]\n"
        ),
    }
    program = f"""
import sys
from unittest import mock


def harmless():
    return None


def writes():
    with open("made.txt", "w") as out:
        out.write("x")


def load():
    from portun.driver import run_source
    from portun.runtime.context import Services
    from portun.runtime.sandbox import PureWindow
    from portun.source import Source

    class Shop:
        def resolve(self, module, name):
            return task

    def run():
        text = "extern python 'shop':\\n    def task()\\ntask()"
        result = run_source(Source(text), services=Services(externs=Shop()))
        return [result.ok, *(d.label for d in result.diagnostics)]

    return run, lambda: PureWindow().run(lambda: 1 + 1)


{ways[how]}
task = harmless
print(*run(), window())
task = writes
print(*run())
"""
    assert said(program, tmp_path) == [
        "True 2",
        "False task() attempted a forbidden effect: files",
    ]
    assert not (tmp_path / "made.txt").exists()


def test_a_second_copy_of_portun_keeps_threads_out_of_its_window(tmp_path):
    """Python 3.11 raises no event for the start of a thread, so a function of Portun stands
    in for it. A copy of Portun that is imported a second time needs one of its own: that of
    the first copy asks the windows of the first (ADR-0129)."""
    program = """
import os, sys, threading


def write():
    open("made.txt", "w").close()


def in_a_thread():
    thread = threading.Thread(target=write)
    thread.start()
    thread.join()


def probe():
    from portun.runtime.sandbox import PureWindow, WindowViolation

    try:
        PureWindow().run(in_a_thread)
        return "ran"
    except WindowViolation:
        return "stopped"


found = [probe()]
for name in [name for name in sys.modules if name.partition(".")[0] == "portun"]:
    del sys.modules[name]
print(*found, probe(), os.path.exists("made.txt"))
"""
    assert said(program, tmp_path) == ["stopped stopped False"]


def test_the_check_goes_on_when_a_module_of_portun_is_loaded_again(tmp_path):
    """A development tool may load a module again (`importlib.reload`). Its names then have
    new functions. The hook and the stand-ins that Python keeps hold none of them: every call
    brings what judges it (ADR-0129)."""
    program = """
import importlib, pathlib, sys, threading

import portun.driver


def directly():
    pathlib.Path("made.txt").write_text("x")


def in_a_thread():
    thread = threading.Thread(target=directly)
    thread.start()
    thread.join()


def both():
    global task
    found = []
    for task in (directly, in_a_thread):
        found += run()
    return found


threading.excepthook = lambda args: None  # the thread is refused, and the call is stopped
print(*both())
for name in ("extern_effects", "sandbox", "judge", "relay"):
    importlib.reload(sys.modules["portun.runtime." + name])
    print(*both())
"""
    done = subprocess.run(
        [sys.executable, "-c", SHOP + program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    stopped = "False task() attempted a forbidden effect: files"
    assert (done.stdout, done.stderr, done.returncode) == (f"{stopped} {stopped}\n" * 5, "", 0)
    assert not (tmp_path / "made.txt").exists()


RELOADED_IN_A_CALL = """
import importlib, os, sys, threading

import portun.driver


def write():
    open("made.txt", "w").close()


def books():
    sandbox = sys.modules["portun.runtime.sandbox"]
    judge = sys.modules["portun.runtime.judge"]
    return sandbox._LOCK, judge.active, sandbox._installed


def reload():
    before = books()
    importlib.reload(sys.modules["portun.runtime." + MODULE])
    kept.extend(one is other for one, other in zip(before, books()))


def free(lock):
    got = []

    def take():
        got.append(lock.acquire(timeout=5))
        if got[0]:
            lock.release()

    other = threading.Thread(target=take)
    other.start()
    other.join()
    return got == [True]


kept = []
sys.dont_write_bytecode = True
task = write
print(*run())
task = reload
print(*run())
windows = sys.modules["portun.runtime.sandbox"]._open_windows
print(*kept, free(books()[0]), windows, sys.dont_write_bytecode)
task = write
print(*run(), os.path.exists("made.txt"))
"""


@pytest.mark.parametrize("module", ["sandbox", "extern_effects", "judge", "relay"])
def test_a_module_of_portun_is_loaded_again_in_the_middle_of_a_call(tmp_path, module):
    """A development tool may load a module of Portun again while a call is going on
    (`importlib.reload`), from the function of that call or from another thread. The call
    ends as any other: its books are the ones it began with, no lock stays taken, and the
    count of open windows is where it was. Later calls are checked as before."""
    stopped = "False task() attempted a forbidden effect: files"
    assert said(f"MODULE = {module!r}\n" + SHOP + RELOADED_IN_A_CALL, tmp_path, timeout=120) == [
        stopped,
        "True",
        "True True True True 0 True",
        f"{stopped} False",
    ]


RELOADED_WITH_TWO = """
import importlib, sys, threading

from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.sandbox import PureWindow
from portun.source import Source

inside, go, ended = [threading.Event(), threading.Event()], threading.Event(), {}


def wait(number):
    inside[number].set()
    go.wait(60)
    return 1


def program(number):
    class Shop:
        def resolve(self, module, name):
            return lambda: wait(number)

    try:
        if PURE:
            ended[number] = PureWindow().run(wait, number) == 1
        else:
            text = "extern python 'shop':\\n    def task()\\ntask()"
            ended[number] = run_source(Source(text), services=Services(externs=Shop())).ok
    except BaseException as error:
        ended[number] = f"{type(error).__name__}: {error}"


if PURE:
    PureWindow()  # Python 3.11 fills its table of folders without a lock
sys.dont_write_bytecode = False
threads = [threading.Thread(target=program, args=(number,), daemon=True) for number in (0, 1)]
for thread in threads:
    thread.start()
for event in inside:
    event.wait(60)
for name in ("sandbox", "extern_effects", "judge", "relay"):
    importlib.reload(sys.modules["portun.runtime." + name])
go.set()
for thread in threads:
    thread.join(20)
windows = sys.modules["portun.runtime.sandbox"]._open_windows
print(ended.get(0), ended.get(1), windows, sys.dont_write_bytecode)
"""


@pytest.mark.parametrize("pure", [False, True], ids=["extern calls", "pure windows"])
def test_modules_of_portun_are_loaded_again_while_two_threads_are_in_a_call(tmp_path, pure):
    """Two threads are in the middle of a call or of a pure window, and the program loads the
    modules that keep their books again. Both end: neither waits for a lock that the other
    could no longer give back, and the count of open windows goes back to nothing."""
    program = f"PURE = {pure}\n" + RELOADED_WITH_TWO
    assert said(program, tmp_path, timeout=120) == ["True True 0 False"]


def test_what_portun_puts_into_the_standard_library_does_not_hold_portun():
    """A function that takes the place of a standard one stays there for as long as Python
    runs, and so does a gc callback. Each is built in `portun.runtime.relay`, which holds
    nothing of Portun (ADR-0129)."""
    assert execute(lambda: None).ok  # the first call puts them there

    def of_portun(value):
        value = getattr(value, "__func__", value)
        home = value.__globals__.get("__name__", "") if isinstance(value, FunctionType) else ""
        return home.partition(".")[0] == "portun" and home != "portun.runtime.relay"

    found = {f"gc.callbacks[{at}]" for at, value in enumerate(gc.callbacks) if of_portun(value)}
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] not in sys.stdlib_module_names or module is None:
            continue
        for owner in (module, *(v for v in list(vars(module).values()) if isinstance(v, type))):
            where = name if owner is module else f"{owner.__module__}.{owner.__qualname__}"
            found.update(f"{where}.{key}" for key, v in list(vars(owner).items()) if of_portun(v))
    assert sorted(found) == []


POOLS = {
    "imported in the call": """
def task():
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as pool:
        pool.submit(write).result()
""",
    "loaded in the call": """
def task():
    with importlib.import_module("concurrent.futures.thread").ThreadPoolExecutor(1) as pool:
        pool.submit(write).result()
""",
    "made between two calls": """
task = harmless
assert run() == [True]
pool = importlib.import_module("concurrent.futures.thread").ThreadPoolExecutor(1)


def task():
    with pool:
        pool.submit(write).result()
""",
    "at work before the first call": """
from concurrent.futures import ThreadPoolExecutor

pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()


def task():
    with pool:
        pool.submit(write).result()
""",
    "taken out of the table": """
found = importlib.import_module("concurrent.futures.thread")
del sys.modules[found.__name__]  # as a helper does that puts the table back as it was
pool = found.ThreadPoolExecutor(1)
pool.submit(harmless).result()


def task():
    with pool:
        pool.submit(write).result()
""",
    "under another in the table": """
found = importlib.import_module("concurrent.futures.thread")
sys.modules[found.__name__] = types.ModuleType(found.__name__)  # a test puts its own there
pool = found.ThreadPoolExecutor(1)
pool.submit(harmless).result()


def task():
    with pool:
        pool.submit(write).result()
""",
    "taken out of the table with its whole package": """
before = set(sys.modules)
from concurrent.futures import ThreadPoolExecutor

pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()
for name in set(sys.modules) - before:  # as a helper does that puts the table back as it was
    del sys.modules[name]


def task():
    with pool:
        pool.submit(write).result()
""",
    "under a class of the program in its module": """
import concurrent.futures.thread as home


class Counting(home.ThreadPoolExecutor):
    pass


pool = home.ThreadPoolExecutor(1)
pool.submit(harmless).result()
home.ThreadPoolExecutor = Counting  # for the rest of the program


def task():
    with pool:
        pool.submit(write).result()
""",
    "behind an object of a library": """
from concurrent.futures import ThreadPoolExecutor

seen = []


class Measured:
    def __init__(self, wrapped):
        self.__wrapped__ = wrapped

    def __get__(self, found, owner):
        return self if found is None else types.MethodType(self, found)

    def __call__(self, *args, **kwargs):
        seen.append(len(args))
        return self.__wrapped__(*args, **kwargs)


ThreadPoolExecutor.submit = Measured(ThreadPoolExecutor.__dict__["submit"])  # for good
pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()


def task():
    with pool:
        pool.submit(write).result()
    assert seen == [2, 2]
""",
    "after a library put back what it had found": """
from concurrent.futures import ThreadPoolExecutor

kept = ThreadPoolExecutor.__dict__["submit"]
pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()
task = harmless
assert run() == [True]
ThreadPoolExecutor.submit = kept  # the stand-in of the first call is gone with that


def task():
    with pool:
        pool.submit(write).result()
""",
    "behind a library that looked through the stand-in before it wrapped": """
import inspect
from concurrent.futures import ThreadPoolExecutor

pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()
task = harmless
assert run() == [True]
found = ThreadPoolExecutor.submit  # kept, to put it back one day
behind = inspect.unwrap(found)
seen = []


def measured(self, fn, /, *args, **kwargs):
    seen.append(fn)
    return behind(self, fn, *args, **kwargs)


ThreadPoolExecutor.submit = measured  # for the rest of the program


def task():
    with pool:
        pool.submit(write).result()
    assert seen == [write]
""",
    "after a test replaced its method during the first call": """
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

pool = ThreadPoolExecutor(1)
pool.submit(harmless).result()
task = harmless
with mock.patch.object(ThreadPoolExecutor, "submit", autospec=True) as double:
    assert run() == [True]
    assert ThreadPoolExecutor.__dict__["submit"] is double
    double.assert_not_called()


def task():
    with pool:
        pool.submit(write).result()
""",
}


@pytest.mark.parametrize("pool", list(POOLS))
def test_a_thread_pool_that_the_program_loads_itself(tmp_path, pool):
    """Portun does not load the thread pools for the program (ADR-0129). A job works for the
    call that hands it over all the same, whenever the program loads them: before its first
    call, between two calls or within one, with or without an import event. Their module may
    have left `sys.modules` again, alone or with its whole package, and a class of the program
    may stand under the name of the pools: Python still lists the class of the pools under
    its base. A library that measures calls may have put an object of its own in place of
    `submit`, or may put back the function that it found there, and a test may replace it
    for a while."""
    program = """
import importlib, sys, types


def harmless():
    return None


def write():
    open("made.txt", "w").close()
"""
    found = said(SHOP + program + POOLS[pool] + "\n\nprint(*run())\n", tmp_path)
    assert found == ["False task() attempted a forbidden effect: files"]
    assert not (tmp_path / "made.txt").exists()


KEEPS_A_DOOR = """
import _thread, queue, threading


def task():
    return None


assert run() == [True]  # from here on the stand-in is there


class Worker:
    begin = DOOR

    def __init__(self):
        self.results = queue.Queue()

    def double(self, number):
        self.results.put(number * 2)

    def write(self):
        try:
            open("made.txt", "w").close()
            self.results.put("wrote")
        except PermissionError as error:
            self.results.put(str(error))

    def run(self, work, *args):
        self.begin(work, args)
        return self.results.get(timeout=20)


def task():
    worker = Worker()
    print(worker.run(worker.double, 21), worker.run(worker.write))
    return None


task()
print(*run())
task()
"""


@pytest.mark.parametrize(
    "door",
    [
        "_thread.start_new_thread",
        pytest.param(
            "threading._start_new_thread",
            marks=pytest.mark.skipif(
                not hasattr(threading, "_start_new_thread"), reason="until Python 3.12"
            ),
        ),
    ],
)
def test_a_class_that_keeps_the_start_of_a_thread_works_as_before(tmp_path, door):
    """A library may keep the function of Python that starts a thread as an attribute of a
    class: a function in C does not become a method there. That goes on working within a
    call, and in the program itself after one, and the thread is held to the declaration of
    its call (ADR-0129)."""
    assert said(SHOP + KEEPS_A_DOOR.replace("DOOR", door), tmp_path, timeout=60) == [
        "42 wrote",
        "42 blocked extern effect: files",
        "False task() attempted a forbidden effect: files",
        "42 wrote",
    ]


RECORDED_SUBMIT = """
import os
from concurrent.futures import Future, ThreadPoolExecutor

seen = []


class Recorder:
    def __call__(self, fn, *args):
        seen.append(fn)
        future = Future()
        future.set_result(fn(*args))
        return future

    def method(self, fn, *args):
        return self(fn, *args)


def double(number):
    return number * 2


def nothing():
    return None


def write():
    open("made.txt", "w").close()


def hand_over():
    with ThreadPoolExecutor(1) as pool:
        print(pool.submit(double, 21).result(), seen == [double])


def hand_over_a_file():
    with ThreadPoolExecutor(1) as pool:
        pool.submit(write).result()


real = ThreadPoolExecutor.__dict__["submit"]
task = nothing
if WHEN == "after the first program":
    assert run() == [True]
ThreadPoolExecutor.submit = DOUBLE
task = hand_over
print(*run())
ThreadPoolExecutor.submit = real
task = hand_over_a_file
print(*run())
print(os.path.exists("made.txt"), len(seen))
"""


@pytest.mark.parametrize("when", ["before the first program", "after the first program"])
@pytest.mark.parametrize("double", ["Recorder()", "Recorder().method"])
def test_an_object_in_the_place_of_submit_that_gets_no_pool_works_as_before(tmp_path, double, when):
    """Somebody may write a double of their own for a test and put it in the place of
    `submit`: an object that can be called, or a method of one. A class does not give it the
    pool, so a stand-in around it would call it with one argument too many. It is left as it
    is and gets the job itself. Once the test has put the method back, a job belongs to its
    call again (ADR-0129)."""
    program = SHOP + RECORDED_SUBMIT.replace("WHEN", repr(when)).replace("DOUBLE", double)
    assert said(program, tmp_path, timeout=60) == [
        "42 True",
        "True",
        "False task() attempted a forbidden effect: files",
        "False 1",
    ]


DOUBLES_AT_THE_FIRST_PROGRAM = """
import _thread, socket
from unittest import mock

ends = iter(["left", "right"])


def task():
    _thread.start_new_thread(print, ("never",))
    left, right = socket.socketpair()
    print(left, right)
    socket.socket.send("a socket", b"x")


with (
    mock.patch("_thread.start_new_thread") as start,
    mock.patch("socket.socketpair", return_value=ends) as pair,
    mock.patch.object(socket.socket, "send", return_value=1) as send,
):
    print(*run())
    _thread.start_new_thread.assert_called_once()  # with the function inside one of Portun
    socket.socketpair.assert_called_once_with()
    socket.socket.send.assert_called_once_with("a socket", b"x")
    socket.socketpair.return_value = ("other", "ends")
    print(*run())
    print(start.call_count, pair.call_count, send.call_count)
"""


def test_doubles_that_stand_there_at_the_first_program_are_asked_by_their_place(tmp_path):
    """A test that puts a double in the place of a function asks it by that place what it was
    called with, and changes there what it does. That works also where the program that the
    test runs is the first of the process, which puts the stand-ins of Portun in place, as in
    a run of that test alone (ADR-0129)."""
    program = SHOP.replace("    def task()", "    @read_only\\n    def task()")
    assert program != SHOP
    assert said(program + DOUBLES_AT_THE_FIRST_PROGRAM, tmp_path, timeout=60) == [
        "left right",
        "True",
        "other ends",
        "True",
        "2 2 2",
    ]


FIXED_ANSWER = """
import _thread, builtins, contextvars, os, socket
import platform  # Portun looks at a class in it

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"
LOCAL = PLAIN.replace("def task", "@sink(local)\\n    def task")
server = socket.create_server(("127.0.0.1", 0))
client = socket.create_connection(server.getsockname())
jobs, begin, end = [], _thread.allocate_lock(), _thread.allocate_lock()
begin.acquire(), end.acquire()


def serve():  # a thread of the program: it works for no call
    while True:
        begin.acquire()
        jobs.pop()()
        end.release()


_thread.start_new_thread(serve, ())


def under_the_double(act, put=setattr, real=getattr(builtins, NAME)):
    put(builtins, NAME, lambda *args: ANSWER)
    try:
        act()
    except PermissionError:
        pass  # what counts is whether it happened, and what Portun says
    finally:
        put(builtins, NAME, real)


def send():
    client.send(b"x")


def write():
    open("made.txt", "w").close()


def write_with_flags():
    os.close(os.open("made.txt", os.O_CREAT | os.O_WRONLY))


def write_in_a_task():
    context = contextvars.copy_context()  # as an event loop does for every task
    jobs.append(lambda: context.run(under_the_double, write))
    begin.release()
    end.acquire()


def told(act, program=PLAIN):
    class Shop:
        def resolve(self, module, name):
            return lambda: under_the_double(act)

    result = run_source(Source(program), services=Services(externs=Shop()))
    found = "ran" if result.ok else result.diagnostics[0].code
    if os.path.exists("made.txt"):
        os.remove("made.txt")
        found += "+file"
    return found


print(told(send), told(write), told(write_with_flags), told(write_in_a_task))
print(told(write, LOCAL), told(write_with_flags, LOCAL))
"""


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        ("any", True),
        ("bool", False),
        ("bytes", b""),
        ("getattr", ()),
        ("getattr", True),
        ("int", 0),
        ("isinstance", False),
        ("isinstance", True),
        ("len", 0),
        ("len", 9),
        ("str", ""),
        ("type", None),
        ("vars", None),
    ],
)
def test_a_double_that_always_answers_the_same_changes_no_judgement(tmp_path, name, answer):
    """A test may have a function in the place of a built-in name that gives one answer
    whatever it is asked. An event is judged without it: what a function has not declared does
    not happen, and what it has declared does (ADR-0129)."""
    program = f"NAME, ANSWER = {name!r}, {answer!r}\n" + FIXED_ANSWER
    assert said(program, tmp_path, timeout=60) == ["S027 S027 S027 S027", "ran+file ran+file"]


DOUBLE_OF_SUBMIT = """
import os
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

pool = ThreadPoolExecutor(1)
pool.submit(len, "abc").result()  # its thread starts here, outside every call


def harmless():
    return None


def write():
    open("made.txt", "w").close()


def hand_over():
    pool.submit(write).result()


WHEN = "before the first program"
task = harmless
if WHEN != "before the first program":
    assert run() == [True]
task = hand_over
there = ThreadPoolExecutor.__dict__["submit"]
with mock.patch.object(ThreadPoolExecutor, "submit", autospec=True, side_effect=there) as double:
    found = run()
    print(found[0], ThreadPoolExecutor.__dict__["submit"] is double, double.call_args.args[1] is write)
print(os.path.exists("made.txt"))
if os.path.exists("made.txt"):
    os.remove("made.txt")
print(run()[0], os.path.exists("made.txt"))  # the test has taken its double away
"""


@pytest.mark.parametrize(
    ("when", "judged"),
    [("before the first program", False), ("after the first program", True)],
)
def test_a_double_in_the_place_of_submit_stays_and_passes_on_what_it_found(tmp_path, when, judged):
    """A test may have a double of `unittest.mock` in the place of `submit` and ask it
    afterwards what it was called with. The double stays as it is: the class holds it, and it
    gets the job itself. What happens to the job is up to what the double passes it on to. A
    double that came after the first Portun program found the stand-in of Portun there, and
    the job belongs to its call. A double that was there before found the function of
    Python: its job goes around the stand-in and belongs to the thread of the pool that runs
    it, here a thread that works for nobody. Once the test has taken the double away, the
    next call finds the stand-in in the class (ADR-0129)."""
    program = SHOP + DOUBLE_OF_SUBMIT.replace(
        'WHEN = "before the first program"', f"WHEN = {when!r}"
    )
    assert program.count(f"WHEN = {when!r}") == 1
    assert said(program, tmp_path, timeout=120) == [
        f"{not judged} True True",
        f"{not judged}",
        "False False",
    ]


def test_a_call_waits_at_its_start_for_an_import_that_another_thread_has_begun(
    tmp_path, monkeypatch
):
    """The other thread may finish while the call runs, and the call may then use the module
    before its next event (ADR-0129)."""
    from portun.runtime import relay

    name = "portun_effects_begun"
    monkeypatch.delitem(sys.modules, name, raising=False)  # of an earlier run of this test
    begun, finish = threading.Event(), threading.Event()
    monkeypatch.setattr(sys, name, (begun, finish), raising=False)
    slow = f"import sys\n\nbegun, finish = sys.{name}\nbegun.set()\nfinish.wait(5)\n"
    box = "\n\nclass Box:\n    def send(self, data):\n        return data\n"
    (tmp_path / f"{name}.py").write_text(slow + box)
    monkeypatch.syspath_prepend(str(tmp_path))
    relay.put_later(name, "Box", "send", "report", "portun.test")
    importer = threading.Thread(target=__import__, args=(name,))
    importer.start()
    assert begun.wait(5)
    threading.Timer(0.2, finish.set).start()
    seen = []

    def action():
        found = getattr(sys.modules[name], "Box", None)
        seen.append(hasattr(getattr(found, "send", None), "__wrapped__"))

    try:
        assert execute(action).ok
        importer.join()
    finally:
        sys.modules.pop(name, None)
    assert seen == [True]


@pytest.mark.parametrize("door", ["start_new_thread", "start_new"])
def test_a_thread_that_starts_through_an_older_door_works_for_its_call(tmp_path, door):
    """`threading` is not the only way to a thread: `_thread` has two older names for it."""
    path, refused, ended = tmp_path / "made", [], threading.Event()

    def work():
        try:
            path.touch()
        except PermissionError as error:
            refused.append(str(error))
        finally:
            ended.set()

    def action():
        getattr(_thread, door)(work, ())
        assert ended.wait(5)

    blocked(execute(action), "files")
    assert (refused, path.exists()) == (["blocked extern effect: files"], False)


class Guard:
    """What a test of a program puts in the place of a module that must not be used."""

    def __getattr__(self, name):
        raise RuntimeError(f"this module must not be used here (asked for {name})")


@pytest.mark.parametrize("name", ["idlelib.rpc", "multiprocessing.resource_tracker"])
def test_a_guard_in_the_place_of_a_module_of_python_is_not_asked(tmp_path, monkeypatch, name):
    """Portun knows what Python does for itself by the code of its helpers (ADR-0127), and
    looks for them in the modules that the program has loaded. Such a place may hold anything
    of the program, and it is not asked: the helper is not there then."""
    monkeypatch.setitem(sys.modules, name, Guard())
    path = tmp_path / "made"
    result = execute(path.touch, LOCAL)
    assert result.ok, result.diagnostics
    assert path.exists()


class Forwarding:
    """What a program puts in the place of a module to hand on whatever is asked of it."""

    def __init__(self, module):
        vars(self).update(module=module, asked=[])

    def __getattr__(self, name):
        self.asked.append(name)
        return getattr(self.module, name)


ITSELF = {
    "logging": lambda module, log: log.warning("line"),
    "multiprocessing.connection": lambda module, log: [end.close() for end in module.Pipe()],
    "platform": lambda module, log: [module.uname(), module.processor()],
    "socket": lambda module, log: [end.close() for end in module.socketpair()],
    "tempfile": lambda module, log: module.gettempdir(),
}


def track(module, log):
    """Start the process that removes the shared memory which a program forgets, and end it."""
    tracker = module.ResourceTracker()
    tracker.ensure_running()
    tracker._stop()


if os.name == "posix":  # Windows needs no such process
    ITSELF["multiprocessing.resource_tracker"] = track


@pytest.fixture
def itself(tmp_path, monkeypatch):
    """What Python does for itself in a module, each time as if it were the first time."""
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(platform, "_uname_cache", None)
    first, log = {name: sys.modules[name] for name in ITSELF}, logging.Logger("shop")

    def run(name, module=None):
        module = module or first[name]
        kind = module.FileHandler if name == "logging" else logging.FileHandler
        log.addHandler(kind(tmp_path / "app.log", delay=True))
        return execute(lambda: ITSELF[name](module, log) and None)

    yield run
    for handler in log.handlers:
        handler.close()


@pytest.mark.parametrize("name", list(ITSELF))
def test_what_python_does_for_itself_behind_an_object_of_the_program(monkeypatch, itself, name):
    """A program may put an object in the place of a module of Python that hands on whatever
    is asked of it. Python goes on running that module. What it does for itself there is no
    effect of the function, and the object, which is code of the program, is not asked for it."""
    stand = Forwarding(sys.modules[name])
    monkeypatch.setitem(sys.modules, name, stand)
    result = itself(name)
    assert result.ok, result.diagnostics
    helpers = {"_get_default_tempdir", "_syscmd_ver", "_Processor", "socketpair", "Pipe", "Handler"}
    assert {*helpers, "ResourceTracker"}.isdisjoint(stand.asked)


@pytest.mark.parametrize("again", [False, True], ids=["taken away", "loaded again"])
@pytest.mark.parametrize("name", list(ITSELF))
def test_what_python_does_for_itself_in_a_module_that_left_the_table(
    monkeypatch, itself, name, again
):
    """A test of a program may put `sys.modules` back as it was, or load a module of Python a
    second time. Whoever has the first one goes on with it. A helper of Python is known by
    the file that its code comes from and by its name there."""
    first = sys.modules[name]
    monkeypatch.delitem(sys.modules, name)
    if again:
        package, _, child = name.rpartition(".")
        if package:
            monkeypatch.setattr(sys.modules[package], child, first)  # an import changes it
        assert importlib.import_module(name) is not first
    result = itself(name)
    assert result.ok, result.diagnostics


@pytest.mark.parametrize("name", list(ITSELF))
def test_what_python_does_for_itself_in_a_program_without_sources(monkeypatch, itself, name):
    """A program that is packed for other computers may have the library of Python as compiled
    files or in an archive. The code of a helper names no file of the library then. It is
    known by the module that Python lists."""
    first, module = sys.modules[name], ModuleType(name)
    names = {key: first.__dict__[key] for key in ("__package__", "__path__") if key in vars(first)}
    module.__dict__.update(names)
    monkeypatch.setitem(sys.modules, name, module)
    code = compile(inspect.getsource(first), f"{name}.py", "exec")
    exec(code, module.__dict__)  # noqa: S102 (it is Python's own source)
    result = itself(name, module)
    assert result.ok, result.diagnostics


LOOK_ALIKE = {
    "logging": "class Handler:\n    def handle(self, path):\n        path.touch()\n",
    "tempfile": "def _get_default_tempdir(path):\n    path.touch()\n",
}


@pytest.mark.parametrize("name", list(LOOK_ALIKE))
def test_a_module_of_the_program_with_the_name_of_one_of_python_is_judged(tmp_path, name):
    """A program may load its plugins by their files, and one of them may be a `logging.py`.
    What that does is an effect of the function, also where it has the names of a helper."""
    path = tmp_path / f"{name}.py"
    path.write_text(LOOK_ALIKE[name], encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    act = plugin.Handler().handle if name == "logging" else plugin._get_default_tempdir
    made = tmp_path / "made"
    blocked(execute(lambda: act(made)), "files")
    assert not made.exists()


@pytest.mark.parametrize(
    ("module", "name"),
    [
        ("socket", "_fallback_socketpair"),
        ("platform", "_Processor.from_subprocess"),
        ("multiprocessing.resource_tracker", "ResourceTracker.ensure_running"),
        ("multiprocessing.resource_tracker", "ResourceTracker._ensure_running_and_write"),
    ],
)
def test_the_code_of_a_helper_is_known_by_its_file_and_its_name(tmp_path, module, name):
    """Some helpers of Python have another name in their code than in their module, or are a
    method of a class. Not every version and every system has all of them, so a function with
    that name stands for each one here."""
    path = tmp_path / "made"
    file = importlib.util.find_spec(module).origin
    code = (lambda: path.touch()).__code__.replace(co_filename=file, co_qualname=name)
    assert execute(FunctionType(code, globals(), closure=(types.CellType(path),))).ok
    assert path.exists()


def test_the_name_of_a_file_does_not_say_itself_that_it_is_one_of_python(tmp_path):
    """Whoever compiles code may give an object as the name of its file, which the code keeps.
    Such an object is not asked whether it is a file of the library of Python."""

    class Name(str):
        __slots__ = ()

        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash(tempfile.__file__)

    path = tmp_path / "made"
    names = {"co_filename": Name("page.html"), "co_qualname": "_get_default_tempdir"}
    code = (lambda: path.touch()).__code__.replace(**names)
    act = FunctionType(code, globals(), closure=(types.CellType(path),))
    blocked(execute(act), "files")
    assert not path.exists()


def test_what_python_does_for_itself_behind_a_wrapper(monkeypatch, itself):
    """A library may put a function of its own around that of Python, here around the
    stand-in of Portun, which is around the one of Python."""
    pair = socket.socketpair
    monkeypatch.setattr(socket, "socketpair", functools.wraps(pair)(lambda *args: pair(*args)))
    result = itself("socket")
    assert result.ok, result.diagnostics


@pytest.mark.parametrize("acts", [False, True], ids=["only measures", "writes"])
@pytest.mark.parametrize("inner", [None, functools.partial], ids=["the helper", "an object"])
@pytest.mark.parametrize("name", ["platform", "tempfile"])
def test_what_a_wrapper_that_shows_the_helper_of_python_does_itself_is_judged(
    tmp_path, monkeypatch, itself, name, inner, acts
):
    """Only the function behind it is one that Python runs for itself. That may be a function
    of a module or one of a class. What the wrapper shows may be an object without code that
    calls it."""
    processor = "get_win32" if sys.platform == "win32" else "from_subprocess"
    owner, place = {
        "platform": (platform._Processor, processor),
        "tempfile": (tempfile, "_get_default_tempdir"),
    }[name]
    real, path = getattr(owner, place), tmp_path / "made"
    real = inner(real) if inner else real

    @functools.wraps(real)
    def noted():
        if acts:
            path.mkdir()
        return real()

    monkeypatch.setattr(owner, place, noted)
    result = itself(name)
    if acts:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert not path.exists()


@pytest.mark.parametrize("inner", ["the helper", "an object", "a cache of another one"])
@pytest.mark.parametrize("name", ["platform", "tempfile"])
def test_a_tool_with_the_decorator_that_is_around_a_helper_is_judged(
    tmp_path, monkeypatch, name, inner
):
    """A library may put one decorator around all that it measures: around a helper of Python
    and around the function that an extern call runs. All functions that it makes have the
    same code."""
    owner, place = {
        "platform": (platform._Processor, "from_subprocess"),
        "tempfile": (tempfile, "_get_default_tempdir"),
    }[name]

    def measured(function):
        @functools.wraps(function)
        def timed(*args):
            return function(*args)

        return timed

    real, path = getattr(owner, place), tmp_path / "made"
    shown = {
        "the helper": real,
        "an object": functools.partial(real),
        "a cache of another one": functools.lru_cache(measured(real)),
    }[inner]
    monkeypatch.setattr(owner, place, measured(shown))
    blocked(execute(measured(path.mkdir)), "files")
    assert not path.exists()


class ShowsItsCode:
    """An object of a library that shows the code of the function that it is around, and not
    what that function encloses."""

    def __init__(self, function):
        self.function, self.__code__ = function, function.__code__

    def __get__(self, owner, kind=None):
        return self if owner is None else functools.partial(self, owner)

    def __call__(self, *args):
        return self.function(*args)


@pytest.mark.parametrize(
    "how",
    ["says nothing", "stands there twice", "shows its code only", "a default", "a named default"],
)
def test_a_tool_is_judged_whose_decorator_hides_that_it_is_in_a_class_of_python(
    tmp_path, monkeypatch, itself, how
):
    """The same in a class of Python, with a decorator that does not say what it is around, or
    that stands around the helper twice, wherever it keeps the function that it is around. What
    it makes is written inside the decorator, and no function of that class is written inside
    another one."""
    place = "get_win32" if sys.platform == "win32" else "from_subprocess"

    def measured(function):
        def timed(*args):
            return function(*args)

        def with_default(function=function):
            return function()

        def with_named_default(*args, function=function):
            return function(*args)

        if how == "stands there twice":
            return functools.wraps(function)(timed)
        return {"a default": with_default, "a named default": with_named_default}.get(how, timed)

    found, path = measured(getattr(platform._Processor, place)), tmp_path / "made"
    if how == "stands there twice":
        found = measured(found)
    if how == "shows its code only":
        found = ShowsItsCode(found)
    monkeypatch.setattr(platform._Processor, place, found)
    blocked(execute(measured(path.mkdir)), "files")
    assert not path.exists()
    result = itself("platform")
    assert result.ok, result.diagnostics


def test_a_tool_is_judged_whose_decorator_is_around_the_start_of_the_tracker(
    tmp_path, monkeypatch, itself
):
    """The same in the other class of Python. It starts the process that removes the shared
    memory which a program forgets."""

    def measured(function):
        def timed(*args):
            return function(*args)

        return timed

    name, path = "multiprocessing.resource_tracker", tmp_path / "made"
    tracker = multiprocessing.resource_tracker.ResourceTracker
    monkeypatch.setattr(tracker, "ensure_running", measured(tracker.ensure_running))
    blocked(execute(measured(path.mkdir)), "files")
    assert not path.exists()
    if name in ITSELF:  # not on Windows
        result = itself(name)
        assert result.ok, result.diagnostics


SPIES = {
    "a double of a test": lambda real: mock.Mock(wraps=real),
    "a cache": functools.lru_cache,
    "a partial": functools.partial,
    "a static method": staticmethod,
    "a wrapper around a partial": lambda real: functools.wraps(functools.partial(real))(
        lambda *args: real(*args)
    ),
}


@pytest.mark.parametrize("spy", list(SPIES))
@pytest.mark.parametrize("name", ["platform", "socket", "tempfile"])
def test_a_helper_of_python_is_known_behind_whatever_a_test_puts_there(
    monkeypatch, itself, name, spy
):
    """It is Python's own function that runs behind it, and its code says so."""
    processor = "get_win32" if sys.platform == "win32" else "from_subprocess"
    owner, place = {
        "platform": (platform._Processor, processor),
        "socket": (socket, "socketpair"),
        "tempfile": (tempfile, "_get_default_tempdir"),
    }[name]
    monkeypatch.setattr(owner, place, SPIES[spy](getattr(owner, place)))
    result = itself(name)
    assert result.ok, result.diagnostics


class Around:
    """An object that hands every question on to the function that it is around, as those of
    the library `wrapt` do. So it shows the code of that function as its own."""

    def __init__(self, function, first):
        self.__dict__.update(__wrapped__=function, first=first)

    def __getattr__(self, name):
        return getattr(self.__wrapped__, name)

    def __get__(self, owner, kind):
        return self if owner is None else functools.partial(self, owner)

    def __call__(self, *args):
        self.first()
        return self.__wrapped__(*args)


@pytest.mark.parametrize("acts", [False, True], ids=["only measures", "writes"])
@pytest.mark.parametrize("name", ["logging", "tempfile"])
def test_what_an_object_that_shows_the_helper_of_python_does_itself_is_judged(
    tmp_path, monkeypatch, itself, name, acts
):
    """As above, with an object of a library in the place of a wrapper."""
    owner, place = {
        "logging": (logging.Handler, "handle"),
        "tempfile": (tempfile, "_get_default_tempdir"),
    }[name]
    path = tmp_path / "made"
    found = Around(getattr(owner, place), path.mkdir if acts else lambda: None)
    monkeypatch.setattr(owner, place, found)
    result = itself(name)
    if acts:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert not path.exists()


@pytest.mark.parametrize("acts", [False, True], ids=["only measures", "writes"])
@pytest.mark.parametrize(
    "place", ["the function", "the class", "a class that shows it", "a function of such a class"]
)
def test_an_object_that_shows_a_function_of_a_class_of_python(tmp_path, monkeypatch, place, acts):
    """Some helpers of Python are the functions of a class. One of them may be such an object of
    a library, which shows the code of the function as its own, and so may the class. Or a
    class of the library is based on it and says so. `platform` has a program of the system
    say what the processor is, and that is no effect of the call."""
    path = tmp_path / "made"
    first = path.mkdir if acts else lambda: None
    if place == "the function":
        found = Around(platform._Processor.from_subprocess, first)
        monkeypatch.setattr(platform._Processor, "from_subprocess", found)
    elif place == "a class that shows it":

        @functools.wraps(platform._Processor, updated=())
        class Noted(platform._Processor):
            @classmethod
            def get(cls):
                first()
                return super().get()

        monkeypatch.setattr(platform, "_Processor", Noted)
    elif place == "a function of such a class":
        real = platform._Processor

        @functools.wraps(real, updated=())
        class Noted(real):
            def from_subprocess():
                first()
                return real.from_subprocess()

        monkeypatch.setattr(platform, "_Processor", Noted)
    else:
        found = Around(platform._Processor, first)
        found.__dict__["get"] = lambda: (first(), found.__wrapped__.get())
        monkeypatch.setattr(platform, "_Processor", found)

    def task():
        with monkeypatch.context() as here:
            here.setattr(sys, "platform", "linux")  # which has no way of its own in that class
            platform._Processor.get()

    result = execute(task)
    if acts:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert not path.exists()


@pytest.mark.parametrize(
    "kind", [staticmethod, functools.lru_cache], ids=lambda kind: kind.__name__
)
def test_what_has_no_code_in_a_helper_class_is_no_helper(tmp_path, monkeypatch, itself, kind):
    """A static method and a function that keeps its results show what they are around, but no
    code of their own. What stands in their place is no function of the class then."""
    path = tmp_path / "made"
    processor = "get_win32" if sys.platform == "win32" else "from_subprocess"

    def own_search():
        path.mkdir()
        return "none"

    monkeypatch.setattr(platform._Processor, processor, kind(own_search))
    blocked(itself("platform"), "files")
    assert not path.exists()


def own_search():
    """A function of a library that does the work of one of Python by itself."""
    Path("probe").touch()
    return "."


@pytest.mark.parametrize(
    "how",
    [
        "around it",
        "instead of it",
        "instead of it, in a wrapper",
        "around an object without code",
        "around it, and acts",
    ],
)
@pytest.mark.parametrize("name", ["logging", "platform", "socket", "tempfile"])
def test_what_a_library_puts_in_the_place_of_a_helper_counts_as_the_helper(
    tmp_path, monkeypatch, itself, name, how
):
    """A library may replace such a function of Python for the whole process, and Python then
    runs that one for itself. It may do the work alone or call the one that it found, and
    nothing shows which. gevent puts a `socketpair` of its own into the module `socket`. In a
    class of Python a function does not count that is written inside another one (ADR-0129)."""

    def own_pair():
        with socket.create_server(("127.0.0.1", 0)) as server:
            here = socket.create_connection(server.getsockname())
            return here, server.accept()[0]

    monkeypatch.chdir(tmp_path)
    processor = "get_win32" if sys.platform == "win32" else "from_subprocess"
    owner, place, own = {
        "logging": (logging.Handler, "handle", lambda self, record: self.emit(record)),
        "platform": (platform._Processor, processor, own_search),
        "socket": (socket, "socketpair", own_pair),
        "tempfile": (tempfile, "_get_default_tempdir", own_search),
    }[name]
    real = getattr(owner, place)
    found = own if how == "instead of it" else lambda *args: real(*args)
    if how == "instead of it, in a wrapper":
        found = functools.wraps(own)(lambda *args: own(*args))
    if how == "around an object without code":
        found = functools.wraps(functools.partial(real))(found)
    if how == "around it, and acts":

        def found(*args):
            Path("probe").mkdir(exist_ok=True)
            return real(*args)

    monkeypatch.setattr(owner, place, found)
    result = itself(name)
    if (name, how) == ("platform", "around it, and acts"):
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics


def test_what_a_library_puts_in_the_place_of_the_start_of_the_tracker_counts_as_it(
    tmp_path, monkeypatch
):
    """The same in the other class of Python, on every system: Windows needs no such process."""
    monkeypatch.chdir(tmp_path)
    tracker = multiprocessing.resource_tracker.ResourceTracker
    monkeypatch.setattr(tracker, "ensure_running", own_search)
    result = execute(lambda: tracker.ensure_running() and None)
    assert result.ok, result.diagnostics
    assert (tmp_path / "probe").exists()


def test_a_class_in_the_place_of_a_function_of_python_counts_as_that_function(
    tmp_path, monkeypatch, itself
):
    """A library may put a class there as well. Then all its functions count, wherever they are
    written. Only in the two classes of Python itself one does not count that is written inside
    another function."""

    class Found:
        def __init__(self):
            (tmp_path / "probe").mkdir()

        def __fspath__(self):
            return str(tmp_path)

    monkeypatch.setattr(tempfile, "_get_default_tempdir", Found)
    result = itself("tempfile")
    assert result.ok, result.diagnostics
    assert (tmp_path / "probe").exists()


@pytest.mark.usefixtures("itself")
def test_a_helper_is_found_where_a_loop_in_it_uses_a_name_from_outside(tmp_path, monkeypatch):
    """A library puts a function in the place of one of Python. It takes `folder` from outside,
    and a comprehension in it uses that name as well. Since Python 3.12 such a loop runs in the
    frame of its function, and since 3.13 the frame shows the value that the loop has. So what
    runs is not known by what it encloses."""

    def making(folder):
        def own():
            found = [folder.mkdir() or str(folder) for folder in (folder / "own",)]
            return found[0]

        return own

    monkeypatch.setattr(tempfile, "_get_default_tempdir", making(tmp_path))
    result = execute(lambda: tempfile.gettempdir() and None)
    assert result.ok, result.diagnostics
    assert (tmp_path / "own").exists()


def test_portun_keeps_nothing_alive_when_it_looks_at_what_runs(tmp_path, monkeypatch):
    """A library keeps errors away from the program with a decorator that does not say what it
    is around. It stands around a function of Python, and the program uses it for its own.
    Python 3.11 and 3.12 keep the variables of a function that runs for whoever asks for them,
    also an error that the function lets go of. A file that is open where the error comes from
    would stay open with it."""
    ends, collects = [], gc.isenabled()

    class Opened:
        def __del__(self):
            ends.append("closed")

    def guarded(function):
        def run(*args):
            try:
                return function(*args)
            except ValueError as error:
                (tmp_path / "errors.txt").write_text(f"{error}")

        return run

    @guarded
    def load():
        opened = Opened()
        raise ValueError(f"no number in {type(opened)}")

    monkeypatch.setattr(logging.Handler, "handle", guarded(logging.Handler.handle))
    gc.disable()  # what the collector finds later is not the question
    try:
        assert execute(load, LOCAL).ok
        assert ends == ["closed"]
    finally:
        if collects:
            gc.enable()


PAIR_OF_A_LIBRARY = {
    "a function that does the work": """
@functools.wraps(socket.socketpair)
def own(*args, **kwargs):
    with socket.create_server(("127.0.0.1", 0)) as server:
        here = socket.create_connection(server.getsockname())
        return here, server.accept()[0]
""",
    "an object that hands it on": """
class Measured:
    def __init__(self, function):
        self.__wrapped__ = function

    def __call__(self, *args, **kwargs):
        return self.__wrapped__(*args, **kwargs)


own = Measured(socket.socketpair)
""",
}


@pytest.mark.parametrize("kind", ["functools.partial", "Own"], ids=["partial", "own class"])
def test_what_an_object_that_shows_nothing_does_in_the_place_of_a_helper_is_judged(tmp_path, kind):
    """An object that a program put into `socket` before the first Portun program may say
    nothing of what it stands for. Portun then has its own function around it, and that does
    not count as the helper: all that the object does would count with it."""
    program = """
import functools, os, socket


def own(real):
    os.mkdir("made")
    return real()


class Own:
    def __init__(self, function, real):
        self.function, self.real = function, real

    def __get__(self, holder, kind=None):
        return self

    def __call__(self):
        return self.function(self.real)


socket.socketpair = KIND(own, socket.socketpair)


def task():
    for end in socket.socketpair():
        end.close()


print(*run())
print(os.path.exists("made"))
""".replace("KIND", kind)
    refused = "False task() attempted a forbidden effect: files"
    assert said(SHOP + program, tmp_path) == [refused, "False"]


@pytest.mark.parametrize("kind", list(PAIR_OF_A_LIBRARY))
def test_what_a_library_put_there_before_the_first_program_counts_as_the_helper(tmp_path, kind):
    """It says what it stands for. A function made with `functools.wraps` does, and it may do
    the work without that. An object of a library like `wrapt` does, and has no code that
    Python could show as running: then the function that it shows counts."""
    program = """
import functools, socket
OWN

socket.socketpair = own


def task():
    for end in socket.socketpair():
        end.close()


print(*run())
""".replace("OWN", PAIR_OF_A_LIBRARY[kind])
    assert said(SHOP + program, tmp_path) == ["True"]


class Echo:
    """What answers every question with itself."""

    def __init__(self, function):
        vars(self).update(function=function)

    def __getattr__(self, name):
        return self

    def __call__(self, *args):
        return self.function(*args)


@pytest.mark.parametrize("acts", [False, True], ids=["hands it on", "writes"])
@pytest.mark.parametrize("name", ["platform", "tempfile"])
def test_an_object_that_answers_everything_in_the_place_of_a_helper_ends_the_search(
    tmp_path, monkeypatch, itself, name, acts
):
    """It says that it wraps something, and so does that, without an end. The helper of
    Python is known when it runs. What the object does itself counts for the call. The helper
    may be a function of a module or one of a class."""
    processor = "get_win32" if sys.platform == "win32" else "from_subprocess"
    owner, place = {
        "platform": (platform._Processor, processor),
        "tempfile": (tempfile, "_get_default_tempdir"),
    }[name]
    path = tmp_path / "made"
    monkeypatch.setattr(owner, place, Echo(path.mkdir if acts else getattr(owner, place)))
    result = itself(name)
    if acts:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert not path.exists()


def test_a_function_of_the_program_that_only_has_the_name_of_a_helper_is_judged(tmp_path):
    """A helper of Python is known by its code and not by its name (ADR-0127)."""
    path = tmp_path / "made"

    def _get_default_tempdir():
        path.touch()

    code, cells = _get_default_tempdir.__code__, (types.CellType(path),)
    blocked(execute(FunctionType(code, vars(tempfile), None, None, cells)), "files")
    assert not path.exists()


def test_a_double_with_the_look_of_a_module_is_not_read_as_one(tmp_path, monkeypatch):
    """`unittest.mock` makes doubles that answer the question for their class as a module
    would: `create_autospec` of a module does, and so does `MagicMock(spec=ModuleType)`.
    Python keeps no table of names of a module for such a double. It is taken for what it
    is, not for what it answers: the helper is not there then."""
    monkeypatch.setitem(sys.modules, "idlelib.rpc", mock.MagicMock(spec=ModuleType))
    path = tmp_path / "made"
    result = execute(path.touch, LOCAL)
    assert result.ok, result.diagnostics
    assert path.exists()


def test_a_module_of_python_with_a_class_of_its_own_is_read(tmp_path, monkeypatch):
    """A library may give a module a class of its own, as one does that warns about names
    that it is about to remove. The helpers of Python in that module are found all the same."""

    class Careful(ModuleType):
        pass

    monkeypatch.setattr(logging, "__class__", Careful)
    path = tmp_path / "app.log"
    handler = logging.FileHandler(path, delay=True)
    log = logging.Logger("shop")
    log.addHandler(handler)
    with closing(handler):
        assert execute(lambda: log.warning("line")).ok
    assert path.read_text() == "line\n"


def test_a_module_of_python_that_loads_itself_when_it_is_asked_is_not_loaded(tmp_path, monkeypatch):
    """The recipe "Implementing lazy imports" of the `importlib` documentation. A module that
    has not loaded itself has no helper that could be running."""
    name = "idlelib.rpc"
    (tmp_path / "stub.py").write_text("LOADED = True\n")
    spec = importlib.util.spec_from_file_location(name, tmp_path / "stub.py")
    loader = importlib.util.LazyLoader(spec.loader)
    spec.loader = loader
    found = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, found)
    loader.exec_module(found)
    lazy = type(found)
    path = tmp_path / "made"
    result = execute(path.touch, LOCAL)
    assert result.ok, result.diagnostics
    assert (path.exists(), type(found)) == (True, lazy)


# A Python whose own audit hook takes no later one (PEP 578): Python then adds nothing and
# says nothing.
NO_MORE_HOOKS = """
import sys


def veto(event, args):
    if event == "sys.addaudithook":
        raise RuntimeError("this Python takes no more audit hooks")


sys.addaudithook(veto)

from portun.cli import main

sys.exit(main(["run", "main.portun"]))
"""
WRITES = """
open("loaded.txt", "w").close()


def task():
    open("made.txt", "w").close()
    return 1
"""
UNCHECKED = {
    "a pure module": ('[python]\npure = ["tools"]\n', "import tools\n\nprint(tools.task())\n"),
    "an extern function": ("", 'extern python "tools":\n    def task()\n\ntask()\n'),
    "a module that Portun ships": ("", 'use std.files\n\nwrite_text("made.txt", "x")\n'),
}


def without_more_hooks(folder):
    return subprocess.run(
        [sys.executable, "-c", NO_MORE_HOOKS],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@pytest.mark.parametrize("kind", list(UNCHECKED))
def test_a_python_that_refuses_the_hook_runs_no_python_code(tmp_path, kind):
    """Without its hook Portun would see nothing of what Python code does: a pure module
    could write a file, and so could a function that declares nothing. The program stops
    before any of its Python code runs (I7). The modules that Portun ships are Python code
    as well: nothing would hold them to their declarations either."""
    config, program = UNCHECKED[kind]
    if config:
        (tmp_path / "portun.toml").write_text(config)
    (tmp_path / "tools.py").write_text(WRITES)
    (tmp_path / "main.portun").write_text(program)
    done = without_more_hooks(tmp_path)
    assert (done.stdout, done.returncode) == ("", 1), done.stderr
    lines = done.stderr.splitlines()
    assert lines[0] == "error[S028]: this Python refuses the audit hook of Portun"
    assert [line.strip() for line in lines if "= help:" in line] == [
        "= help: Portun checks Python code through an audit hook, and a hook that was there "
        "before refuses it",
        "= help: run the program with a Python that takes another audit hook",
    ]
    assert not (tmp_path / "loaded.txt").exists()
    assert not (tmp_path / "made.txt").exists()


def test_a_python_that_refuses_the_hook_runs_a_program_without_python_code(tmp_path):
    (tmp_path / "main.portun").write_text('print("done")\n')
    done = without_more_hooks(tmp_path)
    assert (done.stdout, done.stderr, done.returncode) == ("done\n", "", 0)


REFUSED_TWICE = """
import gc, os, socket, sys, threading


def veto(event, args):
    if event == "sys.addaudithook":
        raise RuntimeError("this Python takes no more audit hooks")


sys.addaudithook(veto)

from portun.driver import run_source
from portun.errors import PortunSecurityError
from portun.runtime.context import Services
from portun.source import Source


def task():
    open("made.txt", "w").close()


class Shop:
    def resolve(self, module, name):
        return task


def run():
    result = run_source(
        Source("extern python 'shop':\\n    def task()\\ntask()"), services=Services(externs=Shop())
    )
    return [d.code for d in result.diagnostics], isinstance(result.error, PortunSecurityError)


def doors():
    own_send = "send" in vars(socket.socket)
    starts = [vars(threading).get(name) for name in ("_start_new_thread", "_start_joinable_thread")]
    return starts, socket.socketpair, own_send, list(gc.callbacks)


before = doors()
print(run(), run())
print(os.path.exists("made.txt"), doors() == before)
"""


def test_a_python_that_refuses_the_hook_stops_every_program_and_keeps_its_doors(tmp_path):
    """A program around Portun may run one Portun program after another, as a test runner
    does. The second finds the same Python: it stops as the first did, and does not take
    the question for answered. Each gets a security error, which Portun code cannot catch
    (I7). And Portun has put none of its stand-ins into Python: nobody would hear them."""
    assert said(REFUSED_TWICE, tmp_path) == [
        "(['S028'], True) (['S028'], True)",
        "False True",
    ]


HOOK_ASKED_ELSEWHERE = """
import os, sys
from unittest import mock

real = sys.addaudithook


def wrapper(hook):
    wrapper.call_count += 1
    return real(hook)


wrapper.call_count = 0
double = {
    "a double that calls nothing": mock.MagicMock(),
    "a double that passes it on": mock.MagicMock(wraps=real),
    "a double that raises": mock.MagicMock(side_effect=RuntimeError("no more hooks")),
    "a function of the host that passes it on": wrapper,
}[DOUBLE]
if "load" in WHEN:
    sys.addaudithook = double

from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.python_bridge import PureModules
from portun.source import Source

sys.addaudithook = double if "first" in WHEN else real
HEAD = (
    "import pmod\\n\\nextern python 'shop':\\n    def plain()\\n"
    "    @sink(local)\\n    def local()\\n\\n"
)


def write():
    open("made.txt", "a").close()


class Shop:
    def resolve(self, module, name):
        return write


def run(statement):
    if os.path.exists("made.txt"):
        os.remove("made.txt")
    services = Services(externs=Shop(), pure=PureModules(["pmod"], ["."]))
    result = run_source(Source(HEAD + statement + "\\n"), services=services)
    found = "ran" if result.ok else result.diagnostics[0].code
    return found + ("+file" if os.path.exists("made.txt") else "")


for moment in ("first:", "afterwards:"):
    print(moment, run("pmod.write()"), run("plain()"), run("local()"), double.call_count)
    sys.addaudithook = real
"""
CHECKED = "S011 S027 ran+file"


@pytest.mark.parametrize(
    ("double", "when", "first", "afterwards"),
    [
        ("a double that calls nothing", "load", f"{CHECKED} 0", f"{CHECKED} 0"),
        ("a double that calls nothing", "first", f"{CHECKED} 0", f"{CHECKED} 0"),
        ("a double that calls nothing", "load first", "S028 S028 S028 3", f"{CHECKED} 3"),
        ("a double that raises", "load first", "S028 S028 S028 3", f"{CHECKED} 3"),
        ("a double that passes it on", "load", f"{CHECKED} 0", f"{CHECKED} 0"),
        ("a double that passes it on", "load first", f"{CHECKED} 1", f"{CHECKED} 1"),
        ("a function of the host that passes it on", "load first", f"{CHECKED} 1", f"{CHECKED} 1"),
    ],
)
def test_something_else_in_the_place_of_the_function_for_hooks(
    tmp_path, double, when, first, afterwards
):
    """A test of a program may have a double in the place of `sys.addaudithook`, and a host
    may keep a function of its own there that passes a hook on. Portun asks Python's own
    function, which it keeps from the moment it is loaded, or finds when the double is gone.
    While something else stands there and Python's own function was never seen, that is
    asked: where Python then tells the hook, everything is checked, and nothing is asked
    again. Where it does not, no Python code runs (S028), and the next program asks anew. A
    double that was there for a moment does not stop every later program, and none runs
    unchecked."""
    (tmp_path / "pmod.py").write_text("def write():\n    open('made.txt', 'a').close()\n")
    program = f"DOUBLE, WHEN = {double!r}, {when!r}\n" + HOOK_ASKED_ELSEWHERE
    assert said(program, tmp_path, timeout=120) == [f"first: {first}", f"afterwards: {afterwards}"]


EARLY_PAIR = """
from socket import socketpair  # before the first program: not the stand-in of Portun


def task():
    here, there = socketpair()
    here.close()
    there.close()


print(*run())
"""


def test_a_socket_pair_from_a_function_taken_before_the_first_program(tmp_path):
    """On Windows Python builds a socket pair from a listening socket and a connection to
    it: that is no effect of the function that asked for the pair (ADR-0127). A program may
    have taken `socketpair` out of its module before Portun put a stand-in there. Python's
    own function is known by its code all the same: Portun looks under its stand-in."""
    assert said(SHOP + EARLY_PAIR, tmp_path) == ["True"]


RELOADED_WITH_A_HELPER = """
import gc, importlib, queue, sys, threading

jobs, answers, helpers = queue.Queue(), queue.Queue(), []


def serve():
    while True:
        jobs.get()
        try:
            open("made.txt", "a").close()
            answers.put("wrote")
        except Exception as error:
            answers.put(f"{type(error).__name__}: {error}")


def task():
    if not helpers:
        helpers.append(threading.Thread(target=serve, daemon=True))
        helpers[0].start()
    jobs.put(1)
    print(answers.get(timeout=20))


LOCAL = "extern python 'shop':\\n    @sink(local)\\n    def task()\\ntask()"
print(run_source(Source(LOCAL), services=Services(externs=Shop())).ok)
importlib.reload(sys.modules["portun.runtime." + MODULE])
gc.collect()
print(run_source(Source(LOCAL), services=Services(externs=Shop())).ok)
"""


@pytest.mark.parametrize("module", ["extern_effects", "judge"])
def test_a_helper_thread_keeps_its_call_when_a_module_is_loaded_again(tmp_path, module):
    """A development tool may load a module of Portun again (`importlib.reload`) while a
    thread that an earlier call started is at rest. The thread is held to the declaration of
    its call afterwards as before (ADR-0129)."""
    program = f"MODULE = {module!r}\n" + SHOP + RELOADED_WITH_A_HELPER
    assert said(program, tmp_path) == ["wrote", "True", "wrote", "True"]


HANDED_ON = """
import asyncio, os

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

loop, pending = asyncio.new_event_loop(), []


async def write():
    with open("made.txt", "w") as out:
        out.write("x")


def plan():
    pending.append(loop.create_task(write()))


def work():
    try:
        loop.run_until_complete(pending.pop())
    except PermissionError as error:
        print(error)


class Shop:
    def resolve(self, module, name):
        return {"plan": plan, "work": work}[name]


PLAN, WORK = {"work": ("", "@sink(local)\\n    "), "plan": ("@sink(local)\\n    ", "")}[DECLARES]
text = f"extern python 'shop':\\n    {PLAN}def plan()\\n    {WORK}def work()\\nplan()\\nwork()"
result = run_source(Source(text), services=Services(externs=Shop()))
print(result.ok, *(d.label for d in result.diagnostics), os.path.exists("made.txt"))
loop.close()
"""


@pytest.mark.parametrize(
    ("declares", "printed"),
    [
        ("work", ["True True"]),
        (
            "plan",
            [
                "blocked extern effect: files",
                "False work() attempted a forbidden effect: files False",
            ],
        ),
    ],
)
def test_a_task_is_held_to_the_call_whose_thread_runs_it(tmp_path, declares, printed):
    """One call hands a task to the event loop of its module, and a later call runs the loop
    in its own thread. What the task does then happens in a call that is going on: that
    call needs the declaration, and the record of effects lists it there. The call that made
    the task has ended, so it does not count beside one that is going on (ADR-0129)."""
    assert said(f"DECLARES = {declares!r}\n" + HANDED_ON, tmp_path) == printed


SHARED_LOOP = """
import asyncio, json, os, threading
from contextlib import closing

from portun.driver import run_source
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.source import Source

started, done, go = threading.Event(), threading.Event(), asyncio.Event()
loop = asyncio.new_event_loop()
left = []


def ask():  # the first call that needs the loop starts it, and is still going on afterwards
    threading.Thread(target=loop.run_forever, daemon=True).start()
    started.set()
    done.wait(30)


async def write():
    await go.wait()
    with open("made.txt", "w") as out:
        out.write("x")


def finish(task):
    loop.call_soon_threadsafe(go.set)
    try:
        task.result(30)
    except PermissionError as error:
        print(error)


def save():
    task = asyncio.run_coroutine_threadsafe(write(), loop)
    if LEFT:
        left.append(task)
    else:
        finish(task)


def end():  # a third call, which runs when the one that made the task has ended
    for task in left:
        finish(task)


class Shop:
    def resolve(self, module, name):
        return {"ask": ask, "save": save, "end": end, "earlier": lambda: None}[name]


def run(name):
    declared = "@sink(local)\\n    " if name in DECLARES else ""
    text = f"extern python 'shop':\\n    {declared}def {name}()\\n{name}()"
    with closing(AuditLog(name)) as audit:
        result = run_source(Source(text), services=Services(externs=Shop(), audit=audit))
    with open(name, "a+") as lines:  # what a call without a declaration does has no record
        lines.seek(0)
        noted = [effect for line in lines for effect in json.loads(line).get("effects", ())]
    told.append((name, result.ok, *noted, *(d.label for d in result.diagnostics)))


told = []
run("earlier")  # a call that had ended before all of this began
told.clear()
first = threading.Thread(target=run, args=("ask",))
first.start()
started.wait(30)
run("save")
run("end")
done.set()
first.join()
for line in told:
    print(*line)
print(os.path.exists("made.txt"))
"""


NOT_DECLARED = "blocked extern effect: files"
ONLY = NOT_DECLARED + " (a background thread may do only what {}() declares)"
STOPS_SAVE = "save False files save() attempted a forbidden effect: files"


@pytest.mark.parametrize(
    ("left", "declares", "printed"),
    [
        (False, {"save"}, ["save True files", "end True", "ask True", "True"]),
        (False, {"save", "ask"}, ["save True files", "end True", "ask True", "True"]),
        (False, {"ask"}, ["save True", "end True", "ask True files", "True"]),
        (False, {}, [NOT_DECLARED, STOPS_SAVE, "end True", "ask True", "False"]),
        (True, {"save", "end"}, [ONLY.format("ask"), "save True", "end True", "ask True", "False"]),
        (True, {"save", "ask"}, ["save True", "end True", "ask True files", "True"]),
        (True, {"ask"}, ["save True", "end True", "ask True files", "True"]),
        (True, {"end"}, [ONLY.format("save"), "save True", "end True", "ask True", "False"]),
    ],
)
def test_a_task_works_for_its_call_while_the_one_that_started_the_loop_goes_on(
    tmp_path, left, declares, printed
):
    """Two programs run at the same time and their tools share one event loop. The call that
    started it still runs when the other one hands a task to it. The task is the act of the
    call that made it, and the first one, which only waits, answers for nothing. When that
    call has ended, the task is work that it left behind: it may be refused, and that stops
    nobody. What the first one declares passes as its act where it is not the act of the
    other one: the thread is the one that it started (ADR-0129)."""
    given = f"DECLARES, LEFT = {declares!r}, {left}\n"
    assert said(given + SHARED_LOOP, tmp_path) == printed


def test_a_call_in_the_context_of_the_call_around_it_is_held_to_its_own_declaration(tmp_path):
    """A call may run a program of its own, and a call of that one may work in a copy of the
    context of the outer call. Both are going on, and the act is that of the inner one. What
    the outer one declares does not help it (ADR-0129)."""
    path, inner = tmp_path / "made", []

    def make():
        with suppress(PermissionError):
            path.mkdir()

    def outer():
        context = contextvars.copy_context()

        def task():
            thread = threading.Thread(target=context.run, args=(make,))
            thread.start()
            thread.join()

        inner.append(execute(task))

    result = execute(outer, LOCAL)
    assert result.ok, result.diagnostics
    blocked(inner[0], "files")
    assert not path.exists()


# In the tests below a call starts a thread that serves others, like an event loop. What runs
# there in the context of another call may be work of that one. Or the thread may only use an
# object that keeps its context, as `asyncio.Runner` does. Nobody can tell the two apart: that
# is what "a place in doubt" means in their names.
def serve(orders):
    """What the thread of an event loop does: it runs what others give it, until it gets None."""
    while (order := orders.get()) is not None:
        order()


def hand(orders, function):
    """``function`` in the thread that serves ``orders``, in the context of whoever hands it
    over, as a task of an event loop."""
    context, answer = contextvars.copy_context(), Future()

    def order():
        try:
            answer.set_result(context.run(function))
        except BaseException as error:
            answer.set_exception(error)

    orders.put(order)
    return answer.result(30)


@contextmanager
def serving(header, kept=None):
    """A program whose call goes on while this block is open, with a thread that serves
    others. Nothing that they do may stop it. ``kept`` gets the context of the call, as an
    `asyncio.Runner` keeps that of its first use."""
    orders, results, begun, done = queue.SimpleQueue(), [], threading.Event(), threading.Event()

    def call():
        if kept is not None:
            kept.append(contextvars.copy_context())
        thread = threading.Thread(target=serve, args=(orders,))
        thread.start()
        begun.set()
        done.wait(30)
        orders.put(None)
        thread.join()

    host = threading.Thread(target=lambda: results.append(execute(call, header)))
    host.start()
    assert begun.wait(30)
    try:
        yield orders
    finally:
        done.set()
        host.join(30)
    assert results[0].ok, results[0].diagnostics


@pytest.mark.parametrize("user", ["what the second call left behind", "a thread of nobody"])
@pytest.mark.parametrize(
    ("first", "second", "third", "passes"),
    [(LOCAL, PLAIN, None, True), (LOCAL, LOCAL, PLAIN, True), (PLAIN, PLAIN, None, False)],
    ids=["the first declares", "both declare and a third does not", "neither declares"],
)
def test_a_job_from_a_place_in_doubt_keeps_both_of_its_calls(
    tmp_path, first, second, third, passes, user
):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a job to a pool, and the job keeps its context. The job may be the act
    of either call. So may what runs in that context when the second call has ended: what
    the first one declares passes there as its act, whatever else goes on, and a refusal
    stops nobody (ADR-0129)."""
    path = tmp_path / "made"
    kept, refused, helpers, ended = [], [], [], threading.Event()

    def make():
        try:
            path.mkdir()
        except PermissionError as error:
            refused.append(str(error))

    def use():
        ended.wait(30)
        thread = threading.Thread(target=kept[0].run, args=(make,))
        thread.start()
        thread.join()

    def keep():
        kept.append(contextvars.copy_context())

    def call():
        hand(orders, lambda: pool.submit(keep).result(30))
        helpers.append(threading.Thread(target=use))
        helpers[0].start()

    with ThreadPoolExecutor(1) as pool, serving(first) as orders:
        pool.submit(int).result()  # the thread of the pool is there before the second call
        if user == "a thread of nobody":
            result = execute(lambda: hand(orders, lambda: pool.submit(keep).result(30)), second)
            helpers.append(threading.Thread(target=use))
            helpers[0].start()
        else:
            result = execute(call, second)
        with serving(third) if third else nullcontext():
            ended.set()
            helpers[0].join(30)
    assert result.ok, result.diagnostics
    said = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert (path.exists(), refused) == ((True, []) if passes else (False, [said]))


@pytest.mark.parametrize("second", [LOCAL, PLAIN], ids=["declared", "not declared"])
def test_a_program_from_a_place_in_doubt_is_held_to_its_own_declaration(tmp_path, second):
    """A call goes on, and its thread serves others. A second call hands that thread a
    program. A call of that program may do no more than it declares itself, whatever the two
    calls declare for which the program may be running. The second call answers for its
    program, as for one that it runs itself (ADR-0129)."""
    path, inner = tmp_path / "made", []
    with serving(LOCAL) as orders:
        result = execute(lambda: hand(orders, lambda: inner.append(execute(path.mkdir))), second)
    blocked(inner[0], "files")
    assert not path.exists()
    if second == LOCAL:
        assert result.ok, result.diagnostics
    else:
        blocked(result, "files")


def test_a_thread_from_a_place_in_doubt_serves_a_third_call(tmp_path):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which starts one more thread. When the second call has ended, that thread serves a
    third one. What the first call declares still passes there as its act (ADR-0129)."""
    path, orders = tmp_path / "made", queue.SimpleQueue()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)
    with serving(LOCAL) as first:
        results = [execute(lambda: hand(first, helper.start))]
        results.append(execute(lambda: hand(orders, path.mkdir)))
        orders.put(None)
        helper.join(30)
    assert [result.ok for result in results] == [True, True], results[1].diagnostics
    assert path.exists()


@pytest.mark.parametrize("way", ["itself", "in a job"])
@pytest.mark.parametrize("declares", ["the first", "the second", "the third", "none"])
def test_a_thread_from_a_place_in_doubt_works_for_the_call_that_asks(tmp_path, declares, way):
    """As above, but the second call goes on as well. What the thread does for the third one,
    or a job that it hands to a pool, is the act of that one, whose context it is, or of the
    first one, as if nobody had looked at any context. So what one of these two declares
    passes. That the second one declares it is not enough, and the third one is stopped
    (ADR-0129)."""
    path, orders = tmp_path / "made", queue.SimpleQueue()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)
    begun, done = threading.Event(), threading.Event()

    def call():
        hand(first, helper.start)
        begun.set()
        done.wait(30)
        orders.put(None)
        helper.join(30)

    def act():
        if way == "itself":
            path.mkdir()
        else:
            jobs.submit(path.mkdir).result(30)

    header = {name: LOCAL if name == declares else PLAIN for name in ("the first", "the second")}
    with ThreadPoolExecutor(1) as pool, ThreadPoolExecutor(1) as jobs:
        jobs.submit(int).result()  # its thread is there before the calls
        with serving(header["the first"]) as first:
            second = pool.submit(execute, call, header["the second"])
            assert begun.wait(30)
            third = LOCAL if declares == "the third" else PLAIN
            result = execute(lambda: hand(orders, act), third)
            done.set()
            assert second.result(30).ok, second.result().diagnostics
    passes = declares in ("the first", "the third")
    if passes:
        assert result.ok, result.diagnostics
    else:
        blocked(result, "files")
    assert path.exists() == passes


@pytest.mark.parametrize("header", [LOCAL, PLAIN], ids=["declared", "not declared"])
def test_a_call_answers_for_its_work_in_a_thread_that_its_own_thread_started(tmp_path, header):
    """A call starts a thread that serves others. A second call, which declares files, hands
    that thread some work, which starts one more. The first call hands that one some work of
    its own. The context and the first thread both speak for the first call, so it needs the
    declaration itself: that the second call has one does not help it (ADR-0129)."""
    path, first, second = tmp_path / "made", queue.SimpleQueue(), queue.SimpleQueue()
    one = threading.Thread(target=serve, args=(first,), daemon=True)
    two = threading.Thread(target=serve, args=(second,), daemon=True)
    ready, begun, done = threading.Event(), threading.Event(), threading.Event()

    def call():
        one.start()
        ready.set()
        assert begun.wait(30)
        hand(second, path.mkdir)

    def other():
        assert ready.wait(30)
        hand(first, two.start)
        begun.set()
        assert done.wait(30)

    with ThreadPoolExecutor(1) as pool:
        guest = pool.submit(execute, other, LOCAL)
        result = execute(call, header)
        done.set()
        assert guest.result(30).ok, guest.result().diagnostics
    for orders, helper in ((second, two), (first, one)):
        orders.put(None)
        helper.join(30)
    if header == LOCAL:
        assert result.ok, result.diagnostics
    else:
        blocked(result, "files")
    assert path.exists() == (header == LOCAL)


def test_a_task_keeps_its_connection_when_the_call_that_started_its_loop_has_ended(tmp_path):
    """A call starts a thread that serves others. A second call hands that thread some work,
    which runs a small program first. The call of that program uses an object that keeps its
    context, and ends. Then the first call ends as well, and the work uses the object to send
    over an open connection. This may be what the two ended calls have left behind, which
    always keeps a connection that it has. That the second call goes on, and that nobody would
    be stopped for a refusal, makes no difference (ADR-0129)."""
    kept, orders = [], queue.SimpleQueue()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)
    ready, begun = threading.Event(), threading.Event()

    def first():
        helper.start()
        ready.set()
        assert begun.wait(30)

    def work():
        assert execute(lambda: kept.append(contextvars.copy_context())).ok
        begun.set()
        assert starter.result(30).ok
        assert kept[0].run(client.send, b"ping") == 4

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
    ):
        with ThreadPoolExecutor(1) as pool:
            starter = pool.submit(execute, first)
            assert ready.wait(30)
            result = execute(lambda: hand(orders, work), READ)
        orders.put(None)
        helper.join(30)
        assert result.ok, result.diagnostics
        client.close()
        assert peer.recv(9) == b"ping"


@pytest.mark.parametrize(
    ("header", "passes"), [(PLAIN, False), (READ, True)], ids=["not declared", "declared"]
)
def test_a_send_in_the_context_of_an_ended_call_may_be_that_of_the_call_that_goes_on(
    header, passes
):
    """A call starts a thread while another one goes on that used an `asyncio.Runner` first,
    and the runner keeps the context of that one. Then the other call ends, and the thread
    sends through the runner. This may be what the ended call left there, which always keeps
    a connection that it has. Or the call that goes on sends data. So it needs the
    declaration of that one. Without it the send is refused, and nobody is stopped."""
    kept, used, over = [], threading.Event(), threading.Event()

    def early():
        kept.append(contextvars.copy_context())
        used.set()
        assert over.wait(30)

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        ThreadPoolExecutor(1) as pool,
    ):
        ended = pool.submit(execute, early)
        assert used.wait(30)
        with serving(header) as orders:
            over.set()
            assert ended.result(30).ok
            refused = pytest.raises(PermissionError, match="a background thread may do only")
            with nullcontext() if passes else refused:
                hand(orders, lambda: kept[0].run(client.send, b"note"))
        client.close()
        assert peer.recv(9) == (b"note" if passes else b"")


@pytest.mark.parametrize(
    ("second", "third", "goes_on", "passes"),
    [
        (LOCAL, PLAIN, False, True),
        (LOCAL, PLAIN, True, True),
        (PLAIN, LOCAL, True, True),
        (PLAIN, PLAIN, False, False),
        (PLAIN, PLAIN, True, False),
    ],
    ids=[
        "the second declares and the third has ended",
        "the second declares",
        "the third declares",
        "none declares and the third has ended",
        "none declares",
    ],
)
def test_a_job_from_a_place_in_doubt_may_be_the_act_of_any_call_that_goes_on(
    tmp_path, second, third, goes_on, passes
):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a job to a pool. Then the first call ends, and the job runs something in
    a context that a third call has left. The second call has handed the job over and goes
    on, so what it declares passes, whatever the context says. So does what the third one
    declares while it goes on: the thread that served the first one may work for it. What
    neither declares is refused. That stops the second call and not the third one, which only
    waits. When the third one has ended, it may be what that one left behind, and the refusal
    stops nobody (ADR-0129)."""
    path, kept, refused = tmp_path / "made", [], []
    begun, ended, used, done = (threading.Event() for _ in range(4))

    def keep():
        kept.append(contextvars.copy_context())
        used.set()
        if goes_on:
            done.wait(30)

    def job():
        ended.wait(30)
        try:
            kept[0].run(path.mkdir)
        except PermissionError as error:
            refused.append(str(error))

    def call():
        answer = hand(orders, lambda: jobs.submit(job))
        begun.set()
        answer.result(30)

    with ThreadPoolExecutor(2) as pool, ThreadPoolExecutor(1) as jobs:
        jobs.submit(int).result()  # its thread is there before the calls
        keeper = pool.submit(execute, keep, third)
        assert used.wait(30)
        if not goes_on:
            keeper.result(30)
        with serving(PLAIN) as orders:
            given = pool.submit(execute, call, second)
            assert begun.wait(30)
        ended.set()
        result = given.result(30)
        done.set()
        assert keeper.result(30).ok, keeper.result().diagnostics
    said = "blocked extern effect: files"
    if goes_on and not passes:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
        said += " (a background thread may do only what task() declares)"
    assert (path.exists(), refused) == ((True, []) if passes else (False, [said]))


@pytest.mark.parametrize("declares", ["the first", "the second", "none"])
def test_a_job_from_a_place_in_doubt_hands_work_back_to_the_thread(tmp_path, declares):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a job to a pool, and the job hands that thread some work in turn, as
    `asyncio.run_coroutine_threadsafe` does. All of this is the work of the second call. So
    what it declares passes, and if neither call declares it, the second one is stopped and
    not the first one, which only waits (ADR-0129)."""
    path = tmp_path / "made"
    header = {name: LOCAL if name == declares else PLAIN for name in ("the first", "the second")}
    with ThreadPoolExecutor(1) as jobs:
        jobs.submit(int).result()  # its thread is there before the calls
        with serving(header["the first"]) as orders:

            def call():
                hand(orders, lambda: jobs.submit(hand, orders, path.mkdir)).result(30)

            result = execute(call, header["the second"])
    if declares == "none":
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert path.exists() == (declares != "none")


@pytest.mark.parametrize("first", [READ, PLAIN], ids=["the first declares it", "none does"])
@pytest.mark.parametrize("act", ["send", "a write that nobody hears of"])
def test_a_call_answers_for_its_job_when_another_program_has_ended(tmp_path, first, act):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a job to a pool in its context, as `asyncio.to_thread` does. Then the
    first call ends. It has not left that job behind, which runs for the second one. So the
    job is no heartbeat that keeps an old connection, and what the second call does not
    declare stops it, also when it catches the refusal itself (ADR-0129)."""
    path, begun, ended = tmp_path / "made", threading.Event(), threading.Event()

    def job():
        ended.wait(30)
        if act == "send":
            client.send(b"private")
        else:
            with suppress(PermissionError):
                path.mkdir()

    def call():
        answer = hand(orders, lambda: jobs.submit(contextvars.copy_context().run, job))
        begun.set()
        answer.result(30)

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
    ):
        with ThreadPoolExecutor(1) as pool, ThreadPoolExecutor(1) as jobs:
            jobs.submit(int).result()  # its thread is there before the calls
            with serving(first) as orders:
                second = pool.submit(execute, call)
                assert begun.wait(30)
            ended.set()
            blocked(second.result(30), "network" if act == "send" else "files")
        client.close()
        assert peer.recv(9) == b""
    assert not path.exists()


def test_what_a_job_sends_stands_in_the_audit_entry_of_its_call(tmp_path):
    """The same with a second call that declares what the job sends. That is an act of this
    call, which goes on, and no heartbeat of the first one. So the audit log lists it there
    (ADR-0129)."""
    log, begun, ended = tmp_path / "log", threading.Event(), threading.Event()

    def job():
        ended.wait(30)
        client.send(b"ping")

    def call():
        answer = hand(orders, lambda: jobs.submit(job))
        begun.set()
        answer.result(30)

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        closing(AuditLog(log)) as audit,
    ):
        with ThreadPoolExecutor(1) as pool, ThreadPoolExecutor(1) as jobs:
            jobs.submit(int).result()  # its thread is there before the calls
            with serving(PLAIN) as orders:
                second = pool.submit(execute, call, READ, audit)
                assert begun.wait(30)
            ended.set()
            assert second.result(30).ok, second.result().diagnostics
        client.close()
        assert peer.recv(9) == b"ping"
    entries = map(json.loads, log.read_text().splitlines())
    assert [e["effects"] for e in entries if e["event"] == "result"] == [["network"]]


@pytest.mark.parametrize("declares", ["the first", "the second", "none"])
def test_a_job_from_a_place_in_doubt_may_be_what_either_call_has_left_behind(tmp_path, declares):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a job to a pool, and both calls end before the job writes. Either of
    them may have left it behind, so what one of them declares passes (ADR-0129)."""
    path, given, ended = tmp_path / "made", [], threading.Event()
    header = {name: LOCAL if name == declares else PLAIN for name in ("the first", "the second")}

    def job():
        ended.wait(30)
        path.mkdir()

    def call():
        given.append(hand(orders, lambda: jobs.submit(job)))

    with ThreadPoolExecutor(1) as jobs:
        jobs.submit(int).result()  # its thread is there before the calls
        with serving(header["the first"]) as orders:
            assert execute(call, header["the second"]).ok
        ended.set()
        refused = pytest.raises(PermissionError, match="a background thread may do only")
        with refused if declares == "none" else nullcontext():
            given[0].result(30)
    assert path.exists() == (declares != "none")


@pytest.mark.parametrize("declared", [False, True], ids=["not declared", "declared"])
def test_a_loop_that_an_ended_call_started_in_doubt_works_for_the_call_that_asks(
    tmp_path, declared
):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which gives a second loop to a pool, and ends. A third one hands that loop some
    work. Whoever of the first two started the loop, this is the work of the third one, whose
    context it is, or that of the first one, which goes on: nothing that the second one left
    behind (ADR-0129)."""
    path, orders = tmp_path / "made", queue.SimpleQueue()
    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
    ):
        with ThreadPoolExecutor(1) as jobs:
            jobs.submit(int).result()  # its thread is there before the calls
            with serving(PLAIN) as first:
                try:
                    assert execute(lambda: hand(first, lambda: jobs.submit(serve, orders)), READ).ok
                    if declared:
                        result = execute(lambda: hand(orders, path.mkdir), LOCAL)
                    else:
                        result = execute(lambda: hand(orders, lambda: client.send(b"x")))
                finally:
                    orders.put(None)  # the pool waits for its job
            if declared:
                assert result.ok, result.diagnostics
            else:
                blocked(result, "network")
        client.close()
        assert peer.recv(9) == b""
    assert path.exists() == declared


def test_a_loop_works_for_an_import_that_has_ended_and_not_for_the_call_that_goes_on(tmp_path):
    """A call goes on, and its thread serves others. An extern module hands that thread some
    work while it is loaded, and the thread does it when the import has ended. This is what
    the import has left behind. The call does not declare it, so it is refused, but the call
    has not asked for it and goes on (ADR-0129)."""
    path, refused, done = tmp_path / "made", [], threading.Event()

    def work():
        try:
            path.mkdir()
        except PermissionError as error:
            refused.append(str(error))
        done.set()

    assert execute(lambda: None).ok  # the end of the import is not the first one of all
    with serving(PLAIN) as orders:
        block = extern_effects.importing("shop")
        try:
            block.__next__()
            context = contextvars.copy_context()
        finally:
            block.close()
        orders.put(functools.partial(context.run, work))
        assert done.wait(30)
    said = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert (refused, path.exists()) == ([said], False)


def end_when_asked(call, question, over):
    """Let ``call`` end while an event is judged: when somebody asks for the n-th time what it
    declares. ``over`` lets its function return. The result counts the questions."""
    asked = itertools.count(1)

    class Declared(frozenset):
        def __contains__(self, effect):
            if next(asked) == question:
                over.set()
                end = time.monotonic() + 30
                while not call.closed and time.monotonic() < end:
                    time.sleep(0.001)
            return super().__contains__(effect)

    call.allowed = Declared(call.allowed)
    return asked


@pytest.mark.parametrize("question", range(1, 5))
def test_a_call_may_end_while_what_it_handed_over_is_judged(tmp_path, question):
    """The first call goes on and declares files, and its thread serves others. The second one
    declares files as well, hands it a write and ends in the very moment in which that is
    judged. What the first one declares still passes there. A third call, which declares
    nothing and only waits, has no part in it (ADR-0129)."""
    path, refused, over, done = tmp_path / "made", [], threading.Event(), threading.Event()
    asked = []

    def write():
        asked.append(end_when_asked(relay.calls.get().readings[0][-1], question, over))
        try:
            path.mkdir()  # one event
        except PermissionError as error:
            refused.append(str(error))
        over.set()
        done.set()

    def ask():
        orders.put(functools.partial(contextvars.copy_context().run, write))
        over.wait(30)

    with serving(LOCAL) as orders, serving(PLAIN):
        assert execute(ask, LOCAL).ok
        assert done.wait(30)
    assert next(asked[0]) > question  # the call did end in the middle
    assert (refused, path.exists()) == ([], True)


@pytest.mark.parametrize("place", ["its thread", "a thread of a program in it", "a job from there"])
def test_a_heartbeat_waits_for_the_end_of_the_call_that_started_its_thread(place):
    """A call starts the thread of an event loop, itself or in a small program, and goes on.
    Another one, which declares it, opens a connection there, leaves a heartbeat behind and
    ends. As above, that may be data of the call that goes on, so it is refused, and nobody is
    stopped. The same holds for a job that comes from that thread and leaves its context to a
    thread that works for no call. Once that call has ended as well, the heartbeat keeps its
    connection as that of any helper does (ADR-0129)."""
    orders, kept, ready, over = queue.SimpleQueue(), [], threading.Event(), threading.Event()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)

    def first():
        if place == "a thread of a program in it":
            assert execute(helper.start).ok
        else:
            helper.start()
        ready.set()
        assert over.wait(30)

    def keep():
        kept.append(contextvars.copy_context())

    def second():
        if place == "a job from there":
            hand(orders, lambda: jobs.submit(keep)).result(30)
        else:
            keep()

    def beat():
        send = functools.partial(kept[0].run, client.send, b"ping")
        return send() if place == "a job from there" else hand(orders, send)

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        ThreadPoolExecutor(1) as pool,
        ThreadPoolExecutor(1) as jobs,
    ):
        jobs.submit(int).result()  # its thread is there before the calls
        starter = pool.submit(execute, first)
        assert ready.wait(30)
        assert execute(second, READ).ok
        with pytest.raises(PermissionError, match="a background thread may do only"):
            beat()
        over.set()
        assert starter.result(30).ok
        assert beat() == 4
        orders.put(None)
        helper.join(30)
        client.close()
        assert peer.recv(9) == b"ping"


def end_when_looked_at(call, over, look=1):
    """Let ``call`` end while an event is judged: when somebody has just seen, for the
    ``look``-th time, that it goes on."""
    kind, looks = type(call), itertools.count(1)

    class Ending(kind):
        __slots__ = ()

        @property
        def closed(self):
            seen = kind.closed.__get__(self)
            if not seen and next(looks) == look:
                over.set()
                end = time.monotonic() + 30
                while not kind.closed.__get__(self) and time.monotonic() < end:
                    time.sleep(0.001)
            return seen

        @closed.setter
        def closed(self, number):
            kind.closed.__set__(self, number)

    call.__class__ = Ending


def test_the_send_of_a_call_is_no_heartbeat_of_one_that_ends_in_that_moment():
    """The first call starts a thread that serves others. The second one, which goes on, has it
    send data and does not declare that. The first one ends in the very moment in which the
    send is judged. What it left behind may keep a connection that it has, but this send came
    while it was going on: neither of the two may send (ADR-0129)."""
    orders, ready, over = queue.SimpleQueue(), threading.Event(), threading.Event()

    def first():
        threading.Thread(target=serve, args=(orders,), daemon=True).start()
        ready.set()
        assert over.wait(30)

    def send():
        end_when_looked_at(relay.thread.__dict__["owners"].readings[-1][-1], over)
        client.send(b"note")

    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        ThreadPoolExecutor(1) as pool,
    ):
        starter = pool.submit(execute, first)
        assert ready.wait(30)
        result = execute(lambda: hand(orders, send))
        orders.put(None)
        over.set()
        assert starter.result(30).ok
        client.close()
        assert peer.recv(9) == b""
    blocked(result, "network")


@pytest.mark.parametrize("inside", [False, True], ids=["alone", "beside a program inside it"])
@pytest.mark.parametrize("look", range(1, 6))
def test_a_call_may_end_while_its_heartbeat_is_judged(look, inside):
    """A call that declares it starts a helper thread, which sends a heartbeat over an open
    connection. The call ends in the very moment in which that is judged. It may send while it
    goes on, and what it left behind may keep the connection. So the heartbeat passes, also
    while another call goes on that declares nothing (ADR-0129). The helper may have run a small
    program before, and may send with an object that keeps the context of that one."""
    sent, begin, over = [], threading.Event(), threading.Event()

    def beat():
        kept = [contextvars.copy_context()]
        if inside:
            assert execute(lambda: kept.insert(0, contextvars.copy_context())).ok
        begin.wait(30)
        end_when_looked_at(relay.thread.__dict__["owners"].readings[-1][-1], over, look)
        try:
            sent.append(kept[0].run(client.send, b"ping"))
        except PermissionError as error:
            sent.append(str(error))
        over.set()

    def call():
        helpers.append(threading.Thread(target=beat, daemon=True))
        helpers[0].start()
        assert over.wait(30)

    helpers = []
    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        ThreadPoolExecutor(1) as pool,
        serving(PLAIN),
    ):
        first = pool.submit(execute, call, READ)
        begin.set()
        assert first.result(30).ok
        helpers[0].join(30)
        client.close()
        assert (sent, peer.recv(9)) == ([4], b"ping")


def test_a_program_that_left_over_work_runs_sends_no_heartbeat_of_another_call():
    """A call that declares nothing leaves a thread behind, and that one runs a program. The
    call of that program declares what it sends, but it works for the first call as well, so
    it may not send. This is no different where it uses an object that keeps the context of a
    third call, which has ended (ADR-0129)."""
    kept, refused, results = [], [], []
    used, left, begun, over = (threading.Event() for _ in range(4))

    def third():
        kept.append(contextvars.copy_context())
        used.set()
        assert over.wait(30)

    def use():
        begun.set()
        assert ended.wait(30)
        try:
            kept[0].run(client.send, b"note")
        except PermissionError as error:
            refused.append(str(error))

    def second():
        helper = threading.Thread(target=use, daemon=True)
        helper.start()
        helper.join(30)

    def work():
        assert left.wait(30)
        results.append(execute(second, READ))

    ended, worker = threading.Event(), threading.Thread(target=work, daemon=True)
    with (
        socket.create_server(("127.0.0.1", 0)) as server,
        socket.create_connection(server.getsockname()) as client,
        server.accept()[0] as peer,
        ThreadPoolExecutor(1) as pool,
    ):
        waits = pool.submit(execute, third)
        assert used.wait(30)
        assert execute(worker.start).ok
        left.set()
        assert begun.wait(30)
        over.set()
        assert waits.result(30).ok
        ended.set()
        worker.join(30)
        client.close()
        assert peer.recv(9) == b""
    assert results[0].ok, results[0].diagnostics
    said = "blocked extern effect: network (a background thread may do only what task() declares)"
    assert refused == [said.partition(" (")[0]] or refused == [said]


@pytest.mark.parametrize("question", range(1, 5))
def test_a_call_that_ends_while_its_act_is_judged_stops_no_other(tmp_path, question):
    """A call starts a thread that uses the context of another one, as `asyncio.Runner` does,
    and ends in the very moment in which a write of that thread is judged. That is work that
    it left behind. The other call only waits and declares nothing, so the write is refused,
    but nobody has asked that call for it, and it goes on (ADR-0129)."""
    path, refused, over, done = tmp_path / "made", [], threading.Event(), threading.Event()
    asked, kept = [], []

    def write():
        call = relay.thread.__dict__["owners"].readings[-1][-1]
        asked.append(end_when_asked(call, question, over))
        try:
            path.mkdir()  # one event
        except PermissionError as error:
            refused.append(str(error))
        over.set()
        done.set()

    def save():
        threading.Thread(target=kept[0].run, args=(write,), daemon=True).start()
        over.wait(30)

    with serving(PLAIN, kept):
        assert execute(save, LOCAL).ok
        assert done.wait(30)
    said = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert next(asked[0]) > question  # the call did end in the middle
    assert (refused, path.exists()) == ([said], False)


def test_a_thread_of_a_program_in_doubt_uses_what_an_idle_call_used_before(tmp_path):
    """A program that runs in a place in doubt is work of either of two calls. Its own call
    starts a thread, which writes in a context that the call of another program has left in an
    object. That one only waits. The write is declared by all calls of one reading, so it
    passes, and the call that waits goes on (ADR-0129)."""
    path, orders, kept = tmp_path / "made", queue.SimpleQueue(), []
    left, helper = [], threading.Thread(target=serve, args=(orders,), daemon=True)
    assert execute(lambda: left.append(contextvars.copy_context()), LOCAL).ok
    assert execute(helper.start).ok  # both calls have ended: its work may be that of either

    def inner():
        thread = threading.Thread(target=lambda: outcome.append(kept[0].run(path.mkdir)))
        thread.start()
        thread.join(30)

    outcome, results, over = [], [], threading.Event()

    def program():
        results.append(execute(inner, LOCAL))
        over.set()

    with serving(PLAIN, kept):
        orders.put(functools.partial(left[0].run, program))
        orders.put(None)
        assert over.wait(30)
    assert results[0].ok, results[0].diagnostics
    assert (path.exists(), outcome) == (True, [None])


@pytest.mark.parametrize("way", ["itself", "in a context that was there before"])
@pytest.mark.parametrize("header", [LOCAL, PLAIN], ids=["declared", "not declared"])
def test_a_call_may_ask_a_thread_that_a_program_inside_it_started(tmp_path, header, way):
    """An extern function runs a program of its own first. The call of that program is the
    first to need the thread that serves others, and starts it. What the outer call hands to
    that thread is its own work. It needs the declaration, whoever started the thread, and
    the inner program has ended. The outer call goes on, so that holds too where the work
    uses an object that keeps the context of an earlier call (ADR-0129)."""
    path, orders, kept = tmp_path / "made", queue.SimpleQueue(), []
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)
    assert execute(lambda: kept.append(contextvars.copy_context()), LOCAL).ok

    def call():
        assert execute(helper.start, header).ok
        hand(orders, path.mkdir if way == "itself" else lambda: kept[0].run(path.mkdir))

    result = execute(call, header)
    orders.put(None)
    helper.join(30)
    if header == PLAIN:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert path.exists() == (header == LOCAL)


@pytest.mark.parametrize(
    ("header", "inner"),
    [(LOCAL, PLAIN), (PLAIN, LOCAL)],
    ids=["only the outer one declares", "only the inner one declares"],
)
def test_what_a_call_asks_a_thread_of_a_program_inside_it_is_its_own(tmp_path, header, inner):
    """The same where only one of the two calls declares files. The inner one has ended and has
    not asked for this work. So the declaration of the outer one decides (ADR-0129)."""
    path, orders = tmp_path / "made", queue.SimpleQueue()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)

    def call():
        assert execute(helper.start, inner).ok
        hand(orders, path.mkdir)

    result = execute(call, header)
    orders.put(None)
    helper.join(30)
    if header == LOCAL:
        assert result.ok, result.diagnostics
    else:
        blocked(result, "files")
    assert path.exists() == (header == LOCAL)


def test_a_job_that_a_program_inside_a_call_left_behind_is_not_the_act_of_that_call(tmp_path):
    """A call that declares files runs a small program. Its call uses an object that keeps the
    context of the outer one, gives a job to a pool there, and ends. The job is what the inner
    call has left behind, which declared nothing. So it is refused, and the outer call goes on
    (ADR-0129)."""
    path, given, refused, ended = tmp_path / "made", [], [], threading.Event()

    def job():
        assert ended.wait(30)
        try:
            path.mkdir()
        except PermissionError as error:
            refused.append(str(error))

    def call():
        kept = contextvars.copy_context()

        def inner():
            given.append(kept.run(lambda: pool.submit(contextvars.copy_context().run, job)))

        assert execute(inner).ok
        ended.set()
        given[0].result(30)

    with ThreadPoolExecutor(1) as pool:
        pool.submit(int).result()  # its thread is there before the calls
        result = execute(call, LOCAL)
    assert result.ok, result.diagnostics
    assert (refused, path.exists()) == (["blocked extern effect: files"], False)


@pytest.mark.parametrize("header", [LOCAL, PLAIN], ids=["declared", "not declared"])
def test_a_thread_uses_what_a_program_inside_an_idle_call_used_before(tmp_path, header):
    """An extern function runs a program of its own, whose call uses an object first that
    keeps its context, and ends. Then the function only waits. A call of another program
    starts a thread that uses the same object. The context names the outer function as well,
    which goes on. But the call whose context it is had ended before the thread began, so it
    has asked for nothing. The call that started the thread answers for it (ADR-0129)."""
    path, kept, used, done = tmp_path / "made", [], threading.Event(), threading.Event()

    def outer():
        assert execute(lambda: kept.append(contextvars.copy_context())).ok
        used.set()
        done.wait(30)

    def call():
        thread = threading.Thread(target=use)
        thread.start()
        thread.join(30)

    def use():
        with suppress(PermissionError):
            kept[0].run(path.mkdir)

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(execute, outer)
        assert used.wait(30)
        result = execute(call, header)
        done.set()
        assert first.result(30).ok, first.result().diagnostics
    if header == PLAIN:
        blocked(result, "files")
    else:
        assert result.ok, result.diagnostics
    assert path.exists() == (header == LOCAL)


def test_a_thread_that_a_program_inside_a_call_left_behind_stops_no_idle_call(tmp_path):
    """A call uses an object first that keeps its context, and then only waits. In another
    program a call that declares files runs a small program, whose call starts a thread and
    ends. The thread uses the same object and makes a folder. The call that started it did
    not declare that, so it is refused. But no call that goes on is to blame: the one around
    it declares files, and that the idle one has asked for it is no more than possible
    (ADR-0129)."""
    path, kept, refused, ended = tmp_path / "made", [], [], threading.Event()

    def use():
        assert ended.wait(30)
        try:
            kept[0].run(path.mkdir)
        except PermissionError as error:
            refused.append(str(error))

    helper = threading.Thread(target=use, daemon=True)

    def call():
        assert execute(helper.start).ok
        ended.set()
        helper.join(30)

    with serving(PLAIN, kept):
        result = execute(call, LOCAL)
    assert result.ok, result.diagnostics
    assert (refused, path.exists()) == (["blocked extern effect: files"], False)


def test_a_program_that_a_call_left_behind_stops_no_idle_call(tmp_path):
    """The same the other way round. The thread runs a program in the context of the idle
    call. The call of that program declares files, but not the one that started the thread,
    and that one has ended when the folder is made (ADR-0129)."""
    path, kept, results = tmp_path / "made", [], []
    begun, ended = threading.Event(), threading.Event()

    def save():
        begun.set()
        assert ended.wait(30)
        with pytest.raises(PermissionError, match=r"^blocked extern effect: files$"):
            path.mkdir()

    program = threading.Thread(
        target=lambda: results.append(kept[0].run(execute, save, LOCAL)), daemon=True
    )

    def call():
        program.start()
        assert begun.wait(30)

    with serving(PLAIN, kept):
        result = execute(call)
        ended.set()
        program.join(30)
    assert result.ok, result.diagnostics
    assert results[0].ok, results[0].diagnostics
    assert not path.exists()


def test_what_is_handed_on_in_doubt_does_not_grow(tmp_path):
    """A call goes on, and its thread serves others. A second call hands it a program whose
    call hands on the next one, and so on for good. Nobody can tell whose work that is, but
    the calls that it may be for grow no more in number after some rounds (ADR-0129)."""
    sizes, over = [], threading.Event()

    def task(rounds=40):
        context = contextvars.copy_context()
        sizes.append(sum(map(len, context[relay.calls].readings)))
        if rounds:
            header = [LOCAL, PLAIN, READ][rounds % 3]
            following = functools.partial(task, rounds - 1)
            orders.put(functools.partial(context.run, execute, following, header))
        else:
            over.set()

    with serving(PLAIN) as orders:
        assert execute(task, LOCAL).ok
        assert over.wait(30)
    assert len(sizes) == 41
    assert sizes[10:] == [sizes[10], sizes[11], sizes[12]] * 10 + sizes[10:11]


@pytest.mark.skipif(
    getattr(sys.flags, "thread_inherit_context", False),
    reason="the new thread has the context of the second call, so there is no doubt",
)
def test_a_thread_from_a_place_in_doubt_stops_no_call_once_one_of_the_two_has_ended(tmp_path):
    """A call goes on, and its thread serves others. A second call hands that thread some
    work, which starts one more thread, and the first call ends. What that thread does then may
    be what the first call left behind. So it is refused, and the second call goes on
    (ADR-0129)."""
    path, orders = tmp_path / "made", queue.SimpleQueue()
    helper = threading.Thread(target=serve, args=(orders,), daemon=True)
    begun, ended, refused = threading.Event(), threading.Event(), []

    def make():
        try:
            path.mkdir()
        except PermissionError as error:
            refused.append(str(error))

    def call():
        hand(first, helper.start)
        begun.set()
        ended.wait(30)
        orders.put(make)
        orders.put(None)
        helper.join(30)

    with ThreadPoolExecutor(1) as pool:
        with serving(PLAIN) as first:
            second = pool.submit(execute, call)
            assert begun.wait(30)
        ended.set()
        result = second.result(30)
    assert result.ok, result.diagnostics
    said = "blocked extern effect: files (a background thread may do only what task() declares)"
    assert (path.exists(), refused) == (False, [said])


SHARED_RUNNER = """
import asyncio, os, queue, threading
from concurrent.futures import ThreadPoolExecutor

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source


def write():
    with open("made.txt", "w") as out:
        out.write("x")


async def here():
    write()


async def in_a_thread():
    await asyncio.to_thread(write)


async def in_a_program():
    text = "extern python 'shop':\\n    @sink(local)\\n    def write()\\nwrite()"
    result = run_source(Source(text), services=Services(externs=Shop()))
    if not result.ok:
        raise PermissionError(result.diagnostics[0].label)


async def in_a_helper():  # it is started when it is needed first, and serves later calls too
    if not helpers:
        helpers.append(threading.Thread(target=serve))
        helpers[0].start()
    ask_the_helper()


async def in_a_job():  # the same, in a thread that the loop keeps for such work
    if not jobs:
        jobs.append(asyncio.ensure_future(asyncio.to_thread(serve)))
        await asyncio.sleep(0)
    ask_the_helper()


def ask_the_helper():
    answer = queue.SimpleQueue()
    asked.put(answer)
    error = answer.get(timeout=30)
    if error is not None:
        raise error


def serve():
    while (answer := asked.get()) is not None:
        try:
            write()
            answer.put(None)
        except Exception as error:
            answer.put(error)


async def in_secret():
    try:
        write()
    except OSError:
        pass  # without its cache file the function goes on


def through(coroutine):
    if WHERE == "itself":
        runner.run(coroutine)
    elif WHERE == "in a pool":
        pool.submit(runner.run, coroutine).result(30)
    else:  # whoever calls may be in a running loop already, as in a notebook
        ended = queue.SimpleQueue()

        def run_it():
            try:
                ended.put(runner.run(coroutine))
            except BaseException as error:
                ended.put(error)

        threading.Thread(target=run_it).start()
        error = ended.get(timeout=30)
        if error is not None:
            raise error


def ask():
    runner.run(asyncio.sleep(0))  # it keeps the context of the call that uses it first
    used.set()
    if GOES_ON:
        done.wait(30)


def save():
    through(work())


class Shop:
    def resolve(self, module, name):
        return {"ask": ask, "save": save, "write": write}[name]


def run(name, declares, times=1):
    declared = "@sink(local)\\n    " if declares else ""
    text = f"extern python 'shop':\\n    {declared}def {name}()\\n" + f"{name}()\\n" * times
    try:
        result = run_source(Source(text), services=Services(externs=Shop()))
        told[name] = "ran" if result.ok else result.diagnostics[0].label
    except Exception as error:
        told[name] = str(error)


helpers, jobs, asked, pool = [], [], queue.SimpleQueue(), ThreadPoolExecutor(1)
for work in here, in_a_thread, in_a_program, in_a_helper, in_a_job, in_secret:
    runner, used, done, told = asyncio.Runner(), threading.Event(), threading.Event(), {}
    secret = work is in_secret  # then the first call declares what the second one does
    first = threading.Thread(target=run, args=("ask", secret))
    first.start()
    used.wait(30)
    if not GOES_ON:
        first.join()
    run("save", not secret, 1 if GOES_ON else 2)
    made = os.path.exists("made.txt")
    if made:
        os.remove("made.txt")
    if work is in_a_helper:
        try:
            ask_the_helper()
        except PermissionError:
            made = "not after the call"
    done.set()
    first.join()
    if work in (in_a_helper, in_a_job):
        asked.put(None)
    runner.close()
    print(f"{work.__name__}: {told['ask']}, {told['save']}, {made}")
"""


@pytest.mark.parametrize("goes_on", [False, True], ids=["ended", "goes on"])
@pytest.mark.parametrize("where", ["itself", "in a pool", "in a thread of its own"])
def test_a_call_that_runs_the_loop_of_another_call_is_held_to_its_own_declaration(
    tmp_path, goes_on, where
):
    """`asyncio.Runner` keeps the context of whoever uses it first, and runs all later work in
    it. What a call does through a runner that another call used before is still its own act,
    whether that one has ended or is still going on. It needs its declaration, and with that
    it runs: in its own thread, in a pool and in a thread that it started, and so does all
    that it hands on from there: to a thread, to a program that it runs, and to a helper that
    it starts and that a later call uses as well.

    Without the declaration it is stopped, also when it keeps the refusal to itself. In a
    thread that it started, such a context may also mean that the other call handed work to
    that thread while it was going on. Then nobody can tell, and what one of the two declares
    passes. What the helper does after its call is refused while the other one goes on, which
    declares nothing, and that does not stop the other one."""
    given = f"WHERE, GOES_ON = {where!r}, {goes_on}\n"
    kept_quiet = "save() attempted a forbidden effect: files, False"
    if goes_on and where == "in a thread of its own":
        kept_quiet = "ran, True"
    first = "ran"
    if goes_on and getattr(sys.flags, "thread_inherit_context", False):
        # The helper has the context that the runner keeps, so it works for the first call.
        first = "ask() attempted a forbidden effect: files"
    assert said(given + SHARED_RUNNER, tmp_path) == [
        "here: ran, ran, True",
        "in_a_thread: ran, ran, True",
        "in_a_program: ran, ran, True",
        f"in_a_helper: {first}, ran, {'not after the call' if goes_on else True}",
        "in_a_job: ran, ran, True",
        f"in_secret: ran, {kept_quiet}",
    ]


REPLACED_ID = """
import itertools, socket, tempfile
from unittest import mock

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"
LOCAL = PLAIN.replace("def task", "@sink(local)\\n    def task")
numbers = itertools.count(1)


def run(task, text):
    from portun.driver import run_source
    from portun.runtime.context import Services
    from portun.source import Source

    class Shop:
        def resolve(self, module, name):
            return task

    result = run_source(Source(text), services=Services(externs=Shop()))
    return "ran" if result.ok else result.diagnostics[0].code


def write():
    open("made.txt", "a").close()


def over_a_pair():
    here, there = socket.socketpair()
    with here, there:
        here.send(b"x")
        there.recv(1)


def first_search():
    tempfile.tempdir = None
    tempfile.gettempdir()  # Python writes a test file to see where it may write


def all_of_them():
    return [run(write, LOCAL), run(over_a_pair, PLAIN), run(first_search, PLAIN), run(write, PLAIN)]


with mock.patch("builtins.id", side_effect=lambda thing: next(numbers)):
    print("meanwhile:", *all_of_them())
print("afterwards:", *all_of_them())
"""


def test_a_program_that_replaced_id_has_its_calls_checked_as_before(tmp_path):
    """A test may replace `id`, so that what it prints is the same in every run
    (`unittest.mock.patch("builtins.id")`), and import Portun for the first time meanwhile.
    Its double gives every object another number at every question. Portun does not ask
    `id` for what it keeps by object: its hook answers, a socket pair is known as one, what
    Python does for itself is known as that, and a call is held to its declaration, then and
    afterwards."""
    assert said(REPLACED_ID, tmp_path) == [
        "meanwhile: ran ran ran S027",
        "afterwards: ran ran ran S027",
    ]


LOADED_BESIDE_A_DOUBLE = """
import concurrent.futures, os, socket, sys, tempfile
from unittest import mock

with mock.patch(NAME, **HOW):
    from portun.driver import run_source
    from portun.runtime.context import Services
    from portun.runtime.sandbox import PureWindow, WindowViolation
    from portun.source import Source

PLAIN = "extern python 'shop':\\n    def task()\\ntask()"
LOCAL = PLAIN.replace("def task", "@sink(local)\\n    def task")


def run(task, text=PLAIN):
    class Shop:
        def resolve(self, module, name):
            return task

    result = run_source(Source(text), services=Services(externs=Shop()))
    return "ran" if result.ok else result.diagnostics[0].code


def write():
    open("made.txt", "a").close()


def in_a_pool():
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        pool.submit(write).result()


def new_folder():
    os.mkdir("folder")


def same_folder():
    os.makedirs("folder", exist_ok=True)


def null_device():
    open(os.devnull, "wb").close()
    open(os.devnull.encode(), "wb").close()


def over_a_pair():
    here, there = socket.socketpair()
    with here, there:
        here.send(b"x")
        there.recv(1)


def first_search():
    tempfile.tempdir = None
    tempfile.gettempdir()  # Python writes a test file to see where it may write


def asks_for_a_process():
    sys.audit("os.kill", os.getpid(), 0)  # only the event: on Windows it would be Ctrl-C


def pure(task):
    try:
        PureWindow().run(task)
    except WindowViolation as error:
        return str(error)
    return "ran"


print("pure:", pure(write), os.path.exists("made.txt"))
print("undeclared:", run(write), run(in_a_pool), run(new_folder), *sorted(os.listdir()))
declared = run(write, LOCAL), run(in_a_pool, LOCAL), run(new_folder, LOCAL)
print("declared:", *declared, *sorted(os.listdir()))
print("nothing done:", run(null_device), run(over_a_pair), run(first_search), run(same_folder))
print("signal 0:", run(asks_for_a_process))
"""


@pytest.mark.parametrize(
    ("name", "how"),
    [
        ("os.devnull", "{}"),
        ("sys._getframe", "{}"),
        ("sys.getfilesystemencoding", "{'side_effect': LookupError}"),
        ("sys.platform", "{'new': 'win32' if sys.platform != 'win32' else 'linux'}"),
        ("sys.addaudithook", "{'new': [].append}"),
        ("os.stat", "{'return_value': os.stat('.')}"),
        ("weakref.ref", "{}"),
        ("contextvars.ContextVar", "{}"),
    ],
)
def test_a_double_that_stood_there_while_portun_was_loaded_changes_no_judgement(
    tmp_path, name, how
):
    """A test of a program may load Portun for the first time while it has a double in the
    place of something that Portun needs (`unittest.mock.patch`). What judges an event is
    built then, and for good. It takes what it uses from where Python itself has it, or does
    without: when the double is gone, a call is held to its declaration, and what is no effect
    of a function is known as that."""
    program = f"NAME = {name!r}\n" + LOADED_BESIDE_A_DOUBLE.replace("**HOW", f"**{how}")
    assert said(program, tmp_path, timeout=60) == [
        "pure: open False",
        "undeclared: S027 S027 S027",
        "declared: ran ran ran folder made.txt",
        "nothing done: ran ran ran ran",
        "signal 0: " + ("S027" if sys.platform == "win32" else "ran"),
    ]


ANOTHER_SYSTEM = (
    SHOP
    + """
import asyncio, os, socket, sys
from unittest import mock


def nothing():
    pass


async def connect():
    await asyncio.open_connection("127.0.0.1", server.getsockname()[1])


def silent():
    if os.name == "nt":
        asyncio.run(connect())
    else:
        os.mkfifo("made.txt")


server = socket.create_server(("127.0.0.1", 0))
task = nothing
with mock.patch("sys.platform", "linux" if os.name == "nt" else "win32"):
    print(*run())
task = silent
print(*run())
"""
)


def test_a_double_of_the_name_of_the_system_changes_nothing(tmp_path):
    """A test of a program may give `sys.platform` the name of another system, to see what the
    program does there, and run its first program meanwhile. The call runs. What Portun puts
    in place then stays: it is what the system needs on which Python runs. Python raises no
    event for a connection of the event loop of Windows, and none for a named pipe
    elsewhere, so both need a stand-in."""
    effect = "network" if sys.platform == "win32" else "files"
    assert said(ANOTHER_SYSTEM, tmp_path) == [
        "True",
        f"False task() attempted a forbidden effect: {effect}",
    ]


ANOTHER_TABLE = (
    SHOP
    + """
import sys
from unittest import mock


def task():
    import tempfile

    tempfile.tempdir = None
    tempfile.gettempdir()  # Python writes a test file to see where it may write
    if FURTHER:
        tempfile.TemporaryFile().close()


print(*run())
del sys.modules["tempfile"]
with mock.patch("sys.modules", dict(sys.modules)):
    print(*run())
"""
)


@pytest.mark.parametrize("further", [False, True])
def test_a_module_that_stands_in_another_table_is_known(tmp_path, further):
    """A test of a program may put another table in the place of `sys.modules` for a while,
    and a function may load a module of Python meanwhile. What Python does for itself in that
    module is known as such, and the rest is an effect of the function."""
    printed = "False task() attempted a forbidden effect: files" if further else "True"
    assert said(f"FURTHER = {further}\n" + ANOTHER_TABLE, tmp_path) == [printed] * 2


REPLACED_NAME = """
import builtins, os, sys, threading
from unittest import mock

from portun.driver import run_source
from portun.runtime import sandbox
from portun.runtime.context import Services
from portun.runtime.python_bridge import PureModules
from portun.source import Source

HEAD = (
    "import pmod\\n\\nextern python 'shop':\\n    def prepare()\\n    def restore()\\n"
    "    def plain()\\n    @sink(local)\\n    def local()\\n"
    "    @sink(local)\\n    def helped()\\n\\nprepare()\\n"
)
real = getattr(builtins, NAME)
doubles = {
    "calls nothing": mock.MagicMock(),
    "gives nothing": mock.MagicMock(return_value=()),
    "gives a list at once": lambda function, *rest: list(real(function, *rest)),
}


def prepare(put=setattr, table=doubles):
    put(builtins, NAME, table[DOUBLE])


def restore(put=setattr):
    put(builtins, NAME, real)


def write():
    open("made.txt", "a").close()


def helped():
    helper = threading.Thread(target=write, daemon=True)
    helper.start()
    helper.join(20)
    if helper.is_alive():
        raise TimeoutError("the helper waits for a lock that the call holds")


names = {"prepare": prepare, "restore": restore, "plain": write, "local": write, "helped": helped}


class Shop:
    def resolve(self, module, name):
        return names[name]


def run(statement, put=setattr, exists=os.path.exists, remove=os.remove):
    if exists("made.txt"):
        remove("made.txt")
    services = Services(externs=Shop(), pure=PureModules(["pmod"], ["."]))
    try:
        result = run_source(Source(HEAD + statement + "\\nrestore()\\n"), services=services)
    finally:
        put(builtins, NAME, real)
    found = "ran" if result.ok else result.diagnostics[0].code
    return found + ("+file" if exists("made.txt") else "")


sys.dont_write_bytecode = False
for moment in ("with the double:", "afterwards:"):
    found = [run("pmod.write()"), run("plain()"), run("local()"), run("helped()")]
    print(moment, *found, sandbox._open_windows, sys.dont_write_bytecode)
    doubles[DOUBLE] = real
"""


@pytest.mark.parametrize(
    ("name", "double"),
    [
        ("map", "calls nothing"),
        ("map", "gives nothing"),
        ("map", "gives a list at once"),
        ("all", "calls nothing"),
        ("issubclass", "calls nothing"),
        ("max", "calls nothing"),
    ],
)
def test_a_double_in_the_place_of_a_builtin_name_switches_no_check_off(tmp_path, name, double):
    """A test of a program may have a double in the place of a built-in name while a pure
    function or an extern function runs (`unittest.mock.patch("builtins.map")`). The steps
    that open a window, take a lock and note it ask no built-in name, and nor does the end of a
    call that gives the program its limit of nested calls back (`max`). Neither `all` nor
    `issubclass` is asked where an event is judged: the pure function is stopped, the extern
    function is held to its declaration, and the books are as before afterwards. A `map`
    that calls its function at once makes neither a call wait for a lock that it holds itself
    nor a helper of the call for one that the call holds to its end."""
    (tmp_path / "pmod.py").write_text("def write():\n    open('made.txt', 'a').close()\n")
    program = f"NAME, DOUBLE = {name!r}, {double!r}\n" + REPLACED_NAME
    checked = "S011 S027 ran+file ran+file 0 False"
    assert said(program, tmp_path, timeout=120) == [
        f"with the double: {checked}",
        f"afterwards: {checked}",
    ]


NO_NEXT = """
import builtins, os
from unittest import mock

if DOUBLE == "contextmanager":
    with mock.patch("contextlib.contextmanager"):
        import portun.driver
from portun.driver import run_source
from portun.runtime.context import Services
from portun.runtime.python_bridge import PythonExterns
from portun.source import Source

real, gives = builtins.next, {"next gives nothing": None, "next gives a number": 5}


def put():  # it stands there until the program ends
    if DOUBLE in gives:
        builtins.next = lambda *args: gives[DOUBLE]


def write():
    open("made.txt", "w").close()


class Shop:
    def resolve(self, module, name):
        put()
        return write


class Tools(PythonExterns):
    def verify(self, info):
        put()
        return super().verify(info)


for externs in (Shop(), Tools(["."])):
    for head in ("@sink(local)\\n    ", ""):
        text = f"extern python 'tools':\\n    {head}def write()\\nwrite()"
        try:
            result = run_source(Source(text), services=Services(externs=externs))
        finally:
            builtins.next = real
        print(*(error.code for error in result.diagnostics), os.path.exists("made.txt"))
        if os.path.exists("made.txt"):
            os.remove("made.txt")
"""


@pytest.mark.parametrize("double", ["next gives nothing", "next gives a number", "contextmanager"])
def test_a_call_and_an_import_are_watched_whatever_stands_in_the_place_of_next(tmp_path, double):
    """`contextlib` of Python would ask for `next` to open the block of an extern call. A test
    of a program may have a double there that calls nothing, or may have loaded Portun while a
    double stood in the place of `contextmanager`. Portun opens the block by itself, so the
    call runs, and what it did not declare is refused."""
    (tmp_path / "tools.py").write_text("def write():\n    open('made.txt', 'w').close()\n")
    program = f"DOUBLE = {double!r}\n" + NO_NEXT
    assert said(program, tmp_path) == ["True", "S027 False"] * 2


MAP_GIVES_A_LIST = (
    """
import builtins

real = builtins.map
builtins.map = lambda function, *rest: list(real(function, *rest))
"""
    + SHOP
    + """
import threading

from portun.runtime.sandbox import PureWindow


def write():
    open("made.txt", "w").close()


def task():
    helper = threading.Thread(target=write, daemon=True)
    helper.start()
    helper.join(20)
    if helper.is_alive():
        raise TimeoutError("the helper waits for a lock that the call holds")


threading.excepthook = lambda args: None  # the helper is refused, and the call is stopped
print(*run(), PureWindow().run(len, "abc"))
"""
)


def test_a_program_whose_map_gives_a_list_runs_as_before(tmp_path):
    """A program may have put a `map` of its own into the built-in names before it loads
    Portun, one that calls at once and gives a list, as `map` did in Python 2. Portun takes
    its locks with Python's own `map`, and it does not ask the name for it: a call, its
    helper and a pure function run and are checked as before, and none waits for a lock that
    the call or the function holds itself."""
    stopped = "False task() attempted a forbidden effect: files 3"
    assert said(MAP_GIVES_A_LIST, tmp_path, timeout=120) == [stopped]
    assert not (tmp_path / "made.txt").exists()


NO_LOCK = "internal error: Portun could not take the lock of its books"


@pytest.mark.parametrize("missing", [0, 2], ids=["for the hook", "to count"])
def test_a_call_whose_lock_was_not_taken_does_not_begin(monkeypatch, missing):
    """A call takes the lock of the books of Portun in a step that Portun looks at
    afterwards: to see whether its hook is in place, and to count the call (what takes it at
    the end is made there as well). Whatever keeps that step from doing its work, the function
    is not called: the books would not be right (I7)."""
    from portun.runtime import judge, sandbox

    assert execute(lambda: None).ok  # everything is in place
    ran: list[bool] = []
    asked = itertools.count()
    each = sandbox._each
    before = sandbox._open_windows, len(judge.active)
    monkeypatch.setattr(
        sandbox,
        "_each",
        lambda function, values: () if next(asked) == missing else each(function, values),
    )
    result = execute(lambda: ran.append(True), LOCAL)
    monkeypatch.undo()
    assert [(diag.code, diag.message) for diag in result.diagnostics] == [("R303", NO_LOCK)]
    assert ran == []
    assert (sandbox._open_windows, len(judge.active)) == before
    assert execute(lambda: ran.append(True), LOCAL).ok
    assert ran == [True]


@pytest.mark.parametrize(
    ("ended_may", "other_may", "refused_for"),
    [("files", "files", None), ("files", "network", "other"), ("network", "files", "ended")],
)
def test_an_effect_that_is_noted_too_late_is_judged_again(
    tmp_path, ended_may, other_may, refused_for
):
    """The audit hook writes an effect into the books of a call without a lock, because a
    thread must not wait there (ADR-0129). Another thread may end the call in that moment and
    read its books before. So the hook looks afterwards whether the call is still going on.
    If it is not, the effect is judged as work that the call left behind: the calls that are
    going on must declare it as well, and it stands in their books."""
    from portun.runtime import judge, relay

    class Books(set):
        def add(self, effect):
            super().add(effect)
            for window in ending:
                active.discard(window)
                window.closed = 1

    assert execute(lambda: None).ok  # everything is in place
    ending: list = []
    window_of, inside, _, active, _ = judge._build(
        relay.thread, relay.calls, relay.paired, relay.contents, empty=Books
    )
    ended, other = window_of("ended", {ended_may}), window_of("other", {other_may})
    active.update([ended, other])
    work = relay.working(inside(ended))
    next(work)
    ending.append(ended)
    try:
        (tmp_path / "made").mkdir()  # one event, where `touch()` is two
        said = None
    except PermissionError as error:
        said = str(error)
    finally:
        work.close()
    if refused_for is None:
        assert (said, other.effects) == (None, {"files"})
    else:
        who = f"a background thread may do only what {refused_for}() declares"
        assert (said, other.effects) == (f"blocked extern effect: files ({who})", set())
    assert (tmp_path / "made").exists() == (refused_for is None)


def test_a_job_of_nobody_runs_freely_in_a_pool_that_a_call_loaded(tmp_path):
    """A worker may outlive the call that started it. A job that the program hands over
    later, in no call, is not held to that call. Here the call loads the pools without an
    import event, and the start of the first worker is where Portun finds them."""
    program = """
import importlib, os


def write():
    open("made.txt", "w").close()


def task():
    global pool
    pool = importlib.import_module("concurrent.futures.thread").ThreadPoolExecutor(1)
    pool.submit(int).result()


print(*run())
pool.submit(write).result()
pool.shutdown()
print(os.path.exists("made.txt"))
"""
    assert said(SHOP + program, tmp_path) == ["True", "True"]


def test_a_call_runs_when_the_program_has_put_a_stub_in_place_of_the_pools(tmp_path):
    """Python takes any object in `sys.modules`. A test of a program may put one in place of
    the thread pools, and it need not take a weak reference."""
    program = """
import sys, threading, types


class Pool:
    def submit(self, job, *args):
        return job(*args)


sys.modules["concurrent.futures.thread"] = types.SimpleNamespace(ThreadPoolExecutor=Pool)


def task():
    thread = threading.Thread(target=int)
    thread.start()
    thread.join()
    return None


print(*run(), Pool().submit(len, "ab"))
"""
    assert said(SHOP + program, tmp_path) == ["True 2"]


def test_a_mock_in_place_of_the_pools_or_of_the_event_loop_is_left_as_it_is(tmp_path):
    """A test of a program may put a mock in place of one of these modules and look at it
    afterwards. Portun puts its stand-ins into the classes of Python and into nothing else."""
    program = """
import sys
from unittest import mock


def task():
    return None


for name, holder, method in [
    ("concurrent.futures.thread", "ThreadPoolExecutor", "submit"),
    ("asyncio.windows_events", "IocpProactor", "send"),
]:
    double = mock.MagicMock()
    with mock.patch.dict(sys.modules, {name: double}):
        print(*run())
        getattr(getattr(double, holder), method).assert_not_called()
"""
    assert said(SHOP + program, tmp_path) == ["True", "True"]


def test_portun_loads_no_event_loop_and_no_thread_pool_for_the_program():
    """Python 3.11 keeps `asyncio`, and with it `logging` and `threading`, to its last moment.
    A thread pool registers its clean-up with `threading`, which a daemon thread at rest keeps
    for good. A program that uses neither would release its objects too late (ADR-0129)."""
    program = """
import sys


def task():
    return None


loaded = [name for name in ("asyncio", "concurrent.futures") if name in sys.modules]
print(*run(), loaded)
"""
    assert said(SHOP + program) == ["True []"]


LAZY = """
import importlib.util, os, sys


def lazy(name):
    spec = importlib.util.find_spec(name)
    loader = importlib.util.LazyLoader(spec.loader)
    spec.loader = loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    return module


def write():
    open("made.txt", "w").close()


kinds = []


def first():
    global found
    found = lazy(NAME)
    kinds.append(type(found).__name__)
    import json.tool  # an import statement after it: an event of the call

    kinds.append(type(found).__name__)


def second():
    kinds.append(type(found).__name__)
    os.listdir(".")  # an event of the call
    kinds.append(type(found).__name__)
    use()


task = first
print(*run())
task = second
print(*run(), *kinds, type(found).__name__)
"""
POOL_OF_IT = """
def use():
    with found.ThreadPoolExecutor(1) as pool:
        pool.submit(write).result()
"""
LAZILY = {
    "concurrent.futures": POOL_OF_IT,
    "concurrent.futures.thread": POOL_OF_IT,
    "asyncio": """
def use():
    found.run(found.sleep(0))
    write()
""",
}


@pytest.mark.parametrize("name", list(LAZILY))
def test_a_module_that_the_program_loads_lazily_is_left_to_the_program(tmp_path, name):
    """A program may load a module only when it first uses it: the recipe "Implementing lazy
    imports" of the `importlib` documentation puts a module into `sys.modules` that loads
    itself at the first question. Portun looks at that table for the thread pools and for the
    Windows event loop, at the start of a call and at its events. It reads the table of names
    of a module and asks the module nothing, so the module stays as it is until the program
    uses it. From then on its jobs work for their call like any other (ADR-0129)."""
    program = SHOP + f"NAME = {name!r}\n" + LAZILY[name] + LAZY
    stopped = "False task() attempted a forbidden effect: files"
    assert said(program, tmp_path) == ["True", f"{stopped} {'_LazyModule ' * 4}module"]
    assert not (tmp_path / "made.txt").exists()


TAKEN = {
    "loaded by its name": """
pool = importlib.import_module("concurrent.futures.thread").ThreadPoolExecutor(1)
""",
    "named by its path": """
pool = pkgutil.resolve_name("concurrent.futures.thread:ThreadPoolExecutor")(1)
""",
    "loaded by a helper that puts the table of modules back": """
before = set(sys.modules)
kind = importlib.import_module("concurrent.futures.thread").ThreadPoolExecutor
for name in set(sys.modules) - before:
    del sys.modules[name]
pool = kind(1)
""",
    "loaded by a test that replaces its method for a while": """
from unittest import mock

with mock.patch("concurrent.futures.thread.ThreadPoolExecutor.submit") as double:
    import concurrent.futures.thread as pools
    import json.tool  # at an import Portun looks at the modules that it waits for

    assert pools.ThreadPoolExecutor.submit is double
    double.assert_not_called()
pool = pools.ThreadPoolExecutor(1)
""",
    "loaded by a test that replaces the class for a while": """
from unittest import mock


class Inline:
    def __init__(self, workers):
        pass

    def submit(self, job, *args):
        return job(*args)


with mock.patch("concurrent.futures.thread.ThreadPoolExecutor", Inline):
    import concurrent.futures.thread as pools

    assert run() == [True]  # a call looks at the module while the double is in its place
    assert pools.ThreadPoolExecutor is Inline and Inline(1).submit(len, "ab") == 2
pool = pools.ThreadPoolExecutor(1)
""",
}
AFTER_ITS_CALL = (
    "blocked extern effect: files (a background thread may do only what task() declares)"
)
HANDED_OVER = {
    "after the call": (
        """
def task():
    futures.append(submit(late))


print(*run())
go.set()
futures[0].result(10)
""",
        ["True", f"{AFTER_ITS_CALL} False"],
    ),
    "in the call": (
        """
def task():
    submit(write).result(10)


print(*run())
""",
        ["False task() attempted a forbidden effect: files", "blocked extern effect: files False"],
    ),
}


@pytest.mark.parametrize("job", list(HANDED_OVER))
@pytest.mark.parametrize("taken", list(TAKEN))
def test_a_method_that_the_program_took_from_a_thread_pool(tmp_path, taken, job):
    """A program may load the thread pools in a way for which Python raises no import event
    (`importlib.import_module`, `pkgutil.resolve_name`, the string target of
    `unittest.mock.patch`), and keep what it took from their class at that moment: a method
    under a short name, the class itself. A helper may put `sys.modules` back as it was, and a
    test may replace the class or its method for a while and put the original back. So the
    class has its stand-in from the moment Python makes it, and a job that is handed over
    through any of these works for the call that hands it over. Here the worker of the pool
    is at work before that call, for nobody (ADR-0129)."""
    tail, wanted = HANDED_OVER[job]
    program = f"""
import importlib, os, pkgutil, sys, threading, time

go, found, futures = threading.Event(), [], []


def harmless():
    return None


def write():
    try:
        open("made.txt", "w").close()
        found.append("wrote a file")
    except PermissionError as error:
        found.append(str(error))


def late():
    go.wait(10)
    write()


task = harmless
assert run() == [True]  # the hook of Portun is in place from here on
{TAKEN[taken]}
submit = pool.submit
submit(time.sleep, 0).result()
{tail}
pool.shutdown()
print(found[0], os.path.exists("made.txt"))
"""
    assert said(SHOP + program, tmp_path) == wanted


@pytest.mark.parametrize("name", ["concurrent.futures.thread", "asyncio.windows_events"])
def test_portun_imports_nothing_for_what_a_program_put_in_place_of_a_module(name):
    """Python takes any object in `sys.modules`. For one that stands in place of a module with
    a dot in its name, an import would load the package of that module, which the program has
    not loaded and whose import may fail with such an object in the table."""
    program = f"""
import sys, types

sys.modules[{name!r}] = types.SimpleNamespace()


def task():
    return None


found = run()
print(*found, [name for name in ("asyncio", "concurrent") if name in sys.modules])
"""
    assert said(SHOP + program) == ["True []"]


LOOPS = {
    "imported in the call": """
def proactor():
    from asyncio.windows_events import IocpProactor

    return IocpProactor
""",
    "loaded in the call": """
def proactor():
    return importlib.import_module("asyncio.windows_events").IocpProactor
""",
    "imported before the first call": """
import asyncio


def proactor():
    return asyncio.IocpProactor
""",
    "imported by another thread between two calls": """
task = int
assert run() == [True]
thread = threading.Thread(target=importlib.import_module, args=("asyncio",))
thread.start()
thread.join()


def proactor():
    return sys.modules["asyncio.windows_events"].IocpProactor
""",
    "taken out of the table before the first call": """
import asyncio

kind = asyncio.IocpProactor
for name in [name for name in sys.modules if name.split(".")[0] == "asyncio"]:
    del sys.modules[name]  # as a helper does that puts the table back as it was


def proactor():
    return kind
""",
    "imported by another thread during the call": """
go, there = threading.Event(), threading.Event()


def load():
    go.wait(20)
    import asyncio

    there.set()


threading.Thread(target=load).start()  # it works for no call


def proactor():
    go.set()
    there.wait(20)
    return sys.modules["asyncio.windows_events"].IocpProactor
""",
}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
@pytest.mark.parametrize("loop", list(LOOPS))
def test_an_event_loop_that_the_program_loads_itself(tmp_path, loop):
    """The Windows event loop connects and sends without an event (ADR-0127), and Portun does
    not load it for the program (ADR-0129). It gets its reports whenever the program loads
    it, also when its modules have left `sys.modules` again before the first call. Here the
    call uses it at once, without an event in between."""
    program = f"""
import importlib, sys, threading
from multiprocessing.connection import Listener

address = r"\\\\.\\pipe\\{tmp_path.name}-{os.getpid()}"
{LOOPS[loop]}

def task():
    step = proactor()().connect_pipe(address)
    try:
        step.send(None)
    except StopIteration as done:
        done.value.close()


with Listener(address):
    print(*run())
"""
    assert said(SHOP + program) == ["False task() attempted a forbidden effect: network"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
@pytest.mark.parametrize("appears", ["before the call", "during the call"])
def test_an_event_loop_that_appears_without_an_import(tmp_path, appears):
    """A module may come into the table of modules without an import event: a test runner
    restores the table. Portun finds it at the start of the next call, and during a call at
    the next event. Here the call uses it right after that."""
    during = appears == "during the call"
    program = f"""
import asyncio, os, sys
from multiprocessing.connection import Listener

address = r"\\\\.\\pipe\\{tmp_path.name}-{os.getpid()}"
proactor = asyncio.IocpProactor
hidden = {{name: sys.modules.pop(name) for name in list(sys.modules) if name[:7] == "asyncio"}}


def task():
    return None


print(*run())  # everything is in place, and the event loop is not in the table


def task():
    if {during}:
        sys.modules.update(hidden)
        os.listdir(".")  # an event of the call
    step = proactor().connect_pipe(address)
    try:
        step.send(None)
    except StopIteration as done:
        done.value.close()


if not {during}:
    sys.modules.update(hidden)
with Listener(address):
    print(*run())
"""
    assert said(SHOP + program) == ["True", "False task() attempted a forbidden effect: network"]


@pytest.mark.parametrize("hands", ["itself", "from a thread that it starts"])
def test_what_a_call_hands_to_the_event_loop_of_its_module_works_for_the_call(tmp_path, hands):
    """A tool hands a job to the event loop of its module, which a helper thread runs for no
    call. The job works for the call, also when a thread that the call starts hands it over.
    Python 3.14 runs the code of a thread in a context of its own, which lacks the calls of
    the thread: there such a job is judged by whoever started the loop (ADR-0129)."""
    program = f"""
import asyncio, pathlib, sys, threading

if sys.version_info >= (3, 14) and not sys.flags.thread_inherit_context and {hands != "itself"}:
    print("a context of its own")
    raise SystemExit

loop = asyncio.new_event_loop()
helper = threading.Thread(target=loop.run_forever)
helper.start()  # it works for no call
done = threading.Event()
refused = []


def write():
    try:
        pathlib.Path("made.txt").write_text("x")
    except PermissionError as error:
        refused.append(str(error))
    done.set()


def task():
    if {hands == "itself"}:
        loop.call_soon_threadsafe(write)
    else:
        thread = threading.Thread(target=loop.call_soon_threadsafe, args=(write,))
        thread.start()
        thread.join()
    done.wait(20)


print(*run())
loop.call_soon_threadsafe(loop.stop)
helper.join()
loop.close()
print(refused, pathlib.Path("made.txt").exists())
"""
    printed = said(SHOP + program, tmp_path)
    if printed == ["a context of its own"]:
        pytest.skip("this Python runs the code of a thread in a context of its own")
    assert printed == [
        "False task() attempted a forbidden effect: files",
        "['blocked extern effect: files'] False",
    ]


@pytest.mark.parametrize("way", ["sock_sendall", "sock_sendfile", "sock_sendto"])
def test_an_event_loop_sends_over_what_is_already_open(tmp_path, way):
    """The Windows event loop sends bytes, files and datagrams with functions of its own, which
    raise no event (ADR-0127): each has its report."""
    if way == "sock_sendfile" and sys.platform != "win32":
        pytest.skip("elsewhere the loop hands the file to os.sendfile, which raises no event")
    path = tmp_path / "data"
    path.write_bytes(b"GET /data")
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        socket.create_connection(listener.getsockname()) as client,
        listener.accept()[0] as server,
        socket.socket(type=socket.SOCK_DGRAM) as sender,
        socket.socket(type=socket.SOCK_DGRAM) as receiver,
        path.open("rb") as file,
    ):
        receiver.bind(("127.0.0.1", 0))
        client.setblocking(False)
        sender.setblocking(False)

        async def send():
            loop = asyncio.get_running_loop()
            if way == "sock_sendall":
                await loop.sock_sendall(client, b"GET /data")
            elif way == "sock_sendfile":
                file.seek(0)
                await loop.sock_sendfile(client, file, fallback=False)
            else:
                await loop.sock_sendto(sender, b"GET /data", receiver.getsockname())

        blocked(execute(lambda: asyncio.run(send())), "network")
        assert execute(lambda: asyncio.run(send()), READ).ok
        peer = receiver if way == "sock_sendto" else server
        peer.settimeout(5)
        # Only one request arrived: that of the call which declares it.
        assert peer.recv(99) == b"GET /data"
        peer.setblocking(False)
        with pytest.raises(BlockingIOError):
            peer.recv(99)


DATAGRAM = """
import asyncio, socket, threading

go, went, outcome = threading.Event(), threading.Event(), []
loop = asyncio.new_event_loop()
thread = threading.Thread(target=loop.run_forever, daemon=True)
thread.start()
sender = socket.socket(type=socket.SOCK_DGRAM)
sender.setblocking(False)


async def beat(port):
    while not go.is_set():
        await asyncio.sleep(0.001)
    try:
        await loop.sock_sendto(sender, b"beat", ("127.0.0.1", port))
        outcome.append("sent")
    except PermissionError as refused:
        outcome.append(str(refused))
    went.set()


async def begin(port):
    global task
    task = asyncio.create_task(beat(port))


def start(port):
    asyncio.run_coroutine_threadsafe(begin(port), loop).result(10)


def compute():
    go.set()
    assert went.wait(10)


def stop():
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()
    sender.close()
"""


def test_a_datagram_is_no_heartbeat(tmp_path, monkeypatch):
    """A heartbeat keeps the connection that it has while another call computes (ADR-0126). A
    datagram names its receiver each time, so work that outlived its call may send one only if
    the running calls declare it. The Windows event loop sends both with functions of its own,
    and the report of each must say which it is (ADR-0127)."""
    (tmp_path / "datagram.py").write_text(DATAGRAM)
    monkeypatch.delitem(sys.modules, "datagram", raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    externs = PythonExterns([tmp_path])

    def run(text):
        text = text.replace("shop", "datagram")
        return run_source(Source(text), services=Services(externs=externs))

    with socket.socket(type=socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        port = receiver.getsockname()[1]
        try:
            result = run(READ.replace("task()", "start(port: int)") + f"start({port})\n")
            assert result.ok, result.diagnostics
            result = run(PLAIN.replace("task", "compute") + "compute()\n")
            assert result.ok, result.diagnostics
        finally:
            sys.modules["datagram"].stop()
        assert sys.modules["datagram"].outcome == [
            "blocked extern effect: network "
            "(a background thread may do only what compute() declares)"
        ]
        receiver.setblocking(False)
        with pytest.raises(BlockingIOError):
            receiver.recv(9)


HEIR = """
import asyncio, pathlib, threading
from concurrent.futures import ThreadPoolExecutor

loop = asyncio.new_event_loop()
thread = threading.Thread(target=loop.run_forever, daemon=True)
thread.start()
pool = ThreadPoolExecutor(1)
pool.submit(int).result()  # its worker starts with the module as well
made = pathlib.Path(__file__).with_name("made.txt")


def write():
    try:
        made.write_text("x")
    except PermissionError:
        pass  # refused, and still the act of the call


async def hand_over(how):
    if how == "thread":
        helper = threading.Thread(target=write)
        helper.start()
        while helper.is_alive():
            await asyncio.sleep(0.001)
    else:
        await asyncio.wrap_future(pool.submit(write))


def task(how):
    asyncio.run_coroutine_threadsafe(hand_over(how), loop).result(10)


def stop():
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()
    pool.shutdown()
"""


@pytest.mark.parametrize("how", ["thread", "pool"])
def test_what_a_task_hands_over_works_for_the_call_of_the_task(tmp_path, monkeypatch, how):
    """An event loop that an import started runs a task of a call. A thread that the task
    starts and a job that it hands to a pool work for that call. They do not work for the
    import, which set no limit (ADR-0126)."""
    (tmp_path / "heir.py").write_text(HEIR)
    monkeypatch.delitem(sys.modules, "heir", raising=False)
    monkeypatch.setattr(sys, "path", [*sys.path])
    text = PLAIN.replace("shop", "heir").replace("task()", "task(how: str)")
    try:
        result = run_source(
            Source(f'{text}task("{how}")\n'), services=Services(externs=PythonExterns([tmp_path]))
        )
    finally:
        sys.modules["heir"].stop()
    assert [(d.code, d.label) for d in result.diagnostics] == [
        ("S027", "task() attempted a forbidden effect: files")
    ]
    assert not (tmp_path / "made.txt").exists()


@pytest.mark.skipif(sys.version_info < (3, 14), reason="pools of interpreters since Python 3.14")
def test_a_pool_of_interpreters_takes_work_after_a_call():
    """Its jobs cross to another interpreter, where a function that carries the calls it works
    for cannot go. They are handed over as they are (ADR-0129)."""
    from concurrent.futures import InterpreterPoolExecutor

    results = []
    with InterpreterPoolExecutor(1) as pool:
        assert execute(lambda: results.append(pool.submit(pow, 2, 5).result(60))).ok
    assert results == [32]


def test_private_for_a_parameter_that_is_trusted():
    """A type takes one qualifier (`E206`), so the advice never puts one inside another."""
    text = (
        "record R:\n    x: private[str]\n"
        + READ.replace("task()", "task(x: trusted[str])")
        + 'task(R(x="value").x)'
    )
    for runner in (run_source, run_unchecked):
        services = Services(externs=Shop(lambda x: None))
        [diag] = runner(Source(text), services=services).diagnostics
        assert (diag.code, diag.label) == (
            "S021",
            "parameter `x: trusted[str]` of a read-only Python extern cannot receive private data",
        )
        assert diag.help == [
            "if the service keeps the value private, declare `x: private[str]`",
            "that replaces `trusted[...]`: a parameter takes one qualifier, so it then accepts "
            "untrusted values too",
        ]
        assert runner(
            Source(text.replace("x: trusted[str]", "x: private[str]")), services=services
        ).ok
