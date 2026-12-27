"""The pure-call window (SPEC §8.3, invariant I6, Phase 4 acceptance).

Inside the window, effects (network, processes, file changes, threads) are blocked and
reported, reads outside the library paths are refused, and imports keep working. Outside the
window the audit hook does nothing.
"""

from __future__ import annotations

import _thread
import builtins
import contextlib
import glob
import importlib
import importlib.util
import io
import itertools
import json
import os
import site
import socket
import ssl
import subprocess
import sys
import threading

import pytest

from portun.runtime import sandbox
from portun.runtime.sandbox import PureWindow, PythonError, WindowViolation, library_roots
from portun.runtime.values import Fault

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


@pytest.mark.parametrize("effect", ["open", "thread"])
def test_a_blocked_effect_is_named_once(tmp_path, effect):
    def twice():
        for name in ("a", "b"):
            with contextlib.suppress(PermissionError):
                if effect == "open":
                    open(tmp_path / name, "w")  # noqa: SIM115
                else:
                    threading.Thread(target=print).start()

    assert violation(twice) == [effect]


@pytest.mark.parametrize("flags", [os.O_WRONLY | os.O_CREAT, os.O_CREAT], ids=["write", "read"])
def test_low_level_file_creation_is_blocked(tmp_path, flags):
    target = tmp_path / "raw.txt"
    assert violation(lambda: os.open(target, flags)) == ["open"]
    assert not target.exists()


@pytest.mark.parametrize("mode", ["w", "wb", "a", "x", "r+", "rb+"])
def test_the_mode_of_a_file_blocks_without_any_flags(mode):
    assert violation(lambda: sys.audit("open", "made.txt", mode, 0)) == ["open"]


