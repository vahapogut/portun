"""The pure-call window (SPEC §8.3, invariant I6, Phase 4 acceptance).

Inside the window, effects (network, processes, file changes, threads) are blocked and
reported, reads outside the library paths are refused, and imports keep working. Outside the
window the audit hook does nothing.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading

import pytest

from portun.runtime.sandbox import PureWindow, PythonError, WindowViolation, library_roots

LAZY_CANDIDATES = ("colorsys", "graphlib", "netrc", "tabnanny", "pyclbr", "sndhdr", "chunk")


def violation(fn) -> list[str]:
    with pytest.raises(WindowViolation) as caught:
        PureWindow().run(fn)
    return caught.value.events


def test_creating_a_socket_is_blocked():
    assert "socket.__new__" in violation(socket.socket)


def test_name_lookups_are_blocked():
    # "localhost" passes the test suite's own network guard, so the audit hook is what stops it.
    assert "socket.getaddrinfo" in violation(lambda: socket.getaddrinfo("localhost", 80))


def test_subprocesses_are_blocked():
    events = violation(lambda: subprocess.run([sys.executable, "-c", "pass"], check=False))
    assert "subprocess.Popen" in events


def test_os_system_is_blocked():
    assert "os.system" in violation(lambda: os.system("echo hi"))  # noqa: S605, S607


@pytest.mark.parametrize("mode", ["w", "a", "x", "r+", "wb"])
def test_file_writes_are_blocked(tmp_path, mode):
    target = tmp_path / "out.txt"
    if mode == "r+":
        target.write_text("old", encoding="utf-8")
    events = violation(lambda: open(target, mode))  # noqa: SIM115
    assert events == ["open"]
    if mode == "r+":
        assert target.read_text(encoding="utf-8") == "old"
    else:
        assert not target.exists()


def test_low_level_file_creation_is_blocked(tmp_path):
    target = tmp_path / "raw.txt"
    flags = os.O_WRONLY | os.O_CREAT
    assert violation(lambda: os.open(target, flags)) == ["open"]
    assert not target.exists()


@pytest.mark.parametrize(
    "action",
    [
        lambda d: os.remove(d / "missing"),
        lambda d: os.mkdir(d / "sub"),
        lambda d: os.rename(d / "a", d / "b"),
        lambda d: os.chdir(d),
        lambda d: os.environ.__setitem__("PORTUN_WINDOW_TEST", "1"),
    ],
    ids=["remove", "mkdir", "rename", "chdir", "putenv"],
)
def test_other_changes_to_the_system_are_blocked(tmp_path, action):
    cwd = os.getcwd()
    assert violation(lambda: action(tmp_path))
    assert os.getcwd() == cwd
    assert "PORTUN_WINDOW_TEST" not in os.environ


def test_threads_cannot_escape_the_window():
    ran: list[bool] = []
    events = violation(lambda: threading.Thread(target=lambda: ran.append(True)).start())
    assert events == ["thread"]
    assert ran == []


def test_reads_outside_the_library_paths_are_refused(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("api key", encoding="utf-8")
    with pytest.raises(PythonError) as caught:
        PureWindow().run(lambda: secret.read_text(encoding="utf-8"))
    assert caught.value.text.startswith("PermissionError")


def test_directory_listings_outside_the_library_paths_are_refused(tmp_path):
    with pytest.raises(PythonError):
        PureWindow().run(os.listdir, tmp_path)


def read_start(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read(3)


def test_reads_inside_the_library_paths_are_allowed():
    assert PureWindow().run(read_start, json.__file__)


def test_extra_read_roots_are_allowed(tmp_path):
    data = tmp_path / "pkg" / "data.txt"
    data.parent.mkdir()
    data.write_text("hello", encoding="utf-8")
    window = PureWindow(read_roots=[data.parent])
    assert window.run(lambda: data.read_text(encoding="utf-8")) == "hello"
    with pytest.raises(PythonError):
        window.run(lambda: (tmp_path / "other.txt").read_text(encoding="utf-8"))


def test_library_roots_cover_the_standard_library_and_site_packages():
    roots = library_roots()
    stdlib = os.path.normcase(os.path.dirname(json.__file__))
    site_packages = os.path.normcase(pytest.__file__)
    assert any(stdlib.startswith(root) for root in roots)
    assert any(site_packages.startswith(root) for root in roots)


def test_lazy_imports_still_work():
    name = next((n for n in LAZY_CANDIDATES if n not in sys.modules), None)
    if name is None:
        pytest.skip("every candidate module is already imported")
    try:
        module = PureWindow().run(importlib.import_module, name)
        assert module.__name__ == name
    finally:
        sys.modules.pop(name, None)


def test_lazy_imports_of_a_package_in_an_extra_root(tmp_path, monkeypatch):
    package = tmp_path / "windowpkg"
    package.mkdir()
    (package / "__init__.py").write_text(
        "def later():\n    from windowpkg import part\n    return part.VALUE\n", encoding="utf-8"
    )
    (package / "part.py").write_text("VALUE = 42\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        spec = importlib.util.find_spec("windowpkg")
        window = PureWindow(read_roots=[package])
        module = window.run(lambda: _load(spec))
        assert window.run(module.later) == 42
    finally:
        sys.modules.pop("windowpkg", None)
        sys.modules.pop("windowpkg.part", None)


def _load(spec):
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_a_refused_listing_does_not_hide_modules_afterwards(tmp_path, monkeypatch):
    (tmp_path / "afterwards.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(PythonError):
        PureWindow().run(importlib.import_module, "afterwards")
    try:
        assert importlib.import_module("afterwards").X == 1
    finally:
        sys.modules.pop("afterwards", None)


def test_the_hook_does_nothing_outside_the_window(tmp_path):
    PureWindow().run(lambda: None)
    target = tmp_path / "outside.txt"
    target.write_text("ok", encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "ok"


def test_a_violation_is_reported_even_when_the_code_catches_it():
    def sneaky() -> str:
        try:
            socket.socket()
        except OSError:
            return "nothing happened"
        return "connected"

    assert violation(sneaky) == ["socket.__new__"]


@pytest.mark.parametrize(
    "event",
    [
        "import",
        "exec",
        "compile",
        "marshal.loads",
        "sys._getframe",
        "object.__getattr__",
        "object.__setattr__",
        "builtins.id",
        "sys.unraisablehook",
    ],
)
def test_harmless_events_are_allowed(event):
    PureWindow().run(sys.audit, event, "x")


@pytest.mark.parametrize(
    "event",
    ["ctypes.dlopen", "webbrowser.open", "urllib.Request", "sys.settrace", "gc.get_objects", "x.y"],
)
def test_every_other_event_is_a_violation(event):
    assert violation(lambda: sys.audit(event, "x")) == [event]


def test_python_errors_are_reported_with_their_text():
    def fail() -> None:
        raise ValueError("bad \x1b[2J input")

    with pytest.raises(PythonError) as caught:
        PureWindow().run(fail)
    assert caught.value.text == "ValueError: bad \x1b[2J input"


def test_sys_exit_inside_the_window_does_not_stop_the_process():
    with pytest.raises(PythonError) as caught:
        PureWindow().run(sys.exit, 3)
    assert caught.value.text == "SystemExit: 3"


def test_bytecode_is_not_written_inside_the_window():
    before = sys.dont_write_bytecode
    assert PureWindow().run(lambda: sys.dont_write_bytecode) is True
    assert sys.dont_write_bytecode is before


def test_windows_can_nest():
    window = PureWindow()
    assert window.run(lambda: window.run(lambda: 7)) == 7
    assert "socket.__new__" in violation(lambda: window.run(socket.socket))
