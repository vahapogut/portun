"""Extern effect contracts. All network activity stays on loopback."""

import asyncio
import contextvars
import json
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress

import pytest

from portun.driver import check_source, run_source
from portun.errors import PortunSecurityError
from portun.runtime.audit import AuditLog
from portun.runtime.context import Services
from portun.source import Source
from portun.testing import run_plan, run_unchecked
from portun.testrunner import run_tests, services_for_tests

PLAIN = 'extern python "shop":\n    def task()\n'
READ = PLAIN.replace("def task", "@read_only\n    def task")
LOCAL = PLAIN.replace("def task", "@sink(local)\n    def task")
TITLE = "extern function did more than its declaration allows"
HINTS = {
    "files": "declare file changes with @sink(local)",
    "network": "use @read_only for a query or @sink(external) to send data or make changes",
    "process": "declare process execution with @sink(dangerous)",
}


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


def blocked(result, effect):
    assert isinstance(result.error, PortunSecurityError), result.diagnostics
    [diag] = result.diagnostics
    assert (diag.code, diag.message, diag.label, diag.help) == (
        "S027",
        TITLE,
        f"task() attempted a forbidden effect: {effect}",
        [HINTS[effect]],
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
        blocked(execute(action, header), "files")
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

    blocked(execute(action, header), "process")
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

        blocked(execute(action, header), "network")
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


def test_late_thread(tmp_path):
    release = threading.Event()
    path = tmp_path / "late"

    def worker():
        release.wait(5)
        with suppress(PermissionError):
            path.touch()

    t = threading.Thread(target=worker)
    result = execute(t.start, LOCAL)
    release.set()
    t.join()
    assert result.ok
    assert not path.exists()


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
        blocked(execute(lambda: (tmp_path / "bad").touch(), READ, audit), "files")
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


def test_unowned_worker(tmp_path):
    start = threading.Event()
    path = tmp_path / "worker"

    def worker():
        if start.wait(5):
            with suppress(PermissionError):
                path.touch()

    worker_thread = threading.Thread(target=worker)
    worker_thread.start()

    def action():
        start.set()
        worker_thread.join()

    blocked(execute(action), "files")
    assert not path.exists()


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

        result = execute(submit, LOCAL)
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

    blocked(execute(action, LOCAL), "network")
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
