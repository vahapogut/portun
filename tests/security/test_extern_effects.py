"""Extern effect contracts. All network activity stays on loopback."""

import array
import asyncio
import contextvars
import dbm
import gc
import http.client
import json
import logging
import multiprocessing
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
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, suppress
from logging.handlers import (
    DatagramHandler,
    RotatingFileHandler,
    TimedRotatingFileHandler,
    WatchedFileHandler,
)
from multiprocessing.connection import Client, Listener
from pathlib import Path

import pytest

from portun.driver import check_source, run_source
from portun.errors import PortunSecurityError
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


def test_reads(tmp_path):
    db = tmp_path / "demo.db"
    sqlite3.connect(db).close()
    (tmp_path / "portun_test_dynamic.py").write_text("x=1")
    sys.path.insert(0, str(tmp_path))
    with (tmp_path / "open").open("w") as stream:

        def action():
            __import__("portun_test_dynamic")
            stream.write("ok")
            db.read_bytes()
            sqlite3.connect(db.as_uri() + "?mode=ro", uri=True).close()
            sqlite3.connect(":memory:").close()
            with open(os.devnull, "w") as sink:
                sink.write("ok")
            platform.platform()
            asyncio.run(asyncio.sleep(0))
            sys.audit("library.custom")

        assert execute(action).ok
    assert not (tmp_path / "__pycache__").exists()


def test_calls_that_change_nothing(tmp_path):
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

    assert execute(action).ok


def test_what_python_does_for_itself():
    """The first search for the temporary folder writes a test file, `find_library` runs
    ldconfig, `platform` may run uname, file or ver, and on POSIX a process of Python's own
    removes forgotten shared memory. An event loop, here one that is older than Portun, wakes
    itself with a socket."""
    program = """
import asyncio, ctypes.util, multiprocessing, platform, tempfile, threading
from multiprocessing.shared_memory import SharedMemory

loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()

from portun.driver import run_source
from portun.runtime.context import Services
from portun.source import Source

def memory():
    block = SharedMemory(create=True, size=8)
    block.close()
    block.unlink()

actions = {
    "gettempdir": lambda: tempfile.gettempdir() and None,
    "find_library": lambda: ctypes.util.find_library("no such library"),
    "processor": lambda: [platform.processor()] and None,
    "platform": lambda: [platform.platform()] and None,
    "architecture": lambda: [platform.architecture()] and None,
    "win32_ver": lambda: [platform.win32_ver()] and None,
    "memory": memory,
    "lock": lambda: multiprocessing.get_context("spawn").Lock() and None,
    "loop": lambda: asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop).result(10),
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
        [sys.executable, "-c", program], capture_output=True, text=True, check=False
    )
    probes = ("processor", "platform", "architecture", "win32_ver")
    names = ("gettempdir", "find_library", *probes, "memory", "lock", "loop")
    expected = [f"{name} True" for name in names]
    assert done.stdout.splitlines() == expected, done.stderr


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


@pytest.mark.parametrize("tls", [False, True])
@pytest.mark.parametrize("way", ["send", "sendall", "sendfile", "makefile", "http.client"])
def test_a_connection_that_is_already_open(tmp_path, way, tls):
    """A client that a module shares: the second tool never connects, it only sends."""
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


@pytest.mark.parametrize(
    ("event", "effect", "allowed"),
    [
        ("winreg.SetValue", "files", LOCAL),
        ("winreg.DeleteValue", "files", LOCAL),
    ],
)
def test_effects_known_by_their_library_event(event, effect, allowed):
    def action():
        sys.audit(event, None, b"data")

    blocked(execute(action), effect)
    assert execute(action, allowed).ok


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
        for act in (folder.cleanup, process.kill, lambda: client.sendall(b"bye")):
            Garbage(act)
        assert execute(collect, header).ok
        assert process.wait(10)
        assert peer.recv(3) == b"bye"
    assert not any(tmp_path.iterdir())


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
    [(PLAIN, LOCAL, "start"), (READ, LOCAL, "start"), (LOCAL, PLAIN, "task")],
)
def test_a_helper_thread_does_no_more_than_both_calls_declare(
    tmp_path, helpers, starter, user, named
):
    path, refused = tmp_path / "saved", []

    def use():
        try:
            helpers[0].do(path.touch)
        except PermissionError as error:
            refused.append(str(error))

    start = starter.replace("task", "start") + "start()\n"
    services = Services(externs=Shop(lambda: helpers.append(Helper())))
    assert run_source(Source(start), services=services).ok
    assert execute(use, user).ok  # a refusal on another thread is not this call's own act
    assert refused == [
        f"blocked extern effect: files (a background thread may do only what {named}() declares)"
    ]
    assert not path.exists()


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