def test_a_file_that_only_the_mode_describes_is_blocked(tmp_path):
    """Code in C tells the hook the mode and no flags when it opens a file by its name."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    keys = tmp_path / "keys.log"
    assert violation(lambda: setattr(context, "keylog_filename", str(keys))) == ["open"]
    assert not keys.exists()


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


@pytest.mark.parametrize("door", ["start_new_thread", "start_new"])
def test_the_older_doors_to_a_thread_are_closed_as_well(door):
    ran: list[bool] = []
    events = violation(lambda: getattr(_thread, door)(lambda: ran.append(True), ()))
    assert events == ["thread"]
    assert ran == []


def test_reads_outside_the_library_paths_are_refused(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("api key", encoding="utf-8")
    with pytest.raises(PythonError) as caught:
        PureWindow().run(lambda: secret.read_text(encoding="utf-8"))
    assert caught.value.text.startswith("PermissionError")


def test_a_name_with_a_zero_character_is_refused():
    """Python itself lets no such name through to the system, also not below a library path."""
    with pytest.raises(PythonError) as caught:
        PureWindow().run(sys.audit, "open", os.__file__ + "\0", "r", 0)
    assert caught.value.text.startswith("PermissionError")


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        ("any", True),
        ("bool", False),
        ("int", 0),
        ("isinstance", False),
        ("len", 0),
        ("str", ""),
        ("PermissionError", None),
    ],
)
def test_a_double_that_always_answers_the_same_changes_no_judgement(tmp_path, name, answer):
    """A test of a program may have a function in the place of a built-in name that gives one
    answer whatever it is asked, while pure code runs. Portun does not ask it whether a file is
    under a library path, nor whether it is opened to be written (ADR-0129)."""
    outside, inside = tmp_path / "secret.txt", tmp_path / "module" / "made.txt"
    outside.write_text("api key", encoding="utf-8")
    inside.parent.mkdir()
    real = getattr(builtins, name)

    def run(act, *args, put=setattr):
        def under_the_double():
            put(builtins, name, lambda *given: answer)
            try:
                return act(*args)
            finally:
                put(builtins, name, real)

        return PureWindow([inside.parent]).run(under_the_double)

    os.close(run(os.open, json.__file__, os.O_RDONLY))
    run(open, json.__file__, "rb").close()
    with pytest.raises(PythonError) as caught:
        run(os.open, str(outside), os.O_RDONLY)
    assert caught.value.text.startswith("PermissionError")
    for act, *args in ((open, str(inside), "w"), (os.open, str(inside), os.O_CREAT | os.O_WRONLY)):
        with pytest.raises(WindowViolation):
            run(act, *args)
    assert not inside.exists()


def test_directory_listings_outside_the_library_paths_are_refused(tmp_path):
    with pytest.raises(PythonError):
        PureWindow().run(os.listdir, tmp_path)


def test_a_folder_whose_name_only_begins_like_a_library_path_is_refused(tmp_path):
    secret = tmp_path / "lib-secret" / "key.txt"
    secret.parent.mkdir()
    secret.write_text("api key", encoding="utf-8")
    (tmp_path / "lib").mkdir()
    window = PureWindow(read_roots=[tmp_path / "lib"])
    for act, path in ((read_start, secret), (os.listdir, secret.parent)):
        with pytest.raises(PythonError) as caught:
            window.run(act, str(path))
        assert caught.value.text.startswith("PermissionError")


def test_a_long_error_of_a_pure_module_is_cut():
    def fails():
        raise ValueError("x" * 5000)

    with pytest.raises(PythonError) as caught:
        PureWindow().run(fails)
    assert caught.value.text == "ValueError: " + "x" * 500 + "..."


def test_a_pure_module_may_look_for_the_files_of_the_library():
    """`glob` raises an event for its pattern first. What it lists is judged for itself."""
    folder = os.path.dirname(os.__file__)
    assert PureWindow().run(glob.glob, os.path.join(folder, "os.p*")) == [os.__file__]
    assert PureWindow().run(glob.glob, "os.p*", root_dir=folder) == ["os.py"]


@pytest.mark.parametrize("listing", [os.listdir, os.scandir])
def test_the_current_folder_is_refused_without_its_name_as_well(tmp_path, monkeypatch, listing):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(PythonError) as caught:
        PureWindow().run(listing)
    assert caught.value.text.startswith("PermissionError")


def test_a_descriptor_that_is_open_names_no_library_path(tmp_path):
    """A pure module may be handed the number of an open file, or guess it. The number says
    nothing of where the file is."""
    secret = tmp_path / "secret.txt"
    secret.write_text("api key", encoding="utf-8")
    descriptor = os.open(secret, os.O_RDONLY)
    try:
        with pytest.raises(PythonError) as caught:
            PureWindow().run(open, descriptor, closefd=False)
    finally:
        os.close(descriptor)
    assert caught.value.text.startswith("PermissionError")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_folder_for_dll_files_outside_the_library_paths_is_blocked(tmp_path):
    """Python loads native code from such a folder, for the rest of the process."""
    assert violation(lambda: os.add_dll_directory(tmp_path)) == ["os.add_dll_directory"]
    PureWindow().run(os.add_dll_directory, os.path.dirname(json.__file__)).close()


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
    assert os.path.normcase(site.getusersitepackages()) in roots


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


def test_an_event_that_cannot_be_judged_is_a_violation():
    """`io.FileIO` hands the hook what the code gives it as the name of a file. An object that
    fails there does not say what the code wanted to open. The code may catch the refusal, and
    the window reports it all the same."""

    class Fickle:
        def __init__(self):
            self.answers = [__file__]

        def __fspath__(self):
            return self.answers.pop()

    def action():
        with contextlib.suppress(PermissionError):
            io.FileIO(Fickle())

    assert violation(action) == ["open"]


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
        "sys._getframemodulename",
        "object.__getattr__",
        "object.__setattr__",
        "object.__delattr__",
        "builtins.id",
        "sys.unraisablehook",
        "glob.glob",
        "glob.glob/2",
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


def refused(monkeypatch, step) -> tuple[str, list[bool]]:
    """What a window says, and whether its function ran, when ``step`` stands in the place of
    what takes a lock and sets the state in one call."""
    PureWindow().run(lambda: None)  # everything is in place
    assert sandbox._installed  # and is not looked for again
    ran: list[bool] = []
    before = sandbox._open_windows, sys.dont_write_bytecode
    monkeypatch.setattr(sandbox, "_each", step)
    with pytest.raises(Fault) as caught:
        PureWindow().run(lambda: ran.append(True))
    monkeypatch.undo()
    assert (sandbox._open_windows, sys.dont_write_bytecode) == before
    assert PureWindow().run(lambda: 7) == 7
    return f"{caught.value.code} {caught.value.message}", ran


@pytest.mark.parametrize("missing", [{0}, {2}, {0, 1, 2}], ids=["for the hook", "to count", "ever"])
def test_a_window_whose_lock_was_not_taken_runs_nothing(monkeypatch, missing):
    """Portun takes its lock in a step that it looks at afterwards: to see whether its hook is
    in place, and to count the window (what takes it at the end is made there as well).
    Whatever keeps that step from doing its work, the function does not run: the books would
    not be right (I7)."""
    asked = itertools.count()

    def step(function, values):
        if function == sandbox._STATE.set or next(asked) not in missing:
            return map(function, values)
        return ()

    said = "R303 internal error: Portun could not take the lock of its books"
    assert refused(monkeypatch, step) == (said, [])


def test_an_end_whose_lock_was_not_taken_gives_no_lock_back(monkeypatch):
    """Ctrl-C may arrive while a window waits at its end for the lock that another thread
    holds. The window is not counted down then, and the lock of the other thread is not given
    back: every later window would find the books of two threads at once."""
    asked = itertools.count()

    def step(function, values):
        if function != sandbox._STATE.set and next(asked) == 1:  # made at the beginning
            return ()
        return map(function, values)

    PureWindow().run(lambda: None)  # everything is in place
    before = sandbox._open_windows, sys.dont_write_bytecode
    with monkeypatch.context() as patch:
        patch.setattr(sandbox, "_open_windows", before[0])  # put back afterwards
        patch.setattr(sys, "dont_write_bytecode", before[1])
        patch.setattr(sandbox, "_each", step)
        assert PureWindow().run(lambda: 7) == 7
        assert sandbox._open_windows == before[0] + 1
    assert (sandbox._open_windows, sys.dont_write_bytecode) == before


def test_ctrl_c_in_a_pure_function_is_no_error_of_the_function():
    """It ends the program that runs the window, as Python does. An error of the function would
    be shown as one of the module, and the program would go on after it."""

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        PureWindow().run(interrupted)
    assert PureWindow().run(lambda: 7) == 7


def test_a_window_whose_state_was_not_set_runs_nothing(monkeypatch):
    """The state of a window goes into the context in a step that Portun looks at afterwards.
    Where nothing was set, the function would run outside the window, and no error would
    say so. It does not run (fail closed, I7)."""

    def sets_nothing(function, values):
        return () if function == sandbox._STATE.set else map(function, values)

    said = "R303 internal error: the pure-call window did not open"
    assert refused(monkeypatch, sets_nothing) == (said, [])
